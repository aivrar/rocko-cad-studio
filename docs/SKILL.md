# Skill: co-drive Rocko CAD Studio (`v0.3.6`)

Use this guide when coordinating a person and agents through the Rocko CAD Studio (`v0.3.6`) tool interface. Treat the project as shared state: read before changing it, pass concurrency tokens back exactly, and summarize each completed operation.

## Complete Tool Side-Effect Matrix (16 Tools)

Every tool is exposed via `src/main.py:invoke(tool, arguments, context)`. Always respect `read_only: true` sessions — do not retry a rejected write through another tool.

| Tool | Permissions | Read-Only | Side Effects / Mutated State | Preconditions & Concurrency |
| --- | --- | --- | --- | --- |
| `part_list` | `data.read` | Yes | None (SQLite RO cursor query; does not create DB if absent). | Pass `after` cursor to page. |
| `part_create` | `data.read`, `data.write` | No | Inserts a new parametric part (`revision: 1`) into `cad_studio.sqlite3`. | Valid `template` + millimeter `params` (within geometric bounds). |
| `part_get` | `data.read` | Yes | None (loads parameters, feature tree, script, SHA-256, mesh stats, revision). | Requires existing `part_id`. |
| `param_update` | `data.read`, `data.write` | No | Updates millimeter parameters, refreshes starter script if unmodified, bumps `revision` in SQLite. | Pass `expected_revision`; `409` on conflict. |
| `script_save` | `data.read`, `data.write` | No | AST-validates and persists CadQuery script, updates `script_sha256` and bumps `revision`. | Pass both `expected_sha256` and `expected_revision`; `409` on conflict. |
| `mesh_evaluate` | `data.read` | Yes (`stdlib`) / Local Venv (`cadquery`, `manifold3d`) | None for `stdlib`. Optional non-stdlib backends execute read-only tessellation inside isolated `data/runtime/cadquery/venv` under busy lock (`403` when `read_only: true`). | Requires existing `part_id`. |
| `printability_check` | `data.read` | Yes | None (verifies watertightness, bed fit, min wall thickness, overhangs, PLA estimate). | Requires existing `part_id`. |
| `bom_estimate` | `data.read` | Yes | None (pure-Python stdlib BOM estimator: bounding/solid volume in cm³, weight & cost across 7 material presets, print times across 4 layer heights, and `M2`..`M8` metric fastener & press/slip/loose tolerance table). | Accepts `part_id`, `assembly_part_ids`, `template`, custom `bounding_box_mm`/`solid_volume_cm3`, or `{}` reference defaults. |
| `export_mesh` | `data.read`, `data.write`, `workspace.write` | No | Atomically writes binary/ASCII `.stl`, `.obj`, or CadQuery `.step` file under allowed export root and returns SHA-256 receipt. | Optional `expected_revision` check (`409` on conflict); STEP requires CadQuery. |
| `preflight` | `data.read` | Yes | None (probes optional local engines and optionally validates a saved part's watertight mesh). | Safe at any time. |
| `runtime_status` | `data.read` | Yes | None (reports version `0.3.6`, units `mm`, SQLite `quick_check`, and detected CAD engines; never creates DB). | Safe at any time. |
| `openscad_plan` | `data.read`, `data.write`, `workspace.write` | No | Writes parametric `.scad` script and returns offline `openscad -o ...` argument list without launching OpenSCAD. | Optional `expected_revision` check; rejects symlinks and off-root targets. |
| `openscad_render` | `data.read`, `data.write`, `workspace.write` | No | Writes `.scad` script, executes installed `openscad` CLI in isolated temp dir, atomically publishes `.stl`/`.3mf`/`.png` export. | Requires installed `openscad` engine (`503` if absent) and acquires per-backend busy lock. |
| `cadquery_execute` | `data.read`, `data.write`, `workspace.write` | No | Re-validates script AST, executes in isolated `-I` CadQuery venv with temp cwd, atomically publishes `.stl`/`.obj`/`.step` export. | Requires installed `cadquery` engine (`503` if absent) and acquires per-backend busy lock. |
| `backend_install` | `data.read`, `data.write`, `network` | No | Downloads/creates isolated engine runtime (`cadquery`, `openscad`, `freecad`) under `data/runtime/<backend>`, verifies checksum/version, writes atomic `install.json`. | Requires explicit `accept_license: true` (`license_required` otherwise); never write to `C:` or `/mnt/c`. |
| `backend_remove` | `data.read`, `data.write` | No | Deletes managed `data/runtime/<backend>` directory under exclusive backend lock. | Returns `409 backend_busy` if an install/render/execute job is active. |

## Safe operating sequence

1. Call `runtime_status` to confirm the app/database state, isolated `data/runtime` path, and available CAD engines (`engines.cadquery`, `engines.openscad`, `engines.freecad`, plus `backends`). Do not assume optional engines exist until probed.
2. Call `part_list`; choose a template from `planetary_flange`, `enclosure`, `l_bracket`, `mounting_plate`, or `spacer_ring`, or select an existing part by `part_id`.
3. Create a part with `part_create` or inspect it with `part_get`. Keep the returned `part_id`, `revision`, and `script_sha256` with the task notes.
4. Before each parameter edit, read the current revision. Call `param_update` with `part_id`, numeric millimeter values, and `expected_revision`. A 409 means another collaborator changed the part: call `part_get`, reconcile the edit, then retry with the new revision.
5. Before saving script source, read the current script hash and revision. Use `script_save` with both `expected_sha256` and `expected_revision`. The AST validator limits source to the CadQuery/math modeling subset before storage or live execution.
6. Evaluate geometry with `mesh_evaluate`, check constraints with `printability_check`, and run `bom_estimate` for multi-material mass/cost, layer-height print-time trade-offs, and `M2`..`M8` fastener clearance & press/slip/loose fit holes.
7. Call `preflight` before delivery. Export with `export_mesh` to an allowed location, or execute live exports with `openscad_render` / `cadquery_execute`. Preserve the returned format, part revision, output path, and SHA-256 receipt so the artifact can be checked.

## BOM, Material Cost & Metric Tolerance Estimator (`bom_estimate`)

`bom_estimate` is a pure-stdlib read-only engineering estimator supporting single parts (`part_id`), multi-part assemblies (`assembly_part_ids`), starter templates (`template`), or custom millimeter envelopes (`bounding_box_mm` / `solid_volume_cm3`):

```json
{
  "part_id": "<saved_part_id>",
  "material": "PETG",
  "layer_height_mm": 0.16,
  "infill_percent": 25,
  "quantity": 4
}
```

- **Volume Breakdown:** Returns exact `bounding_box_mm`, `bounding_volume_cm3`, `solid_volume_cm3`, `surface_area_cm2`, `bounding_fill_ratio_pct`, and shell/infill `effective_volume_cm3`.
- **7 Material Presets (`material_comparison`):** `PLA`, `PETG`, `ABS`, `ASA`, `TPU`, `Resin_Standard`, and `Resin_Tough` with densities, nozzle/bed temperatures, shrinkage %, unit & total weight (g), and cost (USD).
- **Layer-Height Print Time Matrix (`print_time_by_layer_height`):** Compares `0.12`, `0.16`, `0.20`, and `0.28` mm layer heights with layer counts and formatted durations.
- **Metric Fastener & Fit Tolerance Table (`fastener_tolerances` & `fit_tolerances_mm`):** Covers `M2`, `M2.5`, `M3`, `M4`, `M5`, `M6`, and `M8` with pitch, tap drill, heat-set insert bore, ISO 273 close/normal/loose clearance holes, DIN 912 socket-head & counterbore diameters, and FDM/SLA press/slip/loose fit hole dimensions.

## Opt-in CAD engines (`backend_install`, `backend_remove`)

All three external engines are strictly opt-in, installed locally under `data/runtime/<backend>` with temporary files and pip caches confined to `data/runtime/.tmp` (C: drive paths, symlinks, and `..` traversal are rejected):

- **`cadquery`** (`CadQuery/cadquery`, `Apache-2.0`): creates an isolated Python venv in `data/runtime/cadquery/venv`, installs `cadquery` (or cleanly falls back to `trimesh` + `manifold3d` when `allow_fallback: true`), verifies imports, and writes an atomic `install.json` receipt.
- **`openscad`** (`openscad/openscad`, `GPL-2.0-or-later`): checks `shutil.which("openscad")`, otherwise downloads the official Linux x86_64 AppImage / portable archive into `data/runtime/openscad/`, extracts with `--appimage-extract` when FUSE is unavailable (e.g. WSL), links `bin/openscad` (`0o755`), verifies `--version`, and writes `install.json`.
- **`freecad`** (`FreeCAD/FreeCAD`, `LGPL-2.1`): fetches the latest Linux x86_64 AppImage from GitHub releases into `data/runtime/freecad/`, extracts with `--appimage-extract` when FUSE is unavailable, locates `freecadcmd`, verifies `--version`, and writes `install.json`.

Calling `backend_install` without `accept_license: true` returns a structured `license_required` error containing the exact upstream repository URL and license. Never set `accept_license: true` without user approval. Use `backend_remove` to delete a managed runtime directory cleanly.

## Collaboration notes

Every write/export/backend tool also bumps `app_state.state_revision` in the host-polled `data/app.sqlite3` database so connected Canvas views refresh automatically without manual reload. Assign one owner per part edit at a time. Agents can independently review dimensions, script safety, mesh summaries, BOM estimates, and export receipts, but should not claim a write succeeded without its `ok: true` result. Record units as millimeters, avoid overwriting another collaborator's work, and hand off the exact part ID and current revision.
