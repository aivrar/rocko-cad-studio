# Skill: co-drive Rocko CAD Studio (`v0.5.0`)

Use this guide when coordinating a person and agents through the Rocko CAD Studio (`v0.5.0`) tool interface. Treat the project as shared state: read before changing it, pass concurrency tokens back exactly, and summarize each completed operation.

## Complete Tool Side-Effect Matrix (23 Tools)

Every tool is exposed via `src/main.py:invoke(tool, arguments, context)`. Always respect `read_only: true` sessions — do not retry a rejected write through another tool.

| Tool | Permissions | Read-Only | Side Effects / Mutated State |
| --- | --- | --- | --- |
| `part_list` | `data.read` | Yes | Cursor-paginated list of parts and starter templates (never creates DB). |
| `part_create` | `data.read`, `data.write` | No | Inserts a new parametric part (`revision: 1`) into `cad_studio.sqlite3`. |
| `part_get` | `data.read` | Yes | Loads parameters, feature tree, script, SHA-256, mesh stats, and revision. |
| `param_update` | `data.read`, `data.write` | No | Updates mm parameters (`expected_revision`), regenerates custom feature tree if present. |
| `script_save` | `data.read`, `data.write` | No | AST-validates and persists CadQuery script (`expected_sha256` + `expected_revision`). |
| `mesh_evaluate` | `data.read` | Yes (`stdlib`) | Evaluates tessellation, surface area, manifold edges, and optional `section_z_mm` slice. |
| `printability_check` | `data.read` | Yes | DFM checks: bed fit, min wall, watertight/manifold, overhang angle, bed adhesion, PLA estimate. |
| `bom_estimate` | `data.read` | Yes (No on `export_csv`) | Multi-material mass/cost, layer times, M2-M8 tolerances, optional CSV + Artifact Exchange v1 export. |
| `export_mesh` | `data.read`, `data.write`, `workspace.write` | No | Atomically writes `.stl`, `.3mf`, `.obj`, `.step`, or `bom_csv` with Artifact Exchange v1 receipt. |
| `preflight` | `data.read` | Yes | Probes optional engines, `rocko-packs.json` pack readiness, and optional part validity. |
| `runtime_status` | `data.read` | Yes | Reports version `0.5.0`, units `mm`, SQLite health, engines, and pack catalog status. |
| `openscad_plan` | `data.read`, `data.write`, `workspace.write` | No | Writes parametric `.scad` source and returns offline `openscad -o` arguments. |
| `openscad_render` | `data.read`, `data.write`, `workspace.write` | No | Executes installed `openscad` CLI in isolated temp dir to publish `.stl`/`.3mf`/`.png`. |
| `cadquery_execute` | `data.read`, `data.write`, `workspace.write` | No | Executes AST-validated script in isolated `-I` CadQuery venv to publish `.stl`/`.obj`/`.step`. |
| `backend_install` | `data.read`, `data.write`, `network` | No | Installs opt-in `cadquery`, `openscad`, or `freecad` under off-`C:` `data/runtime/<backend>` with `accept_license=true`. |
| `backend_remove` | `data.read`, `data.write` | No | Removes managed `data/runtime/<backend>` under exclusive backend lock. |
| `sketch_manage` | `data.read`, `data.write` | No | Creates/updates/deletes 2D parametric sketches (`point`, `line`, `rectangle`, `circle`, `arc`, `slot`) and constraints. |
| `constraint_solve` | `data.read` | Yes | Pure-Python 2D geometric & dimensional constraint solver reporting DOF, status, conflicts, and residuals. |
| `feature_edit` | `data.read`, `data.write` | No | Dependency-aware parametric feature tree (`extrude`, `cut`, `revolve`, `fillet`, `chamfer`, patterns, `shell`, `suppress`, `rollback`, `regenerate`). |
| `assembly_manage` | `data.read`, `data.write` | No | Multi-part rigid transforms, mates, interference/collision detection, and exploded views. |
| `drawing_export` | `data.read`, `data.write`, `workspace.write` | No | Exports 2D dimensioned 4-view orthographic drawings (SVG and/or R12 ASCII DXF) with Artifact Exchange v1 receipts. |
| `slice_execute` | `data.read`, `data.write`, `workspace.write` | No | Offline FDM layer slicer (pure-Python stdlib or optional OrcaSlicer/PrusaSlicer CLI); never performs machine control. |
| `gcode_inspect` | `data.read`, `workspace.read` | Yes | Parses G-code to verify layer count, X/Y/Z bounds, filament totals, print time, retractions, and layer toolpath previews. |

## Safe Operating Sequence

1. Call `runtime_status` to confirm version `0.5.0`, SQLite health, optional engines, and `rocko-packs.json` pack readiness.
2. Author geometry via `part_create`/`param_update`, `sketch_manage` + `constraint_solve`, `feature_edit`, or `assembly_manage`.
3. Validate manufacturability with `mesh_evaluate`, `printability_check`, and `bom_estimate`.
4. Export downstream artifacts via `export_mesh` (STL/3MF/OBJ/STEP -> `rocko-3d-studio`, BOM CSV -> `rocko-data-studio`), `drawing_export` (SVG/R12 DXF), or `slice_execute` + `gcode_inspect` (offline FDM G-code).
