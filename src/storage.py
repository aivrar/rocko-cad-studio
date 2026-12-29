"""SQLite persistence and shared validation for local paths."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import sqlite3


DB_NAME = "cad_studio.sqlite3"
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
