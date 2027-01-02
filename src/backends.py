"""Opt-in local CAD engine installer, manager, and runtime detector."""

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import hmac
from importlib.util import find_spec
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.parse
import urllib.request
from uuid import uuid4
import zipfile

from storage import CadError, absolute_path


O_NOFOLLOW_FLAG = getattr(os, "O_NOFOLLOW", 0)
MAX_DOWNLOAD_BYTES = 3 * 1024 * 1024 * 1024  # 3 GiB (>= 2 GiB for 732 MB FreeCAD AppImage)
MAX_EXTRACT_BYTES = 5 * 1024 * 1024 * 1024   # 5 GiB (>= 4 GiB for >1.5 GB extracted AppImage)
DOWNLOAD_CHUNK_BYTES = 1024 * 1024           # 1 MiB streaming chunks
OUTPUT_TEXT_LIMIT = 4000
DEFAULT_INSTALL_TIMEOUT = 900
STALE_TEMP_MAX_AGE_SECONDS = 86_400
FADV_THRESHOLD_BYTES = 4 << 20
_ANSI_RE = re.compile(r"\x1b(?:\[[0-9;?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

ALLOWED_ENV_KEYS = frozenset({
    "PATH", "LANG", "LC_ALL", "LC_CTYPE", "TERM", "TZ",
    "DISPLAY", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE",
    "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY",
    "http_proxy", "https_proxy", "no_proxy",
})
WINDOWS_ALLOWED_ENV_KEYS = frozenset({
    "SYSTEMROOT", "COMSPEC", "WINDIR", "PATHEXT",
    "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "OS",
})
PINNED_APPIMAGE_SHA256 = {}

ALLOWED_DOWNLOAD_HOSTS = frozenset({
    "api.github.com",
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "files.openscad.org",
})

CADQUERY_ALLOWED_PACKAGES = ("cadquery", "trimesh", "manifold3d")

BACKEND_CATALOG = {
    "cadquery": {
        "backend": "cadquery",
        "name": "CadQuery",
        "repository": "CadQuery/cadquery",
        "repository_url": "https://github.com/CadQuery/cadquery",
        "license": "Apache-2.0",
        "license_url": "https://github.com/CadQuery/cadquery/blob/master/LICENSE",
        "kind": "python_venv",
        "default_packages": ["cadquery"],
        "fallback_packages": ["trimesh", "manifold3d"],
    },
    "openscad": {
        "backend": "openscad",
        "name": "OpenSCAD",
        "repository": "openscad/openscad",
        "repository_url": "https://github.com/openscad/openscad",
        "license": "GPL-2.0-or-later",
        "license_url": "https://github.com/openscad/openscad/blob/master/COPYING",
        "kind": "appimage_or_cli",
        "releases_api_url": "https://api.github.com/repos/openscad/openscad/releases",
        "fallback_appimage_url": "https://files.openscad.org/OpenSCAD-2021.01-x86_64.AppImage",
        "bin_name": "openscad",
        "which_names": ("openscad",),
    },
    "freecad": {
        "backend": "freecad",
        "name": "FreeCAD",
        "repository": "FreeCAD/FreeCAD",
        "repository_url": "https://github.com/FreeCAD/FreeCAD",
        "license": "LGPL-2.1",
        "license_url": "https://github.com/FreeCAD/FreeCAD/blob/main/LICENSE",
        "kind": "appimage_or_cli",
        "releases_api_url": "https://api.github.com/repos/FreeCAD/FreeCAD/releases/latest",
        "bin_name": "freecadcmd",
        "which_names": ("freecadcmd", "FreeCADCmd"),
    },
}


def _now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _evict_page_cache(fd, size_bytes=None):
    if size_bytes is not None and size_bytes < FADV_THRESHOLD_BYTES:
        return
    fadvise = getattr(os, "posix_fadvise", None)
    dontneed = getattr(os, "POSIX_FADV_DONTNEED", None)
    if fadvise is not None and dontneed is not None:
        try:
            fadvise(fd, 0, 0, dontneed)
        except (OSError, ValueError):
            pass


def strip_control_chars(text):
    if not text:
        return ""
    cleaned = _ANSI_RE.sub("", str(text))
    return _CTRL_RE.sub("", cleaned)


def truncate_output(text, limit=OUTPUT_TEXT_LIMIT):
    if not text:
        return ""
    value = strip_control_chars(text)
    max_bytes = max(32, int(limit))
    encoded = value.encode("utf-8", errors="replace")
    if len(encoded) <= max_bytes:
        return value
    suffix = "\n...[truncated]"
    budget = max(0, max_bytes - len(suffix.encode("utf-8")))
    head = encoded[:budget].decode("utf-8", errors="ignore")
    return head + suffix


def _is_c_drive_path(path_value):
    raw = str(path_value).replace("\\", "/")
    if len(raw) >= 2 and raw[1] == ":" and raw[0].lower() == "c":
        return True
    parts = Path(raw).parts
    if tuple(part.lower() for part in parts[:3]) == ("/", "mnt", "c"):
        return True
    return False


def validate_data_dir(data_dir):
    path = absolute_path(data_dir)
    if path.is_symlink():
        raise CadError(403, "path_forbidden", "Data directory must not be a symlink.")
    resolved = path.resolve()
    if _is_c_drive_path(resolved):
        raise CadError(403, "path_forbidden", "C: drive paths are prohibited for CAD runtime storage.")
    return path


def _assert_not_symlink(path, label="path"):
    if path.is_symlink():
        raise CadError(403, "path_forbidden", f"Symlinks are forbidden for {label}.")


def _assert_dir_chain_safe(root, target):
    """Ensure every directory segment from root down to target is a real directory (not a symlink)."""
    _assert_not_symlink(root, "root directory")
    rel = target.relative_to(root)
    cursor = root
    for segment in rel.parts:
        cursor = cursor / segment
        _assert_not_symlink(cursor, f"runtime path '{segment}'")


def runtime_paths(data_dir, backend=None):
    base = validate_data_dir(data_dir)
    runtime_root = base / "runtime"
    tmp_root = runtime_root / ".tmp"
    _assert_dir_chain_safe(base, runtime_root)
    _assert_dir_chain_safe(base, tmp_root)
    if backend is None:
        return runtime_root, tmp_root, None
    if backend not in BACKEND_CATALOG:
        raise CadError(400, "unknown_backend", f"Unsupported CAD backend: {backend}")
    backend_dir = runtime_root / backend
    _assert_dir_chain_safe(base, backend_dir)
    if backend_dir.exists() and not backend_dir.is_dir():
        raise CadError(403, "path_forbidden", "Backend runtime path must be a regular directory.")
    return runtime_root, tmp_root, backend_dir


def _pid_alive(pid):
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
            kernel32.GetExitCodeProcess.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL

            handle = kernel32.OpenProcess(0x1000, False, int(pid))
            if not handle:
                return ctypes.get_last_error() == 5  # ERROR_ACCESS_DENIED
            try:
                exit_code = wintypes.DWORD(0)
                ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
                return bool(ok and exit_code.value == 259)  # STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


_STALE_TMP_PREFIXES = (".stage-", ".backup-", ".dl-", ".install-", ".wrap-")


def prune_stale_runtime_temp(data_dir, max_age_seconds=STALE_TEMP_MAX_AGE_SECONDS):
    """Best-effort cleanup of stale staging artifacts (>24h) and dead-PID lock files."""
    removed = 0
    try:
        runtime_root, tmp_root, _ = runtime_paths(data_dir)
    except CadError:
        return removed
    cutoff = time.time() - max(0, float(max_age_seconds))
    if tmp_root.exists() and not tmp_root.is_symlink() and tmp_root.is_dir():
        try:
            with os.scandir(tmp_root) as entries:
                for entry in entries:
                    if not entry.name.startswith(_STALE_TMP_PREFIXES):
                        continue
                    try:
                        st = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if stat.S_ISLNK(st.st_mode) or st.st_mtime >= cutoff:
                        continue
                    try:
                        if stat.S_ISDIR(st.st_mode):
                            shutil.rmtree(entry.path, ignore_errors=True)
                        else:
                            os.unlink(entry.path)
                        removed += 1
                    except OSError:
                        pass
        except OSError:
            pass
    locks_dir = runtime_root / ".locks"
    if locks_dir.exists() and not locks_dir.is_symlink() and locks_dir.is_dir():
        try:
            with os.scandir(locks_dir) as entries:
                for entry in entries:
                    if not entry.name.endswith(".lock"):
                        continue
                    lock_file = Path(entry.path)
                    if _active_backend_lock(lock_file) is None and not lock_file.exists():
                        removed += 1
        except OSError:
            pass
    return removed


def _lock_path(data_dir, backend):
    base = validate_data_dir(data_dir)
    runtime_root, _, _ = runtime_paths(base, backend)
    locks_dir = runtime_root / ".locks"
    _assert_dir_chain_safe(base, locks_dir)
    return locks_dir / f"{backend}.lock"


def _active_backend_lock(lock_file):
    if not lock_file.exists() or lock_file.is_symlink():
        return None
    try:
        data = json.loads(lock_file.read_text(encoding="utf-8"))
        pid = int(data.get("pid", 0))
    except (OSError, ValueError, TypeError):
        # Avoid unlinking a brand-new lock file that another process just created and is finishing writing.
        try:
            age = time.time() - lock_file.stat().st_mtime
        except OSError:
            return None
        if age < 2.0:
            return {"pid": 0, "operation": "initializing"}
        try:
            lock_file.unlink()
        except OSError:
            pass
        return None
    if _pid_alive(pid):
        return data
    try:
        lock_file.unlink()
    except OSError:
        pass
    return None


@contextmanager
def backend_busy_lock(data_dir, backend, operation):
    lock_file = _lock_path(data_dir, backend)
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    _assert_not_symlink(lock_file.parent, "backend locks directory")
    _assert_not_symlink(lock_file, "backend lock file")
    token = uuid4().hex
    payload = json.dumps(
        {"pid": os.getpid(), "token": token, "operation": operation, "started_at": _now_iso()}
    ).encode("utf-8")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | O_NOFOLLOW_FLAG
    for attempt in range(2):
        try:
            fd = os.open(lock_file, flags, 0o600)
            with os.fdopen(fd, "wb") as handle:
                handle.write(payload)
                handle.flush()
            break
        except FileExistsError:
            active = _active_backend_lock(lock_file)
            if active is not None:
                raise CadError(
                    409,
                    "backend_busy",
                    f"Backend '{backend}' is busy with '{active.get('operation', 'job')}' (pid {active.get('pid')}).",
                    backend=backend,
                )
            if attempt == 1:
                raise CadError(409, "backend_busy", f"Backend '{backend}' is currently busy.", backend=backend)
    try:
        yield lock_file
    finally:
        try:
            current = json.loads(lock_file.read_text(encoding="utf-8"))
            if int(current.get("pid", 0)) == os.getpid() and current.get("token") == token:
                lock_file.unlink()
        except (OSError, ValueError, TypeError):
            pass


def _venv_python_candidates(venv_dir):
    if os.name == "nt":
        return (venv_dir / "Scripts" / "python.exe", venv_dir / "bin" / "python")
    return (venv_dir / "bin" / "python", venv_dir / "Scripts" / "python.exe")


def _find_venv_python(venv_dir):
    for candidate in _venv_python_candidates(venv_dir):
        if candidate.exists():
            return candidate
    return _venv_python_candidates(venv_dir)[0]


def isolated_env(data_dir, extra=None):
    runtime_root, tmp_root, _ = runtime_paths(data_dir)
    runtime_root.mkdir(parents=True, exist_ok=True)
    tmp_root.mkdir(parents=True, exist_ok=True)
    subdirs = {
        "pip_cache": tmp_root / "pip-cache",
        "xdg_cache": tmp_root / "cache",
        "xdg_config": tmp_root / "config",
        "pycache": tmp_root / "pycache",
        "home": tmp_root / "home",
    }
    for subdir in subdirs.values():
        _assert_not_symlink(subdir, subdir.name)
        subdir.mkdir(parents=True, exist_ok=True)
    allowed_keys = set(ALLOWED_ENV_KEYS)
    if os.name == "nt":
        allowed_keys.update(WINDOWS_ALLOWED_ENV_KEYS)
    env = {k: v for k, v in os.environ.items() if k in allowed_keys}
    if "PATH" not in env:
        env["PATH"] = os.defpath
    env.update({
        "HOME": str(subdirs["home"]),
        "TMPDIR": str(tmp_root),
        "TEMP": str(tmp_root),
        "TMP": str(tmp_root),
        "PIP_CACHE_DIR": str(subdirs["pip_cache"]),
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        "XDG_CACHE_HOME": str(subdirs["xdg_cache"]),
        "XDG_CONFIG_HOME": str(subdirs["xdg_config"]),
        "PYTHONPYCACHEPREFIX": str(subdirs["pycache"]),
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    })
    if extra:
        env.update(extra)
    return env, tmp_root, subdirs["pip_cache"]


def _write_json_atomic(path, payload):
    _assert_not_symlink(path.parent, "receipt directory")
    _assert_not_symlink(path, path.name)
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    tmp_path = path.parent / (".install-" + uuid4().hex + ".tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | O_NOFOLLOW_FLAG
    fd = os.open(tmp_path, flags, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    finally:
        try:
            tmp_path.unlink()
        except FileNotFoundError:
            pass
    return path


def _read_receipt(backend_dir):
    receipt_path = backend_dir / "install.json"
    if not receipt_path.exists() or receipt_path.is_symlink() or not receipt_path.is_file():
        return None, None
    try:
        data = json.loads(receipt_path.read_text(encoding="utf-8"))
        return (data if isinstance(data, dict) else None), receipt_path
    except (OSError, ValueError):
        return None, None


def _is_valid_receipt(receipt, backend):
    return (
        isinstance(receipt, dict)
        and receipt.get("backend") == backend
        and receipt.get("status") == "installed"
        and receipt.get("verified") is True
    )


def _swap_staged_backend_dir(staging_dir, backend_dir, tmp_root):
    """Atomically swap a verified staging directory into backend_dir with rollback on failure."""
    _assert_not_symlink(staging_dir, "staging directory")
    backend_dir.parent.mkdir(parents=True, exist_ok=True)
    backup_dir = None
    if backend_dir.exists() or backend_dir.is_symlink():
        _assert_not_symlink(backend_dir, f"runtime/{backend_dir.name}")
        backup_dir = tmp_root / f".backup-{backend_dir.name}-{uuid4().hex}"
        os.replace(backend_dir, backup_dir)
    try:
        os.replace(staging_dir, backend_dir)
    except Exception:
        if backup_dir is not None and backup_dir.exists() and not backend_dir.exists():
            try:
                os.replace(backup_dir, backend_dir)
            except OSError:
                pass
        raise
    else:
        if backup_dir is not None and backup_dir.exists():
            shutil.rmtree(backup_dir, ignore_errors=True)


def _validate_download_url(url):
    if not isinstance(url, str) or not url:
        raise CadError(400, "invalid_url", "Download URL must be a non-empty HTTPS URL.")
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not host or parsed.username or parsed.password:
        raise CadError(403, "unsafe_url", "Only authenticated-free HTTPS URLs on trusted hosts are allowed.")
    if host not in ALLOWED_DOWNLOAD_HOSTS and not host.endswith((".githubusercontent.com", ".openscad.org")):
        raise CadError(403, "unsafe_url", f"Download host '{host}' is outside the trusted CAD release hosts.")
    return url


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        resolved = urllib.parse.urljoin(req.full_url, newurl)
        _validate_download_url(resolved)
        return super().redirect_request(req, fp, code, msg, headers, resolved)


def _http_opener():
    return urllib.request.build_opener(_SafeRedirectHandler())


def _fetch_json(url, timeout=30):
    _validate_download_url(url)
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Rocko-CAD-Studio/0.3.6",
            "Accept": "application/vnd.github+json",
        },
    )
    opener = _http_opener()
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read(4 * 1024 * 1024)
    except urllib.error.URLError as exc:
        raise CadError(502, "download_failed", f"Failed to query release metadata from {url}: {exc}") from exc
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise CadError(502, "download_failed", f"Invalid JSON received from {url}.") from exc


def _fetch_text(url, timeout=30, max_bytes=262144):
    _validate_download_url(url)
    req = urllib.request.Request(url, headers={"User-Agent": "Rocko-CAD-Studio/0.3.6"})
    opener = _http_opener()
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read(max_bytes + 1)
    except urllib.error.URLError as exc:
        raise CadError(502, "download_failed", f"Failed to fetch checksum metadata from {url}: {exc}") from exc
    if len(raw) > max_bytes:
        raise CadError(413, "download_too_large", "Checksum file exceeded maximum allowed size.")
    return raw.decode("utf-8", errors="replace")


def _parse_sha256_text(text, asset_name):
    target_lower = asset_name.lower()
    fallback_hex = None
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        match = re.match(r"^([0-9a-fA-F]{64})(?:\s+\*?(.+))?$", line)
        if not match:
            continue
        digest = match.group(1).lower()
        filename = (match.group(2) or "").strip()
        if filename:
            if Path(filename).name.lower() == target_lower:
                return digest
        elif fallback_hex is None:
            fallback_hex = digest
    return fallback_hex


def _extract_release_sha256(release_data, asset_name, timeout=30):
    if asset_name in PINNED_APPIMAGE_SHA256:
        return PINNED_APPIMAGE_SHA256[asset_name].lower()
    releases = release_data if isinstance(release_data, list) else ([release_data] if isinstance(release_data, dict) else [])
    target_lower = asset_name.lower()
    checksum_urls = []
    for release in releases:
        if not isinstance(release, dict):
            continue
        assets = release.get("assets") or []
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            name = str(asset.get("name") or "")
            low = name.lower()
            if low == target_lower:
                digest_field = str(asset.get("digest") or "").strip().lower()
                if digest_field.startswith("sha256:") and re.fullmatch(r"sha256:[0-9a-f]{64}", digest_field):
                    return digest_field.split(":", 1)[1]
                sha_field = str(asset.get("sha256") or "").strip().lower()
                if re.fullmatch(r"[0-9a-f]{64}", sha_field):
                    return sha_field
            url = str(asset.get("browser_download_url") or "")
            if url and (
                low.startswith(target_lower) and any(tag in low for tag in (".sha256", "sha256.txt", "-sha256"))
                or low in ("sha256sums", "sha256sums.txt", "checksums.txt")
            ):
                checksum_urls.append(url)
    for url in checksum_urls:
        try:
            text = _fetch_text(url, timeout=timeout)
        except CadError:
            continue
        parsed = _parse_sha256_text(text, asset_name)
        if parsed:
            return parsed
    return None


def _download_file(url, dest_path, tmp_root, timeout=DEFAULT_INSTALL_TIMEOUT, max_bytes=MAX_DOWNLOAD_BYTES):
    _validate_download_url(url)
    _assert_not_symlink(dest_path.parent, "download destination directory")
    _assert_not_symlink(dest_path, dest_path.name)
    tmp_root.mkdir(parents=True, exist_ok=True)
    tmp_file = tmp_root / (".dl-" + uuid4().hex + ".part")
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Rocko-CAD-Studio/0.3.6"},
    )
    opener = _http_opener()
    digest = hashlib.sha256()
    total = 0
    try:
        with opener.open(req, timeout=timeout) as resp:
            content_length = resp.headers.get("Content-Length")
            if content_length and content_length.isdigit() and int(content_length) > max_bytes:
                raise CadError(
                    413,
                    "download_too_large",
                    f"Release asset exceeds maximum allowed download size ({max_bytes} bytes).",
                )
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | O_NOFOLLOW_FLAG
            fd = os.open(tmp_file, flags, 0o600)
            with os.fdopen(fd, "wb") as handle:
                while True:
                    chunk = resp.read(DOWNLOAD_CHUNK_BYTES)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        raise CadError(
                            413,
                            "download_too_large",
                            f"Download exceeded maximum allowed size ({max_bytes} bytes).",
                        )
                    digest.update(chunk)
                    handle.write(chunk)
                handle.flush()
                os.fsync(handle.fileno())
                _evict_page_cache(handle.fileno(), total)
        if total == 0:
            raise CadError(502, "download_failed", "Downloaded release asset was empty.")
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(tmp_file), str(dest_path))
        return total, digest.hexdigest()
    except CadError:
        try:
            tmp_file.unlink()
        except FileNotFoundError:
            pass
        raise
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        try:
            tmp_file.unlink()
        except FileNotFoundError:
            pass
        raise CadError(502, "download_failed", f"Failed to download {url}: {exc}") from exc


def _safe_asset_filename(name, fallback):
    clean = Path(str(name or "")).name
    if not clean or not re.fullmatch(r"[A-Za-z0-9._+-]{1,160}", clean) or clean in {".", ".."}:
        return fallback
    return clean


def select_freecad_asset(release_data):
    """Select Linux x86_64 FreeCAD AppImage asset (case-insensitive, excluding .zsync)."""
    if not isinstance(release_data, dict):
        raise CadError(502, "release_not_found", "Unexpected GitHub release payload for FreeCAD.")
    assets = release_data.get("assets") or []
    tag = str(release_data.get("tag_name") or "")
    candidates = []
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        name = str(asset.get("name") or "")
        url = str(asset.get("browser_download_url") or "")
        low = name.lower()
        if not url or not low.endswith(".appimage"):
            continue
        if any(bad in low for bad in (".zsync", ".sha256", ".asc", ".sig", ".md5")):
            continue
        if any(bad in low for bad in ("arm64", "aarch64", "macos", "darwin", "windows", "win64")):
            continue
        if not any(arch in low for arch in ("x86_64", "amd64")):
            continue
        score = 0
        if low.startswith("freecad_") or low.startswith("freecad-"):
            score += 4
        if "linux-x86_64.appimage" in low:
            score += 4
        if "linux" in low:
            score += 2
        candidates.append((score, name, url))
    if not candidates:
        raise CadError(
            502,
            "release_not_found",
            "No Linux x86_64 FreeCAD AppImage asset found in the latest GitHub release.",
        )
    candidates.sort(key=lambda item: item[0], reverse=True)
    _, best_name, best_url = candidates[0]
    return _safe_asset_filename(best_name, "FreeCAD-Linux-x86_64.AppImage"), best_url, tag


def select_openscad_asset(releases_data):
    """Select Linux x86_64 OpenSCAD AppImage or portable archive, falling back to official AppImage."""
    releases = releases_data if isinstance(releases_data, list) else ([releases_data] if isinstance(releases_data, dict) else [])
    ordered = sorted(
        (r for r in releases if isinstance(r, dict) and not r.get("draft")),
        key=lambda r: (bool(r.get("prerelease")),),
    )
    for release in ordered:
        tag = str(release.get("tag_name") or "")
        assets = release.get("assets") or []
        best = None
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            name = str(asset.get("name") or "")
            url = str(asset.get("browser_download_url") or "")
            low = name.lower()
            if not url:
                continue
            if any(bad in low for bad in (".zsync", ".sha256", ".asc", ".sig", ".md5", "arm64", "aarch64", "macos", "darwin", "win")):
                continue
            is_arch = any(arch in low for arch in ("x86_64", "amd64"))
            if not is_arch:
                continue
            if low.endswith(".appimage"):
                score = 10
            elif low.endswith((".tar.gz", ".tar.xz", ".tar.bz2", ".zip")) and "linux" in low:
                score = 5
            else:
                continue
            if best is None or score > best[0]:
                best = (score, _safe_asset_filename(name, "OpenSCAD-x86_64.AppImage"), url, tag)
        if best is not None:
            return best[1], best[2], best[3]
    fallback_url = BACKEND_CATALOG["openscad"]["fallback_appimage_url"]
    return "OpenSCAD-2021.01-x86_64.AppImage", fallback_url, "2021.01"


def _safe_which(names):
    for candidate in names:
        found = shutil.which(candidate)
        if not found or _is_c_drive_path(found):
            continue
        try:
            resolved = Path(found).resolve()
        except OSError:
            continue
        if _is_c_drive_path(resolved):
            continue
        return found
    return None


def _verify_cli_version(executable, env, cwd=None, timeout=30):
    try:
        proc = subprocess.run(
            [str(executable), "--version"],
            cwd=str(cwd) if cwd else None,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            shell=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, None, str(exc)
    combined = "\n".join(part for part in (proc.stdout, proc.stderr) if part).strip()
    if proc.returncode != 0:
        return False, None, truncate_output(combined or f"Exited with code {proc.returncode}", 600)
    first_line = next((line.strip() for line in combined.splitlines() if line.strip()), "verified")
    return True, first_line[:160], truncate_output(combined, 600)


def _check_extracted_size(root_dir, max_bytes=MAX_EXTRACT_BYTES):
    total = 0
    for dirpath, _dirnames, filenames in os.walk(root_dir, followlinks=False):
        for fname in filenames:
            fpath = Path(dirpath) / fname
            try:
                st = fpath.lstat()
            except OSError:
                continue
            if stat.S_ISREG(st.st_mode):
                total += st.st_size
                if total > max_bytes:
                    raise CadError(
                        413,
                        "extract_too_large",
                        f"Extracted runtime exceeds maximum allowed size ({max_bytes} bytes).",
                    )
    return total


def _safe_extract_archive(archive_path, extract_dir, max_bytes=MAX_EXTRACT_BYTES):
    _assert_not_symlink(extract_dir, "extract directory")
    extract_dir.mkdir(parents=True, exist_ok=True)
    extract_resolved = extract_dir.resolve()
    declared_total = 0
    actual_total = 0
    low = archive_path.name.lower()
    if low.endswith(".zip"):
        with zipfile.ZipFile(archive_path, "r") as zf:
            for info in zf.infolist():
                member_name = info.filename.replace("\\", "/")
                if member_name.startswith("/") or ".." in Path(member_name).parts or ":" in member_name:
                    raise CadError(403, "unsafe_archive", f"Unsafe archive entry: {member_name}")
                unix_mode = (info.external_attr >> 16) & 0o170000
                if unix_mode == stat.S_IFLNK:
                    raise CadError(403, "unsafe_archive", f"Symlink entry forbidden in archive: {member_name}")
                if unix_mode and unix_mode not in (stat.S_IFREG, stat.S_IFDIR):
                    raise CadError(403, "unsafe_archive", f"Unsupported file type in archive: {member_name}")
                declared_total += max(0, info.file_size)
                if declared_total > max_bytes:
                    raise CadError(413, "extract_too_large", "Archive exceeds maximum extraction size.")
                dest = (extract_dir / member_name).resolve()
                if not dest.is_relative_to(extract_resolved):
                    raise CadError(403, "unsafe_archive", "Archive entry escapes extraction directory.")
                if info.is_dir():
                    dest.mkdir(parents=True, exist_ok=True)
                else:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    _assert_not_symlink(dest, member_name)
                    written_bytes = 0
                    with zf.open(info, "r") as src, open(dest, "wb") as dst:
                        while True:
                            chunk = src.read(DOWNLOAD_CHUNK_BYTES)
                            if not chunk:
                                break
                            actual_total += len(chunk)
                            if actual_total > max_bytes:
                                raise CadError(413, "extract_too_large", "Archive exceeds maximum extraction size.")
                            dst.write(chunk)
                            written_bytes += len(chunk)
                        if written_bytes >= FADV_THRESHOLD_BYTES:
                            dst.flush()
                            os.fsync(dst.fileno())
                        _evict_page_cache(dst.fileno(), written_bytes)
    else:
        with tarfile.open(archive_path, "r:*") as tf:
            for member in tf.getmembers():
                member_name = member.name.replace("\\", "/")
                if member_name.startswith("/") or ".." in Path(member_name).parts or ":" in member_name:
                    raise CadError(403, "unsafe_archive", f"Unsafe archive entry: {member_name}")
                if member.isdev() or member.isfifo():
                    raise CadError(403, "unsafe_archive", f"Special device entry forbidden in archive: {member_name}")
                if member.issym() or member.islnk():
                    link_target = (extract_dir / Path(member_name).parent / member.linkname).resolve()
                    if not link_target.is_relative_to(extract_resolved):
                        raise CadError(403, "unsafe_archive", f"Archive link escapes target directory: {member_name}")
                declared_total += max(0, member.size)
                if declared_total > max_bytes:
                    raise CadError(413, "extract_too_large", "Archive exceeds maximum extraction size.")
                dest = (extract_dir / member_name).resolve()
                if not dest.is_relative_to(extract_resolved):
                    raise CadError(403, "unsafe_archive", "Archive entry escapes extraction directory.")
            tf.extractall(extract_dir, filter="data")
        _check_extracted_size(extract_dir, max_bytes)


def _locate_extracted_binary(root_dir, names, backend_dir):
    backend_resolved = backend_dir.resolve()
    direct_candidates = []
    for name in names:
        direct_candidates.extend([
            root_dir / "usr" / "bin" / name,
            root_dir / "bin" / name,
            root_dir / name,
        ])
    for candidate in direct_candidates:
        if candidate.exists():
            resolved = candidate.resolve()
            if resolved.is_relative_to(backend_resolved) and resolved.is_file():
                return candidate

    lower_names = {n.lower() for n in names}
    for dirpath, _dirnames, filenames in os.walk(root_dir, followlinks=False):
        for fname in filenames:
            if fname.lower() in lower_names:
                candidate = Path(dirpath) / fname
                resolved = candidate.resolve()
                if resolved.is_relative_to(backend_resolved) and resolved.is_file():
                    return candidate

    apprun = root_dir / "AppRun"
    if apprun.exists():
        resolved = apprun.resolve()
        if resolved.is_relative_to(backend_resolved) and resolved.is_file():
            return apprun
    return None


def _link_managed_binary(bin_path, target_bin, backend_dir):
    backend_resolved = backend_dir.resolve()
    target_resolved = target_bin.resolve()
    if not target_resolved.is_relative_to(backend_resolved):
        raise CadError(403, "path_forbidden", "Target binary must reside inside the backend runtime directory.")
    _assert_not_symlink(bin_path.parent, "runtime bin directory")
    bin_path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(target_resolved, 0o755)
    if bin_path.exists() or bin_path.is_symlink():
        bin_path.unlink()
    rel_target = os.path.relpath(target_bin, bin_path.parent)
    try:
        os.symlink(rel_target, bin_path)
    except OSError:
        _write_exec_wrapper(bin_path, target_bin, appdir=None)
    return bin_path


_APPDIR_LIB_SUBDIRS = (
    Path("usr") / "lib",
    Path("usr") / "lib" / "x86_64-linux-gnu",
    Path("lib"),
    Path("lib") / "x86_64-linux-gnu",
)


def _ensure_appdir_executable(appdir, target_bin, backend_dir):
    """Ensure extracted AppImage binary and AppRun have executable permissions (0755)."""
    backend_resolved = backend_dir.resolve()
    candidates = [target_bin]
    if appdir is not None:
        candidates.extend([
            appdir / "AppRun",
            appdir / "usr" / "bin" / target_bin.name,
        ])
    seen = set()
    for cand in candidates:
        key = str(cand)
        if key in seen or not cand.exists() or cand.is_symlink():
            continue
        seen.add(key)
        resolved = cand.resolve()
        if resolved.is_relative_to(backend_resolved) and resolved.is_file():
            os.chmod(resolved, 0o755)


def _collect_appdir_lib_paths(appdir, probe_appdir=None):
    if appdir is None:
        return []
    probe = probe_appdir if probe_appdir is not None else appdir
    return [str(appdir / rel) for rel in _APPDIR_LIB_SUBDIRS if (probe / rel).is_dir()]


def _write_exec_wrapper(bin_path, target_bin, appdir=None, *, check_appdir=None):
    _assert_not_symlink(bin_path.parent, "runtime bin directory")
    bin_path.parent.mkdir(parents=True, exist_ok=True)
    if target_bin.exists() and not target_bin.is_symlink() and target_bin.is_file():
        os.chmod(target_bin, 0o755)
    if appdir is not None:
        apprun = appdir / "AppRun"
        if apprun.exists() and not apprun.is_symlink() and apprun.is_file():
            os.chmod(apprun, 0o755)
    lines = ["#!/bin/sh", "set -e"]
    if appdir is not None:
        lines.append(f"export APPDIR={shlex.quote(str(appdir))}")
        existing_libs = ":".join(_collect_appdir_lib_paths(appdir, check_appdir))
        if existing_libs:
            lines.append(
                f'export LD_LIBRARY_PATH={shlex.quote(existing_libs)}"${{LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}}"'
            )
    lines.append(f'exec {shlex.quote(str(target_bin))} "$@"')
    tmp_path = bin_path.parent / (".wrap-" + uuid4().hex + ".tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | O_NOFOLLOW_FLAG
    fd = os.open(tmp_path, flags, 0o755)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write("\n".join(lines) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_path, 0o755)
        os.replace(tmp_path, bin_path)
        os.chmod(bin_path, 0o755)
    finally:
        try:
            tmp_path.unlink()
        except FileNotFoundError:
            pass
    return bin_path


def _install_cadquery(args, data_dir, timeout_seconds):
    meta = BACKEND_CATALOG["cadquery"]
    _, tmp_root, backend_dir = runtime_paths(data_dir, "cadquery")
    env, tmp_root, pip_cache = isolated_env(data_dir)
    final_venv_dir = backend_dir / "venv"
    _assert_not_symlink(final_venv_dir, "cadquery venv")

    requested = args.get("packages") or list(meta["default_packages"])
    if not requested or any(pkg not in CADQUERY_ALLOWED_PACKAGES for pkg in requested):
        raise CadError(400, "invalid_packages", "Packages must be drawn from cadquery, trimesh, manifold3d.")
    allow_fallback = args.get("allow_fallback", True)

    staging_dir = tmp_root / f".stage-cadquery-{uuid4().hex}"
    staging_dir.mkdir(parents=True, exist_ok=False)
    try:
        staging_venv = staging_dir / "venv"
        try:
            proc = subprocess.run(
                [sys.executable, "-m", "venv", str(staging_venv)],
                cwd=str(staging_dir),
                env=env,
                capture_output=True,
                text=True,
                timeout=min(timeout_seconds, 180),
                shell=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise CadError(504, "install_timeout", "Timed out creating isolated CadQuery venv.") from exc
        staging_python = _find_venv_python(staging_venv)
        if proc.returncode != 0 or not staging_python.exists():
            raise CadError(
                500,
                "install_failed",
                "Failed to create isolated Python venv for CadQuery.",
                stderr=truncate_output(proc.stderr or proc.stdout, 1000),
            )

        def run_pip(packages):
            cmd = [
                str(staging_python), "-m", "pip", "install",
                "--no-input",
                "--cache-dir", str(pip_cache),
                *packages,
            ]
            try:
                return subprocess.run(
                    cmd,
                    cwd=str(staging_dir),
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=timeout_seconds,
                    shell=False,
                )
            except subprocess.TimeoutExpired as exc:
                raise CadError(504, "install_timeout", f"Timed out installing {', '.join(packages)}.") from exc

        installed_packages = list(requested)
        fallback_used = False
        notes = []

        pip_proc = run_pip(installed_packages)
        if pip_proc.returncode != 0:
            primary_err = truncate_output(pip_proc.stderr or pip_proc.stdout, 800)
            if allow_fallback and installed_packages == ["cadquery"]:
                notes.append(f"Primary cadquery install failed ({primary_err[:200]}); falling back to trimesh + manifold3d.")
                installed_packages = list(meta["fallback_packages"])
                fallback_used = True
                fb_proc = run_pip(installed_packages)
                if fb_proc.returncode != 0:
                    raise CadError(
                        502,
                        "install_failed",
                        "Both cadquery and fallback trimesh+manifold3d installs failed.",
                        stderr=truncate_output(fb_proc.stderr or fb_proc.stdout, 1000),
                    )
            else:
                raise CadError(
                    502,
                    "install_failed",
                    f"pip failed installing {', '.join(installed_packages)}.",
                    stderr=primary_err,
                )

        verify_code = (
            "import importlib, json, sys\n"
            "pkgs = json.loads(sys.argv[1])\n"
            "versions = {}\n"
            "for name in pkgs:\n"
            "    mod = importlib.import_module(name)\n"
            "    versions[name] = str(getattr(mod, '__version__', 'installed'))\n"
            "print(json.dumps({'versions': versions}))\n"
        )
        try:
            verify_proc = subprocess.run(
                [str(staging_python), "-I", "-c", verify_code, json.dumps(installed_packages)],
                cwd=str(staging_dir),
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
                shell=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise CadError(504, "verify_timeout", "Timed out verifying CadQuery venv imports.") from exc

        if verify_proc.returncode != 0:
            raise CadError(
                500,
                "verify_failed",
                "Installed packages failed import verification in isolated venv.",
                stderr=truncate_output(verify_proc.stderr or verify_proc.stdout, 800),
            )
        try:
            parsed = json.loads(verify_proc.stdout.strip().splitlines()[-1])
            package_versions = parsed.get("versions", {})
        except (IndexError, ValueError, TypeError):
            package_versions = {pkg: "installed" for pkg in installed_packages}

        cadquery_available = "cadquery" in package_versions
        primary_version = (
            package_versions.get("cadquery")
            or next(iter(package_versions.values()), "installed")
        )

        final_venv_python = final_venv_dir / staging_python.relative_to(staging_venv)
        receipt = {
            "schema_version": 1,
            "backend": "cadquery",
            "name": meta["name"],
            "status": "installed",
            "source": "pip_venv",
            "repository": meta["repository"],
            "repository_url": meta["repository_url"],
            "license": meta["license"],
            "license_accepted": True,
            "installed_at": _now_iso(),
            "venv_path": str(final_venv_dir),
            "python_path": str(final_venv_python),
            "executable": str(final_venv_python),
            "packages": installed_packages,
            "package_versions": package_versions,
            "cadquery_available": cadquery_available,
            "fallback_used": fallback_used,
            "version": primary_version,
            "verified": True,
        }
        _write_json_atomic(staging_dir / "install.json", receipt)
        _swap_staged_backend_dir(staging_dir, backend_dir, tmp_root)
    finally:
        if staging_dir.exists():
            shutil.rmtree(staging_dir, ignore_errors=True)

    receipt_path = backend_dir / "install.json"
    return {
        "backend": "cadquery",
        "name": meta["name"],
        "installed": True,
        "ready": True,
        "source": "pip_venv",
        "path": str(final_venv_python),
        "executable": str(final_venv_python),
        "venv_path": str(final_venv_dir),
        "receipt_path": str(receipt_path),
        "version": primary_version,
        "repository": meta["repository"],
        "repository_url": meta["repository_url"],
        "license": meta["license"],
        "license_accepted": True,
        "packages": installed_packages,
        "package_versions": package_versions,
        "fallback_used": fallback_used,
        "verified": True,
        "notes": notes,
    }


def _install_appimage_backend(backend, args, data_dir, timeout_seconds):
    meta = BACKEND_CATALOG[backend]
    _, tmp_root, backend_dir = runtime_paths(data_dir, backend)
    env, tmp_root, _ = isolated_env(data_dir)
    bin_name = meta["bin_name"]
    final_bin_path = backend_dir / "bin" / bin_name
    force = bool(args.get("force", False))

    if backend == "openscad" and not force:
        system_bin = _safe_which(meta["which_names"])
        if system_bin:
            ok, version, detail = _verify_cli_version(system_bin, env, cwd=tmp_root)
            if ok:
                staging_dir = tmp_root / f".stage-{backend}-{uuid4().hex}"
                staging_dir.mkdir(parents=True, exist_ok=False)
                try:
                    receipt = {
                        "schema_version": 1,
                        "backend": backend,
                        "name": meta["name"],
                        "status": "installed",
                        "source": "system_path",
                        "repository": meta["repository"],
                        "repository_url": meta["repository_url"],
                        "license": meta["license"],
                        "license_accepted": True,
                        "installed_at": _now_iso(),
                        "executable": system_bin,
                        "version": version,
                        "verified": True,
                    }
                    _write_json_atomic(staging_dir / "install.json", receipt)
                    _swap_staged_backend_dir(staging_dir, backend_dir, tmp_root)
                finally:
                    if staging_dir.exists():
                        shutil.rmtree(staging_dir, ignore_errors=True)
                return {
                    "backend": backend,
                    "name": meta["name"],
                    "installed": True,
                    "ready": True,
                    "source": "system_path",
                    "path": system_bin,
                    "executable": system_bin,
                    "receipt_path": str(backend_dir / "install.json"),
                    "version": version,
                    "repository": meta["repository"],
                    "repository_url": meta["repository_url"],
                    "license": meta["license"],
                    "license_accepted": True,
                    "verified": True,
                    "notes": ["Detected existing system binary via PATH."],
                }

    if backend == "freecad":
        release_data = _fetch_json(meta["releases_api_url"], timeout=min(timeout_seconds, 60))
        asset_name, download_url, tag_name = select_freecad_asset(release_data)
        expected_sha256 = _extract_release_sha256(release_data, asset_name, timeout=min(timeout_seconds, 30))
    else:
        try:
            releases_data = _fetch_json(meta["releases_api_url"], timeout=min(timeout_seconds, 60))
        except CadError:
            releases_data = []
        asset_name, download_url, tag_name = select_openscad_asset(releases_data)
        expected_sha256 = _extract_release_sha256(releases_data, asset_name, timeout=min(timeout_seconds, 30))
        if expected_sha256 is None and download_url.startswith("https://files.openscad.org/"):
            try:
                sha_text = _fetch_text(download_url + ".sha256", timeout=min(timeout_seconds, 30))
                expected_sha256 = _parse_sha256_text(sha_text, asset_name)
            except CadError:
                expected_sha256 = None

    if not expected_sha256:
        raise CadError(
            502,
            "checksum_missing",
            f"Refusing to execute unverified {meta['name']} release asset '{asset_name}' without a published SHA-256 digest.",
            asset_name=asset_name,
            download_url=download_url,
        )

    staging_dir = tmp_root / f".stage-{backend}-{uuid4().hex}"
    staging_dir.mkdir(parents=True, exist_ok=False)
    try:
        staging_bin_path = staging_dir / "bin" / bin_name
        asset_path = staging_dir / asset_name
        _assert_not_symlink(asset_path, asset_name)
        size_bytes, asset_sha256 = _download_file(
            download_url,
            asset_path,
            tmp_root,
            timeout=timeout_seconds,
            max_bytes=MAX_DOWNLOAD_BYTES,
        )
        if not hmac.compare_digest(asset_sha256.lower(), expected_sha256.lower()):
            try:
                asset_path.unlink()
            except FileNotFoundError:
                pass
            raise CadError(
                502,
                "checksum_mismatch",
                f"SHA-256 verification failed for {asset_name}; downloaded artifact was deleted.",
                asset_name=asset_name,
                expected_sha256=expected_sha256.lower(),
                actual_sha256=asset_sha256.lower(),
            )

        notes = []
        source_kind = "appimage"
        target_bin = asset_path
        wrapper_appdir_rel = None
        used_wrapper = False

        if asset_name.lower().endswith(".appimage"):
            os.chmod(asset_path, 0o755)
            direct_ok, version, direct_detail = _verify_cli_version(asset_path, env, cwd=staging_dir)
            if direct_ok:
                _link_managed_binary(staging_bin_path, asset_path, staging_dir)
                used_wrapper = not staging_bin_path.is_symlink()
                source_kind = "appimage"
            else:
                notes.append(f"Direct AppImage run unavailable ({direct_detail[:120]}); extracting via --appimage-extract.")
                squashfs_root = staging_dir / "squashfs-root"
                _assert_not_symlink(squashfs_root, "squashfs-root")
                try:
                    extract_proc = subprocess.run(
                        [str(asset_path), "--appimage-extract"],
                        cwd=str(staging_dir),
                        env=env,
                        capture_output=True,
                        text=True,
                        timeout=timeout_seconds,
                        shell=False,
                    )
                except subprocess.TimeoutExpired as exc:
                    raise CadError(504, "install_timeout", f"Timed out extracting {asset_name}.") from exc
                if extract_proc.returncode != 0 or not squashfs_root.is_dir() or squashfs_root.is_symlink():
                    raise CadError(
                        500,
                        "extract_failed",
                        f"Failed to extract {asset_name} using --appimage-extract.",
                        stderr=truncate_output(extract_proc.stderr or extract_proc.stdout, 800),
                    )
                _check_extracted_size(squashfs_root, MAX_EXTRACT_BYTES)
                located = _locate_extracted_binary(squashfs_root, meta["which_names"], staging_dir)
                if located is None:
                    raise CadError(
                        500,
                        "binary_not_found",
                        f"Could not locate {bin_name} inside extracted {asset_name}.",
                    )
                target_bin = located
                source_kind = "appimage_extracted"
                _ensure_appdir_executable(squashfs_root, target_bin, staging_dir)
                # Always emit a POSIX shell wrapper setting APPDIR and LD_LIBRARY_PATH instead of a fragile
                # symlink or raw copy that loses $ORIGIN/../lib RPATH when data/ is copied across filesystems.
                _write_exec_wrapper(staging_bin_path, target_bin, appdir=squashfs_root)
                used_wrapper = True
                wrapper_appdir_rel = squashfs_root.relative_to(staging_dir)
                ok, version, detail = _verify_cli_version(staging_bin_path, env, cwd=staging_dir)
                if not ok:
                    raise CadError(
                        500,
                        "verify_failed",
                        f"Extracted {meta['name']} binary failed --version check.",
                        stderr=detail,
                    )
        else:
            extract_dir = staging_dir / "extracted"
            _assert_not_symlink(extract_dir, "extracted")
            _safe_extract_archive(asset_path, extract_dir, MAX_EXTRACT_BYTES)
            located = _locate_extracted_binary(extract_dir, meta["which_names"], staging_dir)
            if located is None:
                raise CadError(500, "binary_not_found", f"Could not locate {bin_name} inside archive {asset_name}.")
            target_bin = located
            source_kind = "archive"
            _link_managed_binary(staging_bin_path, target_bin, staging_dir)
            used_wrapper = not staging_bin_path.is_symlink()
            ok, version, detail = _verify_cli_version(staging_bin_path, env, cwd=staging_dir)
            if not ok:
                raise CadError(500, "verify_failed", f"{meta['name']} failed --version check.", stderr=detail)

        final_target_bin = backend_dir / target_bin.relative_to(staging_dir)
        if used_wrapper:
            final_appdir = (backend_dir / wrapper_appdir_rel) if wrapper_appdir_rel is not None else None
            probe_appdir = (staging_dir / wrapper_appdir_rel) if wrapper_appdir_rel is not None else None
            _write_exec_wrapper(staging_bin_path, final_target_bin, appdir=final_appdir, check_appdir=probe_appdir)

        version_text = version or tag_name or "installed"
        receipt = {
            "schema_version": 1,
            "backend": backend,
            "name": meta["name"],
            "status": "installed",
            "source": source_kind,
            "repository": meta["repository"],
            "repository_url": meta["repository_url"],
            "license": meta["license"],
            "license_accepted": True,
            "installed_at": _now_iso(),
            "executable": str(final_bin_path),
            "target_binary": str(final_target_bin),
            "asset_name": asset_name,
            "download_url": download_url,
            "size_bytes": size_bytes,
            "sha256": asset_sha256,
            "sha256_verified": True,
            "version": version_text,
            "verified": True,
        }
        _write_json_atomic(staging_dir / "install.json", receipt)
        _swap_staged_backend_dir(staging_dir, backend_dir, tmp_root)
    finally:
        if staging_dir.exists():
            shutil.rmtree(staging_dir, ignore_errors=True)

    return {
        "backend": backend,
        "name": meta["name"],
        "installed": True,
        "ready": True,
        "source": source_kind,
        "path": str(final_bin_path),
        "executable": str(final_bin_path),
        "receipt_path": str(backend_dir / "install.json"),
        "version": version_text,
        "repository": meta["repository"],
        "repository_url": meta["repository_url"],
        "license": meta["license"],
        "license_accepted": True,
        "sha256": asset_sha256,
        "sha256_verified": True,
        "download_url": download_url,
        "verified": True,
        "notes": notes,
    }


def backend_install(args, data_dir):
    backend = args["backend"]
    if backend not in BACKEND_CATALOG:
        raise CadError(400, "unknown_backend", f"Unsupported CAD backend: {backend}")
    meta = BACKEND_CATALOG[backend]
    if args.get("accept_license") is not True:
        raise CadError(
            400,
            "license_required",
            f"Explicit license acceptance (accept_license=True) is required before installing {meta['name']}. "
            f"Upstream: {meta['repository_url']} ({meta['license']}).",
            backend=backend,
            repository=meta["repository"],
            repository_url=meta["repository_url"],
            license=meta["license"],
            license_url=meta["license_url"],
        )
    timeout_seconds = int(args.get("timeout_seconds", DEFAULT_INSTALL_TIMEOUT))
    prune_stale_runtime_temp(data_dir)
    with backend_busy_lock(data_dir, backend, "install"):
        if backend == "cadquery":
            return _install_cadquery(args, data_dir, timeout_seconds)
        return _install_appimage_backend(backend, args, data_dir, timeout_seconds)


def backend_remove(args, data_dir):
    backend = args["backend"]
    if backend not in BACKEND_CATALOG:
        raise CadError(400, "unknown_backend", f"Unsupported CAD backend: {backend}")
    meta = BACKEND_CATALOG[backend]
    _, _, backend_dir = runtime_paths(data_dir, backend)
    prune_stale_runtime_temp(data_dir)
    removed = False
    with backend_busy_lock(data_dir, backend, "remove"):
        if backend_dir.exists():
            _assert_not_symlink(backend_dir, f"runtime/{backend}")
            shutil.rmtree(backend_dir)
            removed = True
    still_on_path = False
    if "which_names" in meta:
        still_on_path = _safe_which(meta["which_names"]) is not None
    else:
        try:
            still_on_path = find_spec("cadquery") is not None
        except (ImportError, ValueError):
            still_on_path = False
    msg = (
        f"Removed managed {meta['name']} runtime from {backend_dir}."
        if removed
        else f"No managed {meta['name']} runtime was installed at {backend_dir}."
    )
    return {
        "backend": backend,
        "removed": removed,
        "path": str(backend_dir),
        "still_on_system_path": still_on_path,
        "message": msg,
    }


def _managed_executable_safe(candidate, backend_dir):
    if _is_c_drive_path(candidate):
        return False
    if not candidate.exists():
        return False
    resolved = candidate.resolve()
    if _is_c_drive_path(resolved):
        return False
    return resolved.is_relative_to(backend_dir.resolve()) and resolved.is_file()


def _detect_cadquery(data_dir):
    meta = BACKEND_CATALOG["cadquery"]
    _, _, backend_dir = runtime_paths(data_dir, "cadquery")
    receipt, receipt_path = _read_receipt(backend_dir)
    venv_dir = backend_dir / "venv"
    venv_python = _find_venv_python(venv_dir)
    base_info = {
        "backend": "cadquery",
        "name": meta["name"],
        "repository": meta["repository"],
        "repository_url": meta["repository_url"],
        "license": meta["license"],
        "license_url": meta["license_url"],
        "ready": False,
        "installed": False,
        "source": None,
        "path": None,
        "version": None,
        "packages": [],
        "cadquery_available": False,
        "fallback_used": False,
        "receipt_path": None,
    }
    if _is_valid_receipt(receipt, "cadquery") and venv_dir.exists() and not venv_dir.is_symlink() and venv_python.exists():
        resolved_py = venv_python.resolve()
        if not _is_c_drive_path(resolved_py):
            pkgs = list(receipt.get("packages", []))
            cq_avail = bool(receipt.get("cadquery_available", "cadquery" in pkgs))
            base_info.update({
                "ready": True,
                "installed": True,
                "source": receipt.get("source", "pip_venv"),
                "path": str(venv_python),
                "version": receipt.get("version"),
                "packages": pkgs,
                "cadquery_available": cq_avail,
                "fallback_used": bool(receipt.get("fallback_used", False)),
                "receipt_path": str(receipt_path) if receipt_path else None,
            })
            return base_info
    try:
        spec = find_spec("cadquery")
    except (ImportError, ValueError):
        spec = None
    if spec is not None:
        base_info.update({
            "ready": True,
            "installed": True,
            "source": "host_python",
            "path": sys.executable,
            "packages": ["cadquery"],
            "cadquery_available": True,
        })
    return base_info


def _is_expected_cli_name(exec_path, which_names):
    name = Path(exec_path).name
    allowed = set(which_names)
    if os.name == "nt":
        allowed_lower = {n.lower() for n in allowed} | {n.lower() + ".exe" for n in allowed}
        return name.lower() in allowed_lower
    return name in allowed


def _read_wrapper_text(bin_path):
    if not bin_path.exists() or bin_path.is_symlink() or not bin_path.is_file():
        return None
    try:
        if bin_path.stat().st_size > 65536:
            return None
        raw = bin_path.read_bytes()
    except OSError:
        return None
    if not raw.startswith(b"#!/bin/sh\n") and not raw.startswith(b"#!/bin/sh\r\n"):
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _is_healthy_appdir_wrapper(bin_path, expected_target, expected_appdir):
    text = _read_wrapper_text(bin_path)
    if text is None or "\r" in text:
        return False
    if f"export APPDIR={shlex.quote(str(expected_appdir))}" not in text:
        return False
    if f'exec {shlex.quote(str(expected_target))} "$@"' not in text:
        return False
    expected_libs = ":".join(_collect_appdir_lib_paths(expected_appdir))
    if expected_libs:
        expected_ld = f'export LD_LIBRARY_PATH={shlex.quote(expected_libs)}"${{LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}}"'
        if expected_ld not in text:
            return False
    if os.name != "nt":
        if not os.access(bin_path, os.X_OK) or not os.access(expected_target, os.X_OK):
            return False
        apprun = expected_appdir / "AppRun"
        if apprun.exists() and not apprun.is_symlink() and apprun.is_file() and not os.access(apprun, os.X_OK):
            return False
    return True


def _extract_wrapper_exec_target(wrapper_text):
    for line in reversed(wrapper_text.splitlines()):
        stripped = line.strip()
        if stripped.startswith("exec "):
            try:
                tokens = shlex.split(stripped)
            except ValueError:
                return None
            if len(tokens) >= 2 and tokens[0] == "exec":
                return tokens[1]
    return None


def _probe_env(data_dir, *, allow_repair):
    if allow_repair:
        env, _, _ = isolated_env(data_dir)
        return env
    allowed_keys = set(ALLOWED_ENV_KEYS)
    if os.name == "nt":
        allowed_keys.update(WINDOWS_ALLOWED_ENV_KEYS)
    env = {k: v for k, v in os.environ.items() if k in allowed_keys}
    if "PATH" not in env:
        env["PATH"] = os.defpath
    return env


def _probe_cli_executable(bin_path, env, cwd, *, require_zero):
    try:
        proc = subprocess.run(
            [str(bin_path), "--version"],
            cwd=str(cwd) if cwd else None,
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
            shell=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False, None
    combined = "\n".join(part for part in (proc.stdout, proc.stderr) if part).strip()
    if proc.returncode == 0:
        first_line = next((line.strip() for line in combined.splitlines() if line.strip()), None)
        return True, (first_line[:160] if first_line else None)
    if require_zero or proc.returncode in (126, 127):
        return False, None
    return True, None


def _verify_and_repair_managed_cli(backend_dir, bin_path, meta, data_dir, *, allow_repair=True):
    """Verify real executability of a managed CLI binary, auto-repairing extracted AppImages when allowed."""
    if bin_path.parent.is_symlink():
        return False, None
    squashfs_root = backend_dir / "squashfs-root"
    if squashfs_root.exists() and not squashfs_root.is_symlink() and squashfs_root.is_dir():
        located = _locate_extracted_binary(squashfs_root, meta["which_names"], backend_dir)
        if located is None:
            return False, None
        if not _is_healthy_appdir_wrapper(bin_path, located, squashfs_root):
            if not allow_repair:
                return False, None
            try:
                _ensure_appdir_executable(squashfs_root, located, backend_dir)
                _write_exec_wrapper(bin_path, located, appdir=squashfs_root)
            except (OSError, CadError):
                return False, None
        if not _managed_executable_safe(bin_path, backend_dir):
            return False, None
        if os.name != "nt":
            if not os.access(bin_path, os.X_OK) or not os.access(located, os.X_OK):
                return False, None
            env = _probe_env(data_dir, allow_repair=allow_repair)
            ok, version = _probe_cli_executable(bin_path, env, backend_dir, require_zero=True)
            return (True, version) if ok else (False, None)
        return True, None

    if not bin_path.exists() or not _managed_executable_safe(bin_path, backend_dir):
        return False, None
    wrapper_text = _read_wrapper_text(bin_path)
    if wrapper_text is not None:
        if "\r" in wrapper_text:
            return False, None
        exec_target = _extract_wrapper_exec_target(wrapper_text)
        if exec_target:
            target_path = Path(exec_target)
            if not _managed_executable_safe(target_path, backend_dir):
                return False, None
            if os.name != "nt" and not os.access(target_path, os.X_OK):
                if allow_repair and not target_path.is_symlink():
                    try:
                        os.chmod(target_path, 0o755)
                    except OSError:
                        return False, None
                if not os.access(target_path, os.X_OK):
                    return False, None
    if os.name != "nt":
        if not os.access(bin_path, os.X_OK):
            if allow_repair and not bin_path.is_symlink():
                try:
                    os.chmod(bin_path, 0o755)
                except OSError:
                    return False, None
            if not os.access(bin_path, os.X_OK):
                return False, None
        env = _probe_env(data_dir, allow_repair=allow_repair)
        ok, version = _probe_cli_executable(bin_path, env, backend_dir, require_zero=(wrapper_text is None))
        return (True, version) if ok else (False, None)
    return True, None


def _detect_cli_engine(backend, data_dir, *, allow_repair=True):
    meta = BACKEND_CATALOG[backend]
    _, _, backend_dir = runtime_paths(data_dir, backend)
    receipt, receipt_path = _read_receipt(backend_dir)
    bin_path = backend_dir / "bin" / meta["bin_name"]
    base_info = {
        "backend": backend,
        "name": meta["name"],
        "repository": meta["repository"],
        "repository_url": meta["repository_url"],
        "license": meta["license"],
        "license_url": meta["license_url"],
        "ready": False,
        "installed": False,
        "source": None,
        "path": None,
        "version": None,
        "receipt_path": None,
    }
    valid_receipt = _is_valid_receipt(receipt, backend)
    squashfs_root = backend_dir / "squashfs-root"
    has_managed_candidate = (
        bin_path.exists()
        or bin_path.is_symlink()
        or (squashfs_root.exists() and not squashfs_root.is_symlink() and squashfs_root.is_dir())
    )
    if (
        valid_receipt
        and receipt.get("source") != "system_path"
        and has_managed_candidate
        and not bin_path.parent.is_symlink()
    ):
        ok, probed_version = _verify_and_repair_managed_cli(
            backend_dir, bin_path, meta, data_dir, allow_repair=allow_repair
        )
        if ok:
            base_info.update({
                "ready": True,
                "installed": True,
                "source": receipt.get("source", "managed_runtime"),
                "path": str(bin_path),
                "version": probed_version or receipt.get("version"),
                "receipt_path": str(receipt_path) if receipt_path else None,
            })
            return base_info
    if valid_receipt and receipt.get("source") == "system_path":
        exec_path = receipt.get("executable")
        if (
            exec_path
            and not _is_c_drive_path(exec_path)
            and _is_expected_cli_name(exec_path, meta["which_names"])
            and Path(exec_path).is_file()
            and not _is_c_drive_path(Path(exec_path).resolve())
            and (os.name == "nt" or os.access(exec_path, os.X_OK))
        ):
            base_info.update({
                "ready": True,
                "installed": True,
                "source": "system_path",
                "path": str(exec_path),
                "version": receipt.get("version"),
                "receipt_path": str(receipt_path) if receipt_path else None,
            })
            return base_info
    found = _safe_which(meta["which_names"])
    if found:
        base_info.update({
            "ready": True,
            "installed": True,
            "source": "system_path",
            "path": found,
            "version": receipt.get("version") if valid_receipt else None,
            "receipt_path": str(receipt_path) if (valid_receipt and receipt_path) else None,
        })
    return base_info


def detect_all_engines(data_dir, *, allow_repair=True):
    return {
        "cadquery": _detect_cadquery(data_dir),
        "openscad": _detect_cli_engine("openscad", data_dir, allow_repair=allow_repair),
        "freecad": _detect_cli_engine("freecad", data_dir, allow_repair=allow_repair),
    }


def resolve_openscad_binary(data_dir):
    info = _detect_cli_engine("openscad", data_dir, allow_repair=True)
    if not info["ready"] or not info["path"]:
        meta = BACKEND_CATALOG["openscad"]
        raise CadError(
            503,
            "backend_unavailable",
            "OpenSCAD is not installed. Run backend_install with backend='openscad' and accept_license=True.",
            backend="openscad",
            repository=meta["repository"],
            repository_url=meta["repository_url"],
            license=meta["license"],
        )
    return info["path"]


def resolve_cadquery_python(data_dir):
    _, _, backend_dir = runtime_paths(data_dir, "cadquery")
    receipt, _ = _read_receipt(backend_dir)
    venv_dir = backend_dir / "venv"
    _assert_not_symlink(venv_dir, "cadquery venv")
    if _is_valid_receipt(receipt, "cadquery") and venv_dir.exists():
        for subdir_name in ("bin", "Scripts"):
            subdir = venv_dir / subdir_name
            if subdir.exists():
                _assert_not_symlink(subdir, f"cadquery venv {subdir_name}")
        venv_python = _find_venv_python(venv_dir)
        if venv_python.exists():
            resolved = venv_python.resolve()
            if _is_c_drive_path(resolved):
                raise CadError(403, "path_forbidden", "CadQuery interpreter cannot reside on C: drive.")
            return str(venv_python)
    meta = BACKEND_CATALOG["cadquery"]
    raise CadError(
        503,
        "backend_unavailable",
        "Isolated CadQuery runtime is not installed in data/runtime/cadquery/venv. "
        "Run backend_install with backend='cadquery' and accept_license=True.",
        backend="cadquery",
        repository=meta["repository"],
        repository_url=meta["repository_url"],
        license=meta["license"],
    )
