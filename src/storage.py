"""SQLite persistence and shared validation for local paths."""

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sqlite3

from rocko_core import host_state, safe_fs


DB_NAME = "cad_studio.sqlite3"
HOST_DB_NAME = host_state.HOST_DB_NAME
HOST_APP_STATE_SCHEMA = host_state.HOST_APP_STATE_SCHEMA
DENIED_NAMES = set(safe_fs.DENIED_SEGMENTS)

_PRIVATE_TABLES_SQL = (
    """
    CREATE TABLE IF NOT EXISTS parts (
        part_id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        template TEXT NOT NULL,
        params TEXT NOT NULL,
        script TEXT NOT NULL,
        script_sha256 TEXT NOT NULL,
        revision INTEGER NOT NULL CHECK (revision > 0)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS sketches (
        sketch_id TEXT PRIMARY KEY,
        part_id TEXT,
        name TEXT NOT NULL,
        plane TEXT NOT NULL DEFAULT 'XY',
        offset_mm REAL NOT NULL DEFAULT 0.0,
        entities_json TEXT NOT NULL DEFAULT '[]',
        constraints_json TEXT NOT NULL DEFAULT '[]',
        solved_json TEXT,
        revision INTEGER NOT NULL DEFAULT 1 CHECK (revision > 0),
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS feature_trees (
        part_id TEXT PRIMARY KEY,
        features_json TEXT NOT NULL DEFAULT '[]',
        rollback_index INTEGER,
        revision INTEGER NOT NULL DEFAULT 1 CHECK (revision > 0),
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS assemblies (
        assembly_id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        components_json TEXT NOT NULL DEFAULT '[]',
        mates_json TEXT NOT NULL DEFAULT '[]',
        explode_factor REAL NOT NULL DEFAULT 0.0,
        revision INTEGER NOT NULL DEFAULT 1 CHECK (revision > 0),
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS artifacts (
        artifact_id TEXT PRIMARY KEY,
        kind TEXT NOT NULL,
        receipt_json TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
)


class CadError(Exception):
    def __init__(self, status, code, message, **details):
        super().__init__(message)
        self.status = status
        self.code = code
        self.details = details


def now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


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
    if raw_lower in ("/mnt/c", "/cygdrive/c") or raw_lower.startswith(("/mnt/c/", "/cygdrive/c/")):
        raise CadError(403, "path_forbidden", "Use a local path under an allowed root.")
    path = Path(raw)
    if len(path.parts) >= 3 and tuple(part.lower() for part in path.parts[:3]) in (
        ("/", "mnt", "c"),
        ("/", "cygdrive", "c"),
    ):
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
    if path.name != DB_NAME or not paths_equal(path.resolve(), path) or safe_fs.is_symlink_or_reparse(path):
        raise CadError(403, "path_forbidden", "The database must use the app's local SQLite file.")
    try:
        safe_fs.validate_sqlite_path_and_sidecars(path)
    except (safe_fs.UnsafePathError, ValueError) as exc:
        raise CadError(403, "path_forbidden", f"The SQLite path or a sidecar is unsafe: {exc}") from exc
    return path


def _has_table(connection, table_name):
    return connection.execute(
        "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = ?",
        (table_name,),
    ).fetchone() is not None


@contextmanager
def database(path, *, write=False):
    path = database_path(path)
    if not write and not path.exists():
        yield None
        return
    if write:
        path.parent.mkdir(parents=True, exist_ok=True)
        connection, created_by_us = host_state.open_sqlite_atomic(path, timeout=30.0)
    else:
        created_by_us = False
        connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=30.0)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 30000")
        if write:
            # P0/M01: Atomically set WAL ONLY on brand-new private databases created by O_CREAT|O_EXCL.
            if created_by_us:
                connection.execute("PRAGMA journal_mode = WAL")
                connection.execute("PRAGMA synchronous = NORMAL")
            connection.execute("BEGIN IMMEDIATE")
            for stmt in _PRIVATE_TABLES_SQL:
                connection.execute(stmt)
        if not write and not _has_table(connection, "parts"):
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


# --- Sketches persistence ---

def _as_sketch(row):
    return {
        "sketch_id": row["sketch_id"],
        "part_id": row["part_id"],
        "name": row["name"],
        "plane": row["plane"],
        "offset_mm": float(row["offset_mm"]),
        "entities": json.loads(row["entities_json"]),
        "constraints": json.loads(row["constraints_json"]),
        "solved": json.loads(row["solved_json"]) if row["solved_json"] else None,
        "revision": int(row["revision"]),
        "updated_at": row["updated_at"],
    }


def get_sketch(connection, sketch_id):
    if connection is None or not _has_table(connection, "sketches"):
        raise CadError(404, "sketch_not_found", "The sketch does not exist.")
    row = connection.execute("SELECT * FROM sketches WHERE sketch_id = ?", (sketch_id,)).fetchone()
    if row is None:
        raise CadError(404, "sketch_not_found", "The sketch does not exist.")
    return _as_sketch(row)


def list_sketches(connection, *, part_id=None, limit=50):
    if connection is None or not _has_table(connection, "sketches"):
        return []
    if part_id:
        rows = connection.execute(
            "SELECT * FROM sketches WHERE part_id = ? ORDER BY sketch_id LIMIT ?",
            (part_id, int(limit)),
        ).fetchall()
    else:
        rows = connection.execute(
            "SELECT * FROM sketches ORDER BY sketch_id LIMIT ?",
            (int(limit),),
        ).fetchall()
    return [_as_sketch(r) for r in rows]


def save_sketch(connection, sketch):
    connection.execute(
        """
        INSERT INTO sketches (
            sketch_id, part_id, name, plane, offset_mm,
            entities_json, constraints_json, solved_json, revision, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(sketch_id) DO UPDATE SET
            part_id=excluded.part_id,
            name=excluded.name,
            plane=excluded.plane,
            offset_mm=excluded.offset_mm,
            entities_json=excluded.entities_json,
            constraints_json=excluded.constraints_json,
            solved_json=excluded.solved_json,
            revision=excluded.revision,
            updated_at=excluded.updated_at
        """,
        (
            sketch["sketch_id"],
            sketch.get("part_id"),
            sketch["name"],
            sketch.get("plane", "XY"),
            float(sketch.get("offset_mm", 0.0)),
            json.dumps(sketch.get("entities", [])),
            json.dumps(sketch.get("constraints", [])),
            json.dumps(sketch["solved"]) if sketch.get("solved") is not None else None,
            int(sketch["revision"]),
            sketch.get("updated_at") or now_iso(),
        ),
    )


def delete_sketch(connection, sketch_id):
    cur = connection.execute("DELETE FROM sketches WHERE sketch_id = ?", (sketch_id,))
    return cur.rowcount > 0


# --- Feature tree persistence ---

def get_feature_tree(connection, part_id):
    if connection is None or not _has_table(connection, "feature_trees"):
        return None
    row = connection.execute("SELECT * FROM feature_trees WHERE part_id = ?", (part_id,)).fetchone()
    if row is None:
        return None
    return {
        "part_id": row["part_id"],
        "features": json.loads(row["features_json"]),
        "rollback_index": row["rollback_index"],
        "revision": int(row["revision"]),
        "updated_at": row["updated_at"],
    }


def list_feature_trees_referencing_sketch(connection, sketch_id):
    """Find all persisted feature trees whose feature params reference sketch_id (H02)."""
    if connection is None or not _has_table(connection, "feature_trees"):
        return []
    rows = connection.execute("SELECT part_id, features_json, rollback_index, revision, updated_at FROM feature_trees").fetchall()
    matched = []
    for row in rows:
        feats = json.loads(row["features_json"])
        if any(isinstance(f.get("params"), dict) and f["params"].get("sketch_id") == sketch_id for f in feats):
            matched.append({
                "part_id": row["part_id"],
                "features": feats,
                "rollback_index": row["rollback_index"],
                "revision": int(row["revision"]),
                "updated_at": row["updated_at"],
            })
    return matched


def save_feature_tree(connection, tree):
    connection.execute(
        """
        INSERT INTO feature_trees (part_id, features_json, rollback_index, revision, updated_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(part_id) DO UPDATE SET
            features_json=excluded.features_json,
            rollback_index=excluded.rollback_index,
            revision=excluded.revision,
            updated_at=excluded.updated_at
        """,
        (
            tree["part_id"],
            json.dumps(tree.get("features", [])),
            tree.get("rollback_index"),
            int(tree["revision"]),
            tree.get("updated_at") or now_iso(),
        ),
    )


# --- Assemblies persistence ---

def _as_assembly(row):
    return {
        "assembly_id": row["assembly_id"],
        "name": row["name"],
        "components": json.loads(row["components_json"]),
        "mates": json.loads(row["mates_json"]),
        "explode_factor": float(row["explode_factor"]),
        "revision": int(row["revision"]),
        "updated_at": row["updated_at"],
    }


def get_assembly(connection, assembly_id):
    if connection is None or not _has_table(connection, "assemblies"):
        raise CadError(404, "assembly_not_found", "The CAD assembly does not exist.")
    row = connection.execute("SELECT * FROM assemblies WHERE assembly_id = ?", (assembly_id,)).fetchone()
    if row is None:
        raise CadError(404, "assembly_not_found", "The CAD assembly does not exist.")
    return _as_assembly(row)


def list_assemblies(connection, *, limit=50):
    if connection is None or not _has_table(connection, "assemblies"):
        return []
    rows = connection.execute(
        "SELECT * FROM assemblies ORDER BY assembly_id LIMIT ?",
        (int(limit),),
    ).fetchall()
    return [_as_assembly(r) for r in rows]


def save_assembly(connection, assembly):
    connection.execute(
        """
        INSERT INTO assemblies (
            assembly_id, name, components_json, mates_json, explode_factor, revision, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(assembly_id) DO UPDATE SET
            name=excluded.name,
            components_json=excluded.components_json,
            mates_json=excluded.mates_json,
            explode_factor=excluded.explode_factor,
            revision=excluded.revision,
            updated_at=excluded.updated_at
        """,
        (
            assembly["assembly_id"],
            assembly["name"],
            json.dumps(assembly.get("components", [])),
            json.dumps(assembly.get("mates", [])),
            float(assembly.get("explode_factor", 0.0)),
            int(assembly["revision"]),
            assembly.get("updated_at") or now_iso(),
        ),
    )


def delete_assembly(connection, assembly_id):
    cur = connection.execute("DELETE FROM assemblies WHERE assembly_id = ?", (assembly_id,))
    return cur.rowcount > 0


# --- Artifact Exchange v1 receipts ---

def record_artifact(connection, receipt):
    connection.execute(
        """
        INSERT INTO artifacts (artifact_id, kind, receipt_json, created_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(artifact_id) DO UPDATE SET
            kind=excluded.kind,
            receipt_json=excluded.receipt_json
        """,
        (
            receipt["artifact_id"],
            receipt["kind"],
            json.dumps(receipt),
            now_iso(),
        ),
    )


def bump_host_state(context, *, fallback_data_dir=None):
    """Bump app_state.state_revision in Agent Rocko's host-polled SQLite database.

    Preserves existing host journal_mode (DELETE/WAL) and all host-owned/custom columns.
    """
    try:
        return host_state.bump_host_revision(context, fallback_data_dir=fallback_data_dir)
    except (safe_fs.UnsafePathError, ValueError) as exc:
        raise CadError(403, "path_forbidden", str(exc)) from exc
