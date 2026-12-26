# Skill: co-drive Rocko CAD Studio

Use this guide when coordinating a person and agents through the Rocko CAD Studio tool interface. Treat the project as shared state: read before changing it, pass concurrency tokens back exactly, and summarize each completed operation.

## Safe operating sequence

1. Call `runtime_status` to confirm the app/database state and available optional backends. Do not assume optional packages exist.
2. Call `part_list`; choose a template from `enclosure`, `l_bracket`, `mounting_plate`, or `spacer_ring`, or select an existing part by `part_id`.
3. Create a part with `part_create` or inspect it with `part_get`. Keep the returned `part_id`, `revision`, and `script_sha256` with the task notes.
4. Before each parameter edit, read the current revision. Call `param_update` with `part_id`, numeric millimeter values, and `expected_revision`. A 409 means another collaborator changed the part: call `part_get`, reconcile the edit, then retry with the new revision.
5. Before saving script source, read the current script hash and revision. Use `script_save` with both `expected_sha256` and `expected_revision`. The script validator limits source to a modeling subset; source is stored and checked but not run by this app.
6. Evaluate the result with `mesh_evaluate`, then use `printability_check` for constraints. Treat estimates as guidance: thin walls, overhangs, and printer fit depend on orientation and fabrication settings.
7. Call `preflight` before delivery. Export with `export_mesh` to an allowed location. Preserve the returned format, part revision, output path, and SHA-256 receipt so the artifact can be checked.

## Tool access and read-only work

Read-only tools are `part_list`, `part_get`, `printability_check`, `preflight`, and `runtime_status`. Other tools change state or write an export. If the host marks the invocation context read-only, do not retry a rejected write through another tool. Report the refusal and provide the proposed changes for an authorized collaborator to apply.

Every call should pass only fields declared by that tool's schema. On failure, inspect `status` and `error`; do not assume a failed operation changed the project. For status 409, refresh state and resolve the conflict rather than replaying stale input.

## Collaboration notes

Assign one owner per part edit at a time. Agents can independently review dimensions, script safety, mesh summaries, and export receipts, but should not claim a write succeeded without its `ok: true` result. Record units as millimeters, avoid overwriting another collaborator's work, and hand off the exact part ID and current revision.

## OpenSCAD export

Call `openscad_plan` with a saved `part_id`, optional `expected_revision`, and `format` set to `stl` (default) or `3mf`. The tool writes a parameterized `.scad` file using the same output directory and filename rules as mesh export. The receipt identifies the source file. Review its contents and the returned `command` argument list before manually running it with a trusted local OpenSCAD installation. Planning works offline even when OpenSCAD is absent.

`runtime_status.backends.openscad` reports PATH detection. OpenSCAD (openscad/openscad) is GPL-2.0-or-later + CGAL — user-installed external CLI. CAD Studio bundles no GPL code and never installs or launches the binary.
