# Rocko CAD Studio

![Rocko CAD Studio Hero Banner](docs/assets/hero.png)

> [**App Wiki**](https://github.com/aivrar/rocko-cad-studio/wiki) · [**Releases (`v0.3.6`)**](https://github.com/aivrar/rocko-cad-studio/releases) · [**Agent Rocko Hub**](https://github.com/aivrar/AgentRocko) · [**All 22 Rocko Apps**](https://agentrocko.com/projects/#rocko-apps)

[![CI](https://github.com/aivrar/rocko-cad-studio/actions/workflows/ci.yml/badge.svg)](https://github.com/aivrar/rocko-cad-studio/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

**Rocko CAD Studio** is an official local-first MIT Tier 2 [Agent Rocko](https://github.com/aivrar/AgentRocko) app for code-first parametric mechanical CAD and 3D printing. Everything uses millimeters and runs on a deterministic pure-stdlib manifold geometry engine out of the box—part creation, interactive 3D Canvas preview, printability checks, CadQuery-style scripting, and binary STL/OBJ exports work with zero pip dependencies.

## Features

- **Pure-stdlib parametric CAD engine** (`planetary_flange`, `enclosure`, `l_bracket`, `mounting_plate`, `spacer_ring`) with exact millimeter dimensions, feature trees, and watertight tessellation.
- **Interactive Canvas 3D viewport** (`ui/viewport3d.js`, zero external URLs or CDN dependencies) with wireframe/solid inspection, parameter sliders, feature tree, and live revision locking.
- **3D printing preflight (`printability_check`) & BOM estimator (`bom_estimate`)** checking build-plate fit, wall thickness, watertightness, overhangs, bounding/solid volume (`cm³`), filament/resin mass & cost across 7 materials (`PLA`, `PETG`, `ABS`, `ASA`, `TPU`, `Resin_Standard`, `Resin_Tough`), layer-height print times (`0.12 / 0.16 / 0.20 / 0.28 mm`), and `M2`–`M8` metric fastener & press/slip/loose fit tolerances.
- **Safe CadQuery script editor (`script_save`) & live execution (`cadquery_execute`)** with AST validation, SHA-256 + revision concurrency locks, and isolated `data/runtime/cadquery/venv` execution exporting `.stl`, `.obj`, or `.step`.
- **1-click opt-in CAD engine installer (`backend_install`, `backend_remove`)** for **OpenSCAD** (`GPL-2.0-or-later`), **CadQuery** (`Apache-2.0`), and **FreeCAD** (`LGPL-2.1`) with explicit `accept_license=True` confirmation, WSL `--appimage-extract` support when FUSE is unavailable, atomic `install.json` receipts, and isolated `data/runtime/.tmp` caches (zero C: drive writes).
- **Live OpenSCAD rendering (`openscad_render`) & offline planning (`openscad_plan`)** executing `openscad -o <output> <input.scad>` for `.stl`, `.3mf`, and `.png` artifacts.
- **Mesh export with SHA-256 receipts (`export_mesh`)** for binary/ASCII `.stl`, `.obj`, and optional STEP handoff plans.
- **Isolated local SQLite state** (`cad_studio.sqlite3`) with automatic Agent Rocko host live-canvas revision syncing (`app.sqlite3` watermark) and strict path containment (rejects `C:`, `/mnt/c`, path traversal, symlinks, and protected directories).

## Install in Agent Rocko

Open **Apps → Discover → Search GitHub** in [Agent Rocko](https://github.com/aivrar/AgentRocko), search `rocko-cad-studio`, and click **Install**—or install directly from `https://github.com/aivrar/rocko-cad-studio`.

## Run Tests Locally

```sh
python -W error::ResourceWarning -m unittest discover -s tests -v
node --test tests/ui.test.mjs
```

See [`CHANGELOG.md`](CHANGELOG.md) for release notes.

## Tool Workflow (16 Tools)

All tools are exposed through `src/main.py` as `invoke(tool, arguments, context=None)`:

1. `part_list` — list saved parts and starter templates with cursor pagination.
2. `part_create` — create a parametric part (`planetary_flange`, `enclosure`, `l_bracket`, `mounting_plate`, `spacer_ring`).
3. `part_get` — load parameters, feature tree, script, mesh statistics, and revision.
4. `param_update` — update millimeter parameters with optimistic `expected_revision` checking (`409` on conflict).
5. `mesh_evaluate` — compute face/vertex counts, bounding box, volume (`cm³`), and bounded preview geometry.
6. `printability_check` — verify bed fit, wall thickness, watertightness, overhangs, and PLA mass estimate.
7. `bom_estimate` — estimate part or multi-part assembly bounding & solid volume (`cm³`), weight (g) and cost across 7 material presets (`PLA`, `PETG`, `ABS`, `ASA`, `TPU`, `Resin_Standard`, `Resin_Tough`), print times by layer height (`0.12 / 0.16 / 0.20 / 0.28 mm`) & infill %, and `M2`..`M8` metric fastener clearance & press/slip/loose fit tolerances.
8. `script_save` — AST-validate and save CadQuery-style parametric source with `expected_sha256` and `expected_revision`.
9. `export_mesh` — export `.stl` / `.obj` with SHA-256 receipts into an allowed output directory.
10. `preflight` — inspect readiness and optional local CAD backends/engines.
11. `runtime_status` — report version (`0.3.6`), isolated `cad_studio.sqlite3` path, units (`mm`), `backends` flags, and detailed `engines` detection (`data/runtime/<backend>` + `shutil.which`).
12. `openscad_plan` — write a parametric `.scad` source for a saved part and return an offline argument list for STL or 3MF export.
13. `openscad_render` — write the validated `.scad` script and run `openscad -o <output> <input.scad>` for real `.stl`, `.3mf`, or `.png` output.
14. `cadquery_execute` — run the part's AST-validated CadQuery script inside `data/runtime/cadquery/venv` to export real `.stl`, `.obj`, or `.step` files into `data/exports/<part_id>/`.
15. `backend_install` — opt-in 1-click installer for `cadquery` (`Apache-2.0`), `openscad` (`GPL-2.0-or-later`), and `freecad` (`LGPL-2.1`) into `data/runtime/<backend>` with mandatory `accept_license=True`, atomic `install.json` receipts, and version/import verification.
16. `backend_remove` — cleanly remove a managed engine installation from `data/runtime/<backend>`.

See [`docs/SKILL.md`](docs/SKILL.md) for full agent co-driving guidelines.

---

## Part of the Agent Rocko Ecosystem

This app is built for [**Agent Rocko**](https://github.com/aivrar/AgentRocko) — an open-source, MIT-licensed local-first multi-agent AI desktop workspace for Windows and Linux. Browse all 22 official apps in [**Rocko App Manager**](https://github.com/aivrar/rocko-app-manager) or install directly from **Apps → Discover** (`topic:agent-rocko-app`) and **Work → Role Packs** (`topic:agent-rocko-skill`).

> **Explore more:** [agentrocko.com](https://agentrocko.com/) · [User Manual](https://agentrocko.com/manual/) · [All Projects](https://agentrocko.com/projects/) · [Rocko Apps Guide](https://github.com/aivrar/AgentRocko/wiki/Rocko-Apps) · [Role & Skill Packs Guide](https://github.com/aivrar/AgentRocko/wiki/Role-and-Skill-Packs)

## License

MIT — see [LICENSE](LICENSE).
