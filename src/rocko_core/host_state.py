"""Host SQLite database preservation: preserves host state_json, custom columns, and journal_mode."""
from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import time
from typing import Any

from . import safe_fs

HOST_DB_NAME = "app.sqlite3"
HOST_APP_STATE_SCHEMA = """
CREATE TABLE IF NOT EXISTS app_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    state_json TEXT NOT NULL DEFAULT '{}',
    state_revision INTEGER NOT NULL DEFAULT 1,
    updated_at_ns INTEGER NOT NULL DEFAULT 0,
    last_actor_kind TEXT NOT NULL DEFAULT '',
    last_actor_id TEXT NOT NULL DEFAULT '',
    last_actor_label TEXT NOT NULL DEFAULT '',
    last_tool TEXT NOT NULL DEFAULT ''
)
"""


def is_existing_sqlite_db(path: Path) -> bool:
    try:
        path.lstat()
        return True
    except OSError:
        return False


def open_sqlite_atomic(path: Path, *, timeout: float = 30.0) -> tuple[sqlite3.Connection, bool]:
    """Atomically distinguish brand-new creation vs opening an existing SQLite DB (M01).

    Uses OS-level O_CREAT | O_EXCL so there is zero TOCTOU window between existence
    check and file creation. Returns (connection, created_by_us). Callers MUST only
    execute PRAGMA journal_mode = WAL when created_by_us is True!
    """
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags, 0o600)
        os.close(fd)
        created_by_us = True
    except FileExistsError:
        created_by_us = False
    connection = sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=timeout)
    return connection, created_by_us


def resolve_host_db_path(
    context: dict[str, Any] | None, *, fallback_data_dir: str | Path | None = None
) -> Path | None:
    ctx = context if isinstance(context, dict) else {}
    configured = ctx.get("db_path")
    if isinstance(configured, (str, Path)) and str(configured).strip():
        return safe_fs.validate_safe_path(configured, require_absolute=True)
    if fallback_data_dir is not None:
        base = safe_fs.validate_safe_path(fallback_data_dir, require_absolute=True)
        return base / HOST_DB_NAME
    return None


def bump_host_revision(
    context: dict[str, Any] | None,
    *,
    fallback_data_dir: str | Path | None = None,
) -> int | None:
    """Bump app_state.state_revision and updated_at_ns in host SQLite DB.

    P0 Invariants:
    - Respects ctx["db_path"] and validates ancestors + SQLite sidecars via lstat.
    - NEVER executes PRAGMA journal_mode=WAL on an existing database (preserves DELETE or WAL).
    - Preserves all existing host columns (state_json, last_actor_*, last_tool, custom columns).
    - Runs transactionally with BEGIN IMMEDIATE and busy_timeout = 30000.
    """
    db_file = resolve_host_db_path(context, fallback_data_dir=fallback_data_dir)
    if db_file is None:
        return None
    if db_file.suffix.lower() not in (".sqlite3", ".sqlite", ".db"):
        raise safe_fs.UnsafePathError("Host database must be a SQLite file.")

    parent = db_file.parent
    safe_fs.check_no_symlinks_on_ancestors(parent)
    parent.mkdir(parents=True, exist_ok=True)
    safe_fs.validate_sqlite_path_and_sidecars(db_file)

    now_ns = time.time_ns()
    connection, created_by_us = open_sqlite_atomic(db_file, timeout=30.0)
    try:
        connection.execute("PRAGMA busy_timeout = 30000")
        # P0: Atomically guarantee PRAGMA journal_mode=WAL ONLY on files created exclusively by us.
        if created_by_us:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA synchronous = NORMAL")
        connection.execute("BEGIN IMMEDIATE")
        has_table = connection.execute(
            "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'app_state'"
        ).fetchone()
        if has_table is None:
            connection.execute(HOST_APP_STATE_SCHEMA)
            connection.execute(
                "INSERT INTO app_state (id, state_json, state_revision, updated_at_ns, "
                "last_actor_kind, last_actor_id, last_actor_label, last_tool) "
                "VALUES (1, '{}', 1, ?, '', '', '', '')",
                (now_ns,),
            )
            rev = 1
        else:
            cols = {row[1] for row in connection.execute("PRAGMA table_info(app_state)").fetchall()}
            if "state_revision" not in cols:
                connection.execute(
                    "ALTER TABLE app_state ADD COLUMN state_revision INTEGER NOT NULL DEFAULT 0"
                )
                cols.add("state_revision")
            if "updated_at_ns" not in cols and "updated_ns" not in cols:
                connection.execute(
                    "ALTER TABLE app_state ADD COLUMN updated_at_ns INTEGER NOT NULL DEFAULT 0"
                )
                cols.add("updated_at_ns")
            row = connection.execute("SELECT state_revision FROM app_state WHERE id = 1").fetchone()
            if row is None:
                insert_cols = ["id", "state_revision"]
                insert_vals: list[Any] = [1, 1]
                if "updated_at_ns" in cols:
                    insert_cols.append("updated_at_ns")
                    insert_vals.append(now_ns)
                elif "updated_ns" in cols:
                    insert_cols.append("updated_ns")
                    insert_vals.append(now_ns)
                if "state_json" in cols:
                    insert_cols.append("state_json")
                    insert_vals.append("{}")
                for col_name in ("last_actor_kind", "last_actor_id", "last_actor_label", "last_tool"):
                    if col_name in cols:
                        insert_cols.append(col_name)
                        insert_vals.append("")
                placeholders = ", ".join("?" for _ in insert_cols)
                connection.execute(
                    f"INSERT INTO app_state ({', '.join(insert_cols)}) VALUES ({placeholders})",
                    insert_vals,
                )
                rev = 1
            else:
                set_clauses = ["state_revision = COALESCE(state_revision, 0) + 1"]
                params: list[Any] = []
                if "updated_at_ns" in cols:
                    set_clauses.append("updated_at_ns = ?")
                    params.append(now_ns)
                elif "updated_ns" in cols:
                    set_clauses.append("updated_ns = ?")
                    params.append(now_ns)
                params.append(1)
                connection.execute(
                    f"UPDATE app_state SET {', '.join(set_clauses)} WHERE id = ?",
                    tuple(params),
                )
                updated = connection.execute(
                    "SELECT state_revision FROM app_state WHERE id = 1"
                ).fetchone()
                rev = int(updated[0]) if updated else 1
        connection.commit()
        return rev
    finally:
        connection.close()
