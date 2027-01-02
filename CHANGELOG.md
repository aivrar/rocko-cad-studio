# Changelog

All notable changes to **Rocko CAD Studio** are documented in this file.

## [0.5.0] - 2027-01-02

### Added
- **2D Parametric Sketch & Constraint Solver (`src/sketch.py`, `src/constraints.py`, `sketch_manage`, `constraint_solve`)**: Pure-Python 2D sketch authoring (`point`, `line`, `rectangle`, `circle`, `arc`, `slot`, construction geometry) and Levenberg-Marquardt geometric/dimensional constraint solver supporting `fixed`, `horizontal`, `vertical`, `coincident`, `parallel`, `perpendicular`, `distance`, `radius`, `diameter`, `equal`, `concentric`, and `symmetric` constraints with explicit under-constrained, fully-constrained, redundant, and over-constrained conflict diagnostics.
- **Dependency-Aware Parametric Feature Tree (`src/features.py`, `feature_edit`)**: Supports `extrude`, `cut`, `revolve`, `fillet`, `chamfer`, `linear_pattern`, `circular_pattern`, and `shell` with DAG validation, dependency-cascading suppression, rollback/roll-forward regeneration, and automatic regeneration on `param_update`.
- **Multi-Part Assemblies (`src/assemblies.py`, `assembly_manage`)**: Rigid 3D transforms, assembly mates (`coincident`, `concentric`, `distance`, `offset`, `parallel`, `flush`), pairwise bounding-box interference/collision detection, and exploded view offsets.
- **2D Dimensioned Orthographic Drawings (`src/drawings.py`, `drawing_export`)**: Four-view Front/Top/Right/Isometric engineering sheets with millimeter dimensions, title block, tolerance block, and scale bar exported as offline **SVG** and valid **R12 ASCII DXF**.
- **Offline FDM Slicer & G-Code Inspector (`src/slicers.py`, `src/gcode.py`, `slice_execute`, `gcode_inspect`)**: Deterministic pure-Python multi-layer FDM slicer (perimeters, solid skins, clipped rectilinear infill, retractions) plus optional OrcaSlicer/PrusaSlicer CLI adapters (keeping machine control strictly outside the slicer workflow) and a real modal G-code parser verifying layers, X/Y/Z bounds, filament totals, print time, and per-layer toolpath previews.
- **3MF Export, BOM CSV & Artifact Exchange v1 (`src/rocko_core/`, `rocko-packs.json`)**: Added OPC/ZIP `.3mf` mesh export and BOM CSV export with verified Artifact Exchange v1 SHA-256 receipts for `rocko-3d-studio` and `rocko-data-studio`, plus `rocko-packs.json` cataloging `cadquery`, `openscad`, `freecad`, `ocp`, `ezdxf`, `orcaslicer`, and `prusaslicer` with explicit license badges.
- **Upgraded Pro Canvas Workbench (`ui/`)**: Added viewport Section-Plane clipper, 3D Caliper distance readout, Feature Rollback slider, Sketch & Constraint editor, Assembly & Interference panel, 2D Drawing preview, Layer-by-layer G-code toolpath slider, and Pack Readiness drawer under strict offline CSP (`connect-src 'none'`).

### Fixed
- **Manifest budget compaction (`rocko-app.json`)**: Compacted one-tool-per-line manifest with all 23 tools strictly under the 60,000-byte target (`<= 60 KB`) and validated against host contracts (`requirements: []`, `resources.gpu: false`).
- **Host DB journal-mode preservation (`src/storage.py`, `src/rocko_core/host_state.py`)**: Never executes `PRAGMA journal_mode=WAL` on existing host databases; preserves existing `DELETE` or `WAL` modes and all host/custom columns.
- **Focus-aware non-sticky live sync (`ui/app.js`)**: Added `document.hasFocus()` guard so unfocused editable controls never permanently block background live updates while unsaved foreground edits remain protected.
- **Dual ASCII+UTF-8 stdout budget, durable 4 MiB writes, reparse-point guards, and PID identity (`src/rocko_core/`)**: Enforced `<= 35,000 B` dual JSON serialization cap with ANSI/control stripping and NaN/Inf rejection, `fsync` + Linux `POSIX_FADV_DONTNEED` ordering for `>= 4 MiB` writes, `lstat`/reparse/off-`C:` path validation, and Windows creation-time PID liveness checks.

## [0.3.6] - 2027-01-02

### Fixed
- **Windows-safe process liveness check (`src/backends.py`)**: `_pid_alive()` now uses `ctypes.WinDLL("kernel32", use_last_error=True)` with `GetExitCodeProcess` (`STILL_ACTIVE == 259`) and `ERROR_ACCESS_DENIED` (`5`) handling, strictly restricting `os.kill(pid, 0)` to POSIX.
- **Host live-canvas auto-sync (`src/storage.py`, `src/main.py`)**: Every write/export/backend tool bumps `app_state.state_revision` and `updated_at_ns` in Agent Rocko's host-polled `data/app.sqlite3` without clobbering existing host columns.
- **Non-destructive live-sync in UI (`ui/app.js`)**: Deduplicates older revisions, debounces bursts, and preserves active edits and camera state.
- **Log hygiene & stdout safety (`src/backends.py`, `src/exports.py`)**: Strips ANSI escape sequences and unsafe control characters and enforces strict byte limits.

### Added
- **`POSIX_FADV_DONTNEED` on large exports (`src/exports.py`)**: Evicts Linux/WSL2 page cache after `fsync` on exported artifacts >= 4 MiB.
- **Stale runtime temp/lock pruning (`src/backends.py`)**: Removes stale (>24h) staging artifacts and dead-PID locks while skipping symlinks.
- **Node UI & contract test suite (`tests/ui.test.mjs`)**: Verifies manifest contract, strict CSP hygiene, JS syntax, and live-sync edge cases.

## [0.3.5] - 2026-12-20

### Fixed
- Hardened OpenSCAD extracted AppImage wrapper emission (`APPDIR` + `LD_LIBRARY_PATH`, LF endings) and auto-repair in writable `runtime_status` / `resolve_openscad_binary`.
- Enforced strict `Content-Security-Policy` meta tag in `ui/index.html` with zero inline scripts/styles/handlers.

## [0.3.4] - 2026-12-10

### Added
- Added pure-stdlib `bom_estimate` tool covering 7 material presets, 4 layer-height print-time tiers, and M2-M8 metric fastener/fit tolerances.
