"""Safe off-C: path validation, lstat symlink/junction/reparse checks, and SQLite sidecar guards."""
from __future__ import annotations

import os
from pathlib import Path
import re
import stat

_WINDOWS_C_RE = re.compile(r"^[cC]:")
_MNT_C_RE = re.compile(r"^/(?:mnt|cygdrive)/c(?:/|$)", re.IGNORECASE)
_DRIVE_REL_RE = re.compile(r"^[A-Za-z]:(?![/\\])")
_REPARSE_ATTR = 0x0400  # FILE_ATTRIBUTE_REPARSE_POINT

DENIED_SEGMENTS = frozenset({
    ".git", ".aws", ".ssh", ".gnupg", ".codex", ".agents", ".recovery",
    "secret", "secrets", "credential", "credentials", "tokens", "private",
})


class UnsafePathError(ValueError):
    """Raised when a path violates containment, off-C:, or symlink/reparse rules."""


def is_c_drive_string(raw: str) -> bool:
    norm = raw.strip().replace("\\", "/")
    if _WINDOWS_C_RE.match(norm):
        return True
    if _MNT_C_RE.match(norm):
        return True
    return False


def is_c_drive_path(path: Path) -> bool:
    if is_c_drive_string(os.fspath(path)):
        return True
    if getattr(path, "drive", "").lower() == "c:":
        return True
    parts = path.parts
    if (
        len(parts) >= 3
        and parts[0] in ("/", "\\")
        and parts[1].lower() in ("mnt", "cygdrive")
        and parts[2].lower() == "c"
    ):
        return True
    return False


def is_symlink_or_reparse(path: Path) -> bool:
    """Return True if path is a POSIX symlink or Windows symlink/junction/reparse point."""
    try:
        info = path.lstat()
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode):
        return True
    reparse_tag = getattr(info, "st_reparse_tag", 0)
    if reparse_tag:
        return True
    file_attrs = getattr(info, "st_file_attributes", 0)
    if file_attrs and (file_attrs & _REPARSE_ATTR):
        return True
    return False


def check_no_symlinks_on_ancestors(path: Path) -> None:
    """Inspect every existing path component using lstat and reject links/reparse points."""
    abs_p = path.absolute()
    seen: set[Path] = set()
    for candidate in (path, *path.parents, abs_p, *abs_p.parents):
        if candidate in seen:
            continue
        seen.add(candidate)
        if is_symlink_or_reparse(candidate):
            raise UnsafePathError(f"Symlink or reparse point prohibited in path: {candidate}")


def validate_safe_path(
    path: str | os.PathLike[str],
    *,
    require_absolute: bool = False,
    allow_c_drive: bool = False,
) -> Path:
    """Validate path against off-C:, traversal, UNC, ADS, control chars, and symlink/reparse rules."""
    if isinstance(path, bool) or not isinstance(path, (str, os.PathLike)):
        raise ValueError("Invalid path value")
    raw = os.fspath(path)
    if not isinstance(raw, str) or not raw.strip() or len(raw.encode("utf-8")) > 1024:
        raise ValueError("Path must be a bounded non-empty string")
    if "\x00" in raw or any(ord(ch) < 32 for ch in raw):
        raise ValueError("Path contains disallowed control characters")
    if raw.startswith(("\\\\", "//", "/\\", "\\/")) or "~" in raw:
        raise UnsafePathError("UNC, network share, and tilde paths are prohibited")
    if _DRIVE_REL_RE.match(raw):
        raise UnsafePathError("Drive-relative paths are prohibited")

    norm = raw.replace("\\", "/")
    drive_match = re.match(r"^([A-Za-z]):(/.*|$)", norm)
    if drive_match:
        drive = drive_match.group(1).lower()
        rest = drive_match.group(2)
        if (not allow_c_drive and drive == "c") or not rest.startswith("/"):
            raise UnsafePathError("Drive path is prohibited")
        norm = f"{drive.upper()}:{rest}" if os.name == "nt" else f"/mnt/{drive}{rest}"

    colon_body = norm[2:] if (os.name == "nt" and drive_match) else norm
    if ":" in colon_body:
        raise UnsafePathError("Alternate data streams / colons in path are prohibited")
    if not allow_c_drive and is_c_drive_string(norm):
        raise UnsafePathError("C: drive paths (/mnt/c, C:\\) are prohibited")

    p = Path(norm)
    start_index = 1 if (p.drive or p.root) else 0
    for segment in p.parts[start_index:]:
        low = segment.lower().rstrip(" .")
        if (
            segment == ".."
            or not low
            or low != segment.lower()
            or low in DENIED_SEGMENTS
            or low.startswith((".env", "secrets.", "credentials."))
        ):
            raise UnsafePathError(f"Protected or unsafe path component: {segment}")

    if require_absolute and not p.is_absolute():
        raise UnsafePathError("Path must be absolute")
    if not allow_c_drive and is_c_drive_path(p):
        raise UnsafePathError("C: drive paths (/mnt/c, C:\\) are prohibited")
    abs_p = p.absolute()
    if not allow_c_drive and is_c_drive_path(abs_p):
        raise UnsafePathError("C: drive paths (/mnt/c, C:\\) are prohibited")
    check_no_symlinks_on_ancestors(p)
    return abs_p


def validate_sqlite_path_and_sidecars(
    db_path: str | os.PathLike[str], *, allow_c_drive: bool = False
) -> Path:
    """Validate SQLite database path and its -wal, -shm, -journal sidecars with lstat."""
    safe_db = validate_safe_path(db_path, require_absolute=True, allow_c_drive=allow_c_drive)
    for suffix in ("", "-wal", "-shm", "-journal"):
        candidate = safe_db.with_name(safe_db.name + suffix)
        if is_symlink_or_reparse(candidate):
            raise UnsafePathError(f"Symlink or reparse point prohibited on SQLite path: {candidate.name}")
        if candidate.exists():
            info = candidate.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise UnsafePathError(f"SQLite file or sidecar is not a regular single-link file: {candidate.name}")
    return safe_db


def assert_within_root(target: Path, root: Path) -> Path:
    """Ensure target stays strictly inside root without symlinks or traversal."""
    safe_root = validate_safe_path(root, require_absolute=True)
    safe_target = validate_safe_path(target, require_absolute=True)
    if safe_target != safe_root and not safe_target.is_relative_to(safe_root):
        raise UnsafePathError(f"Path escapes approved root: {safe_target}")
    return safe_target
