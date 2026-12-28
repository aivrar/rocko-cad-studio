# Skill: co-drive Rocko CAD Studio

Use this guide when coordinating a person and agents through the Rocko CAD Studio (`v0.3.0`) tool interface. Treat the project as shared state: read before changing it, pass concurrency tokens back exactly, and summarize each completed operation.

## Safe operating sequence

1. Call `runtime_status` to confirm the app/database state, isolated `data/runtime` path, and available CAD engines (`engines.cadquery`, `engines.openscad`, `engines.freecad`, plus `backends`). Do not assume optional engines exist until probed.
2. Call `part_list`; choose a template from `planetary_flange`, `enclosure`, `l_bracket`, `mounting_plate`, or `spacer_ring`, or select an existing part by `part_id`.
3. Create a part with `part_create` or inspect it with `part_get`. Keep the returned `part_id`, `revision`, and `script_sha256` with the task notes.
4. Before each parameter edit, read the current revision. Call `param_update` with `part_id`, numeric millimeter values, and `expected_revision`. A 409 means another collaborator changed the part: call `part_get`, reconcile the edit, then retry with the new revision.
5. Before saving script source, read the current script hash and revision. Use `script_save` with both `expected_sha256` and `expected_revision`. The AST validator limits source to the CadQuery/math modeling subset before storage or live execution.
6. Evaluate the result with `mesh_evaluate`, then use `printability_check` for constraints. Treat estimates as guidance: thin walls, overhangs, and printer fit depend on orientation and fabrication settings.
7. Call `preflight` before delivery. Export with `export_mesh` to an allowed location, or execute live exports with `openscad_render` / `cadquery_execute`. Preserve the returned format, part revision, output path, and SHA-256 receipt so the artifact can be checked.

## Tool access and read-only work

Read-only tools are `part_list`, `part_get`, `printability_check`, `preflight`, and `runtime_status`. All other tools (`part_create`, `param_update`, `script_save`, `export_mesh`, `openscad_plan`, `openscad_render`, `cadquery_execute`, `backend_install`, `backend_remove`) mutate state, install local runtimes, or write exports. If the host marks the invocation context read-only, do not retry a rejected write through another tool. Report the refusal and provide the proposed changes for an authorized collaborator to apply.

Every call should pass only fields declared by that tool's schema. On failure, inspect `status` and `error`; do not assume a failed operation changed the project. For status 409, refresh state and resolve the conflict rather than replaying stale input.

## Opt-in CAD engines (`backend_install`, `backend_remove`)

All three external engines are strictly opt-in, installed locally under `data/runtime/<backend>` with temporary files and pip caches confined to `data/runtime/.tmp` (C: drive paths, symlinks, and `..` traversal are rejected):

- **`cadquery`** (`CadQuery/cadquery`, `Apache-2.0`): creates an isolated Python venv in `data/runtime/cadquery/venv`, installs `cadquery` (or cleanly falls back to `trimesh` + `manifold3d` when `allow_fallback: true`), verifies imports, and writes an atomic `install.json` receipt.
- **`openscad`** (`openscad/openscad`, `GPL-2.0-or-later`): checks `shutil.which("openscad")`, otherwise downloads the official Linux x86_64 AppImage / portable archive into `data/runtime/openscad/`, extracts with `--appimage-extract` when FUSE is unavailable (e.g. WSL), links `bin/openscad` (`0o755`), verifies `--version`, and writes `install.json`.
- **`freecad`** (`FreeCAD/FreeCAD`, `LGPL-2.1`): fetches the latest Linux x86_64 AppImage from GitHub releases into `data/runtime/freecad/`, extracts with `--appimage-extract` when FUSE is unavailable, locates `freecadcmd`, verifies `--version`, and writes `install.json`.

Calling `backend_install` without `accept_license: true` returns a structured `license_required` error containing the exact upstream repository URL and license. Never set `accept_license: true` without user approval. Use `backend_remove` to delete a managed runtime directory cleanly.

## Live OpenSCAD & CadQuery execution

- **`openscad_plan`**: offline `.scad` script writer + command argument list (`stl` or `3mf`) without launching OpenSCAD.
- **`openscad_render`**: writes the validated `.scad` script and executes `openscad -o <output> <input.scad>` for `stl`, `3mf`, or `png`, returning the real output file path, byte size, SHA-256, returncode, stdout, and stderr.
- **`cadquery_execute`**: re-validates the part's saved CadQuery script against the AST sandbox and executes it inside `data/runtime/cadquery/venv` with path containment and timeout, saving the exported `stl`, `obj`, or `step` file into `data/exports/<part_id>/` and returning path, size, SHA-256, returncode, stdout, and stderr.

## Collaboration notes

Assign one owner per part edit at a time. Agents can independently review dimensions, script safety, mesh summaries, and export receipts, but should not claim a write succeeded without its `ok: true` result. Record units as millimeters, avoid overwriting another collaborator's work, and hand off the exact part ID and current revision.
