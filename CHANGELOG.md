# Changelog

All notable changes to **Rocko CAD Studio** are documented in this file.

## [0.3.6] - 2027-01-02

### Fixed
- **Windows-safe process liveness check (`src/backends.py`)**: `_pid_alive()` now uses `ctypes.WinDLL("kernel32", use_last_error=True)` with `GetExitCodeProcess` (`STILL_ACTIVE == 259`) and `ERROR_ACCESS_DENIED` (`5`) handling, strictly restricting `os.kill(pid, 0)` to POSIX.
- **Host live-canvas auto-sync (`src/storage.py`, `src/main.py`)**: Every write/export/backend tool now bumps `app_state.state_revision` and `updated_at_ns` in Agent Rocko's host-polled `data/app.sqlite3` (`context["db_path"]`) without clobbering existing host columns (`state_json`, `last_actor_*`, `last_tool`), creating a host-compatible `app_state` table when absent. Read-only calls never create or modify either database.
- **Non-destructive live-sync in UI (`ui/app.js`)**: `host.state.changed` now deduplicates older/duplicate revisions, debounces bursts, preserves active script edits, parameter drags, and 3D camera orbit/pan/zoom (`autoFit: false` on same-part reloads), and defers refresh cleanly until active interaction ends.
- **Log hygiene & stdout safety (`src/backends.py`, `src/exports.py`)**: Log truncation now strips ANSI escape sequences and unsafe control characters and enforces strict UTF-8 byte limits alongside the 35.8 KiB tool response ceiling.

### Added
- **`POSIX_FADV_DONTNEED` on large exports (`src/exports.py`)**: Evicts Linux/WSL2 page cache after `fsync` on exported artifacts >= 4 MiB in addition to large downloads and SHA-256 hashes.
- **Stale runtime temp/lock pruning (`src/backends.py`)**: `prune_stale_runtime_temp()` removes stale (>24h) staging files/directories and dead-PID locks while skipping symlinks.
- **Node UI & contract test suite (`tests/ui.test.mjs`)**: Verifies manifest schema/size, `requirements: []`, strict CSP hygiene, JS syntax, and live-sync edge cases; wired into GitHub Actions CI.

## [0.3.5] - 2026-12-20

### Fixed
- Hardened OpenSCAD extracted AppImage wrapper emission (`APPDIR` + `LD_LIBRARY_PATH`, LF endings) and auto-repair in writable `runtime_status` / `resolve_openscad_binary`.
- Enforced strict `Content-Security-Policy` meta tag in `ui/index.html` with zero inline scripts/styles/handlers.

## [0.3.4] - 2026-12-10

### Added
- Added pure-stdlib `bom_estimate` tool covering 7 material presets, 4 layer-height print-time tiers, and M2-M8 metric fastener/fit tolerances.
