# Rocko CAD Studio

![Rocko CAD Studio Hero Banner](docs/assets/hero.png)

[![CI](https://github.com/aivrar/rocko-cad-studio/actions/workflows/ci.yml/badge.svg)](https://github.com/aivrar/rocko-cad-studio/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

**Rocko CAD Studio** is an official local-first MIT Tier 2 [Agent Rocko](https://github.com/aivrar/AgentRocko) app for code-first parametric mechanical CAD and 3D printing. Everything uses millimeters and runs on a deterministic pure-stdlib manifold geometry engine out of the box—part creation, interactive 3D Canvas preview, printability checks, CadQuery-style scripting, and binary STL/OBJ exports work with zero pip dependencies.

## Features

- **Pure-stdlib parametric CAD engine** (`enclosure`, `l_bracket`, `mounting_plate`, `spacer_ring`) with exact millimeter dimensions, feature trees, and watertight tessellation.
- **Interactive Canvas 3D viewport** (`ui/viewport3d.js`, zero external URLs or CDN dependencies) with wireframe/solid inspection, parameter sliders, feature tree, and live revision locking.
- **3D printing preflight (`printability_check`)** checking build-plate fit, wall thickness, watertightness, overhangs, and estimated PLA filament weight.
- **Safe CadQuery script editor (`script_save`)** with AST validation and SHA-256 + revision optimistic concurrency locks.
- **Mesh export with SHA-256 receipts (`export_mesh`)** for binary `.stl`, `.obj`, and optional STEP handoff plans.
- **Opt-in local backend detection** for `cadquery`, `manifold3d`, `trimesh`, and `freecadcmd`—never downloaded automatically.
- **Isolated local SQLite state** (`cad_studio.sqlite3`) and strict path containment (rejects `C:`, path traversal, symlinks, and protected directories).

## Install in Agent Rocko

Open **Apps → Discover → Search GitHub** in [Agent Rocko](https://github.com/aivrar/AgentRocko), search `rocko-cad-studio`, and click **Install**—or install directly from `https://github.com/aivrar/rocko-cad-studio`.

## Run Tests Locally

```sh
python -W error::ResourceWarning -m unittest discover -s tests -v
```

## Tool Workflow (10 Tools)

All tools are exposed through `src/main.py` as `invoke(tool, arguments, context=None)`:

1. `part_list` — list saved parts and starter templates with cursor pagination.
2. `part_create` — create a parametric part (`enclosure`, `l_bracket`, `mounting_plate`, `spacer_ring`).
3. `part_get` — load parameters, feature tree, script, mesh statistics, and revision.
4. `param_update` — update millimeter parameters with optimistic `expected_revision` checking (`409` on conflict).
5. `mesh_evaluate` — compute face/vertex counts, bounding box, volume (`cm³`), and bounded preview geometry.
6. `printability_check` — verify bed fit, wall thickness, watertightness, overhangs, and PLA mass estimate.
7. `script_save` — AST-validate and save CadQuery-style parametric source with `expected_sha256` and `expected_revision`.
8. `export_mesh` — export `.stl` / `.obj` with SHA-256 receipts into an allowed output directory.
9. `preflight` — inspect readiness and optional local CAD backends.
10. `runtime_status` — report version, isolated `cad_studio.sqlite3` path, units (`mm`), and optional engines.

See [`docs/SKILL.md`](docs/SKILL.md) for full agent co-driving guidelines.

## Agent Rocko Ecosystem

- **[Agent Rocko](https://github.com/aivrar/AgentRocko)** — Local-first Windows + WSL AI agent orchestrator ([agentrocko.com](https://agentrocko.com))
- **[Rocko Game Studio](https://github.com/aivrar/rocko-game-studio)** — Co-driven 2D/3D game workbench & HTML5 exporter
- **[Rocko 3D Studio](https://github.com/aivrar/rocko-3d-studio)** — Procedural & AI 3D asset factory
- **[Rocko Code IDE](https://github.com/aivrar/rocko-code-ide)** — Co-driven code editor, terminal & Git workbench
- **[Rocko DAW](https://github.com/aivrar/rocko-daw)** — Local music, stems & SFX workstation
- **[Rocko Train Studio](https://github.com/aivrar/rocko-train-studio)** — Full-spectrum local model training & LoRA/GGUF fine-tuning

## License

MIT License — see [LICENSE](LICENSE). Optional external engines retain their own upstream licenses and are not bundled.
