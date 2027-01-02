"""SQLite persistence and shared validation for local paths."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import time


DB_NAME = "cad_studio.sqlite3"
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
DENIED_NAMES = {
    ".git", ".aws", ".ssh", ".gnupg", ".codex", ".agents", ".recovery",
    "secret", "secrets", "credential", "credentials", "tokens", "private",
}


class CadError(Exception):
    def __init__(self, status, code, message, **details):
        super().__init__(message)
        self.status = status
        self.code = code
        self.details = details


def paths_equal(left, right):
    if os.name == "nt":
        return os.path.normcase(str(left)) == os.path.normcase(str(right))
    return left == right


def clean_path(value):
    if not isinstance(value, (str, Path)):
        raise CadError(400, "invalid_path", "A local path is required.")
    raw = str(value)
    if not raw or len(raw.encode("utf-8")) > 1024 or any(ord(c) < 32 for c in raw):
        raise CadError(400, "invalid_path", "The path is empty, too long, or contains control characters.")
    raw = raw.replace("\\", "/")
    if raw.startswith("//") or "~" in raw:
        raise CadError(403, "path_forbidden", "Use a local path under an allowed root.")
    is_windows = os.name == "nt"
    drive_match = re.match(r"^([A-Za-z]):(/.*|$)", raw)
    if drive_match:
        drive = drive_match.group(1).lower()
        rest = drive_match.group(2)
        if drive == "c" or not rest.startswith("/"):
            raise CadError(403, "path_forbidden", "Use a local path under an allowed root.")
        if is_windows:
            raw = f"{drive.upper()}:{rest}"
        else:
            raw = f"/mnt/{drive}{rest}"
    colon_check = raw[2:] if (is_windows and drive_match) else raw
    if ":" in colon_check:
        raise CadError(403, "path_forbidden", "Use a local path under an allowed root.")
    raw_lower = raw.lower()
    if raw_lower == "/mnt/c" or raw_lower.startswith("/mnt/c/"):
        raise CadError(403, "path_forbidden", "Use a local path under an allowed root.")
    path = Path(raw)
    if tuple(part.lower() for part in path.parts[:3]) == ("/", "mnt", "c"):
        raise CadError(403, "path_forbidden", "Use a local path under an allowed root.")
    start_index = 1 if (path.drive or path.root) else 0
    for segment in path.parts[start_index:]:
        name = segment.lower().rstrip(" .")
        if (segment == ".." or not name or name != segment.lower()
                or name in DENIED_NAMES or name.startswith((".env", "secrets.", "credentials."))):
            raise CadError(403, "path_forbidden", "The path contains a protected or unsafe component.")
    return path


def absolute_path(value):
    path = clean_path(value)
    if not path.is_absolute():
        raise CadError(400, "invalid_path", "An absolute local path is required.")
    return path


def database_path(value):
    path = absolute_path(value)
    if path.name != DB_NAME or not paths_equal(path.resolve(), path) or path.is_symlink():
        raise CadError(403, "path_forbidden", "The database must use the app's local SQLite file.")
    for suffix in ("", "-journal", "-wal", "-shm"):
        candidate = path.with_name(path.name + suffix)
        if candidate.is_symlink() or (candidate.exists() and
                                      (not candidate.is_file() or candidate.stat().st_nlink != 1)):
            raise CadError(403, "path_forbidden", "The SQLite path or a sidecar is unsafe.")
    return path


@contextmanager
def database(path, *, write=False):
    path = database_path(path)
    if not write and not path.exists():
        yield None
        return
    if write:
        path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path.as_uri() + ("?mode=rwc" if write else "?mode=ro"),
                                 uri=True, timeout=30.0)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 30000")
        if write:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA synchronous = NORMAL")
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("""
                CREATE TABLE IF NOT EXISTS parts (
                    part_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    template TEXT NOT NULL,
                    params TEXT NOT NULL,
                    script TEXT NOT NULL,
                    script_sha256 TEXT NOT NULL,
                    revision INTEGER NOT NULL CHECK (revision > 0)
                )
            """)
        if not write and not connection.execute(
            "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'parts'"
        ).fetchone():
            yield None
            return
        yield connection
        if write:
            connection.commit()
    finally:
        connection.close()


def as_part(row):
    part = dict(row)
    part["params"] = json.loads(part["params"])
    return part


def get(connection, part_id):
    row = (None if connection is None else
           connection.execute("SELECT * FROM parts WHERE part_id = ?", (part_id,)).fetchone())
    if row is None:
        raise CadError(404, "part_not_found", "The CAD part does not exist.")
    return as_part(row)


def list_parts(connection, after, limit):
    if connection is None:
        return [], False
    rows = connection.execute("""
        SELECT part_id, name, template, revision FROM parts
        WHERE part_id > ? ORDER BY part_id LIMIT ?
    """, (after, limit + 1)).fetchall()
    return [dict(row, id=row["part_id"]) for row in rows[:limit]], len(rows) > limit


def insert(connection, part):
    connection.execute(
        "INSERT INTO parts (part_id, name, template, params, script, script_sha256, revision)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (part["part_id"], part["name"], part["template"], json.dumps(part["params"]),
         part["script"], part["script_sha256"], part["revision"]),
    )


def update(connection, part):
    connection.execute("UPDATE parts SET params = ?, script = ?, script_sha256 = ?, revision = ?"
                       " WHERE part_id = ?",
                       (json.dumps(part["params"]), part["script"], part["script_sha256"],
                        part["revision"], part["part_id"]))


def _host_db_path(context, fallback_data_dir=None):
    ctx = context if isinstance(context, dict) else {}
    configured = ctx.get("db_path")
    if isinstance(configured, (str, Path)) and str(configured).strip():
        return absolute_path(configured)
    if fallback_data_dir is not None:
        return absolute_path(fallback_data_dir) / HOST_DB_NAME
    return None


def bump_host_state(context, *, fallback_data_dir=None):
    """Bump app_state.state_revision in Agent Rocko's host-polled data/app.sqlite3.

    Creates a host-compatible app_state table if absent and updates only
    state_revision and updated_at_ns on existing rows so host columns
    (state_json, last_actor_*, last_tool) are never clobbered.
    """
    db_file = _host_db_path(context, fallback_data_dir=fallback_data_dir)
    if db_file is None:
        return None
    if db_file.name != HOST_DB_NAME:
        raise CadError(403, "path_forbidden", "The host database must be app.sqlite3.")
    parent = db_file.parent
    if parent.is_symlink():
        raise CadError(403, "path_forbidden", "Host database directory must not be a symlink.")
    parent.mkdir(parents=True, exist_ok=True)
    if parent.is_symlink() or not parent.is_dir() or not paths_equal(parent.resolve(), parent):
        raise CadError(403, "path_forbidden", "Host database directory must be a real directory.")
    for suffix in ("", "-journal", "-wal", "-shm"):
        candidate = db_file.with_name(db_file.name + suffix)
        if candidate.is_symlink():
            raise CadError(403, "path_forbidden", "The host SQLite path or a sidecar is unsafe.")
        if candidate.exists():
            info = candidate.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise CadError(403, "path_forbidden", "The host SQLite path or a sidecar is unsafe.")
    if os.name != "nt" and not db_file.exists():
        flags = os.O_WRONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(db_file, flags, 0o600)
        os.close(fd)
    now_ns = time.time_ns()
    connection = sqlite3.connect(db_file.as_uri() + "?mode=rwc", uri=True, timeout=30.0)
    try:
        connection.execute("PRAGMA busy_timeout = 30000")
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
            if "updated_at_ns" not in cols:
                connection.execute(
                    "ALTER TABLE app_state ADD COLUMN updated_at_ns INTEGER NOT NULL DEFAULT 0"
                )
                cols.add("updated_at_ns")
            row = connection.execute("SELECT state_revision FROM app_state WHERE id = 1").fetchone()
            if row is None:
                insert_cols = ["id", "state_revision", "updated_at_ns"]
                insert_vals = [1, 1, now_ns]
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
                connection.execute(
                    "UPDATE app_state SET state_revision = state_revision + 1, updated_at_ns = ? WHERE id = 1",
                    (now_ns,),
                )
                updated = connection.execute("SELECT state_revision FROM app_state WHERE id = 1").fetchone()
                rev = int(updated[0]) if updated else 1
        connection.commit()
        return rev
    finally:
        connection.close()
