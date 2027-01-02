# Rocko CAD Studio

![Rocko CAD Studio Hero Banner](docs/assets/hero.png)

> [**App Wiki**](https://github.com/aivrar/rocko-cad-studio/wiki) · [**Releases (`v0.5.0`)**](https://github.com/aivrar/rocko-cad-studio/releases) · [**Agent Rocko Hub**](https://github.com/aivrar/AgentRocko) · [**All 22 Rocko Apps**](https://agentrocko.com/projects/#rocko-apps)

[![CI](https://github.com/aivrar/rocko-cad-studio/actions/workflows/ci.yml/badge.svg)](https://github.com/aivrar/rocko-cad-studio/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

**Rocko CAD Studio** is an official local-first MIT Tier 2 [Agent Rocko](https://github.com/aivrar/AgentRocko) workbench for parametric mechanical CAD, 2D constraint solving, dependency-aware feature trees, multi-part assemblies, dimensioned orthographic engineering drawings, and offline FDM slicing. Everything uses millimeters and runs on a deterministic pure-stdlib geometry engine with zero mandatory pip dependencies.

## Features

- **2D Parametric Sketches & Real Constraint Solver (`sketch_manage`, `constraint_solve`)**: Author points, lines, rectangles, circles, arcs, slots, and construction geometry, and solve `fixed`, `horizontal`, `vertical`, `coincident`, `parallel`, `perpendicular`, `distance`, `radius`, `diameter`, `equal`, `concentric`, and `symmetric` constraints with Levenberg-Marquardt least-squares and explicit detection of **under-constrained**, **fully-constrained**, **redundant**, and **over-constrained / conflicting** constraints.
- **Dependency-Aware Parametric Feature Tree (`feature_edit`)**: Author `extrude`, `cut`, `revolve`, `fillet`, `chamfer`, `linear_pattern`, `circular_pattern`, and `shell` operations with topological DAG validation, dependency-cascading suppress/unsuppress, rollback slider, and automatic regeneration on `param_update`.
- **Multi-Part Assemblies (`assembly_manage`)**: Compose rigid 3D transforms, mates (`coincident`, `concentric`, `distance`, `offset`, `parallel`, `flush`), bounding-box interference / collision checks, and non-destructive exploded view offsets.
- **2D Dimensioned Orthographic Engineering Drawings (`drawing_export`)**: Export Front, Top, Right, and Isometric views with title block, tolerance annotations, and scale bar as crisp offline **SVG** and valid **R12 ASCII DXF**.
- **Offline FDM Layer Slicer & G-Code Inspector (`slice_execute`, `gcode_inspect`)**: Pure-Python deterministic multi-layer FDM slicer generating real perimeters, top/bottom skins, clipped rectilinear infill, and retractions (plus optional `orcaslicer` / `prusaslicer` CLI adapters), paired with a real modal G-code parser reporting layer count, per-layer Z/moves, X/Y/Z print bounds, filament length/mass/cost, print time, and overhang/retraction checks. Direct printer/machine control is kept strictly outside the slicer workflow.
- **3D Printability DFM, BOM & Cross-App Artifact Exchange v1 (`printability_check`, `bom_estimate`, `export_mesh`)**: Checks overhang angle, thin walls, bed adhesion, and non-manifold/open edges; exports verified **STL**, **3MF**, **OBJ**, **STEP**, and **BOM CSV** with Artifact Exchange v1 SHA-256 receipts ready for `rocko-3d-studio` and `rocko-data-studio`.
- **Interactive Canvas Workbench (`ui/`)**: Offline 3D viewport with Section-Plane clipper, 3D Caliper distance readout, Feature Rollback slider, Sketch & Constraint editor, Assembly tree with interference badge, 2D Drawing preview, Layer-by-layer G-code toolpath slider, Pack Readiness drawer (`rocko-packs.json`), strict offline CSP (`connect-src 'none'`), and focus-aware non-sticky coalesced live sync.
- **Opt-In Local CAD Engines & Pack Catalog (`backend_install`, `backend_remove`, `rocko-packs.json`)**: Isolated off-`C:` runtimes for `cadquery`, `openscad`, `freecad`, plus pack catalog entries for `ocp`, `ezdxf`, `orcaslicer`, and `prusaslicer` with explicit license badges.

## Install in Agent Rocko

Open **Apps → Discover → Search GitHub** in [Agent Rocko](https://github.com/aivrar/AgentRocko), search `rocko-cad-studio`, and click **Install**—or install directly from `https://github.com/aivrar/rocko-cad-studio`.

## Run Tests Locally

```sh
ruff check --select E4,E7,E9,F src tests
python -W error::ResourceWarning -m unittest discover -s tests -v
node --test tests/ui.test.mjs
```

See [`CHANGELOG.md`](CHANGELOG.md) for release notes.

## Tool Workflow (23 Tools)

All tools are exposed through `src/main.py` as `invoke(tool, arguments, context=None)`:

1. `part_list` — list saved parts and starter templates with dual-encoding byte-budgeted cursor pagination.
2. `part_create` — create a parametric part (`planetary_flange`, `enclosure`, `l_bracket`, `mounting_plate`, `spacer_ring`).
3. `part_get` — load parameters, feature tree, script, mesh statistics, and revision.
4. `param_update` — update millimeter parameters with optimistic `expected_revision` checking and automatic feature tree regeneration.
5. `mesh_evaluate` — compute face/vertex counts, surface area, bounding box, volume (`cm³`), manifold edges, optional Z section slice, and bounded preview geometry.
6. `printability_check` — DFM checks for watertightness, non-manifold edges, bed fit, bed adhesion, overhang angle, thin walls, and PLA mass estimate.
7. `bom_estimate` — estimate part, `assembly_id`, `assembly_part_ids`, template, or custom volume/weight/cost across 7 material presets, 4 layer-height tiers, `M2`..`M8` metric tolerances, and optional BOM CSV Artifact Exchange v1 export for `rocko-data-studio`.
8. `script_save` — AST-validate and save CadQuery-style parametric source with `expected_sha256` and `expected_revision`.
9. `export_mesh` — export `.stl`, `.3mf`, `.obj`, `.step`, or `bom_csv` with SHA-256 and Artifact Exchange v1 receipts.
10. `preflight` — inspect readiness, optional CAD engines, and `rocko-packs.json` pack availability.
11. `runtime_status` — report version (`0.5.0`), isolated `cad_studio.sqlite3` health, units (`mm`), engines, and pack catalog status.
12. `openscad_plan` — write a parametric `.scad` source and return offline export arguments.
13. `openscad_render` — execute installed `openscad` CLI for `.stl`, `.3mf`, or `.png` output.
14. `cadquery_execute` — execute AST-validated CadQuery scripts in isolated `data/runtime/cadquery/venv` for `.stl`, `.obj`, or `.step`.
15. `backend_install` — opt-in installer for `cadquery` (`Apache-2.0`), `openscad` (`GPL-2.0-or-later`), and `freecad` (`LGPL-2.1`) with explicit `accept_license=True`.
16. `backend_remove` — remove a managed engine installation from `data/runtime/<backend>`.
17. `sketch_manage` — create, edit, list, solve, and persist 2D parametric sketches (`point`, `line`, `rectangle`, `circle`, `arc`, `slot`, construction geometry).
18. `constraint_solve` — solve 2D geometric & dimensional constraints and classify under-constrained, fully-constrained, redundant, or over-constrained conflicting sketches with per-constraint residuals.
19. `feature_edit` — edit dependency-aware parametric feature trees (`extrude`, `cut`, `revolve`, `fillet`, `chamfer`, `linear_pattern`, `circular_pattern`, `shell`, `suppress`, `reorder`, `rollback`, `regenerate`).
20. `assembly_manage` — create and inspect multi-part assemblies with rigid 3D transforms, mates, interference/collision checks, and exploded views.
21. `drawing_export` — export 2D dimensioned orthographic drawings (Front, Top, Right, Isometric + title block & scale bar) as SVG and/or R12 ASCII DXF.
22. `slice_execute` — slice parts, assemblies, STL files, or reference boxes into offline multi-layer FDM G-code via pure-Python stdlib slicing or optional OrcaSlicer/PrusaSlicer CLI.
23. `gcode_inspect` — parse G-code files or text to verify layer count, per-layer Z/moves/toolpath previews, X/Y/Z bounds, filament totals, print time, and overhang/retraction checks.

See [`docs/SKILL.md`](docs/SKILL.md) for full agent co-driving guidelines.

---

## Part of the Agent Rocko Ecosystem

This app is built for [**Agent Rocko**](https://github.com/aivrar/AgentRocko) — an open-source, MIT-licensed local-first multi-agent AI desktop workspace for Windows and Linux. Browse all 22 official apps in [**Rocko App Manager**](https://github.com/aivrar/rocko-app-manager) or install directly from **Apps → Discover** (`topic:agent-rocko-app`) and **Work → Role Packs** (`topic:agent-rocko-skill`).

> **Explore more:** [agentrocko.com](https://agentrocko.com/) · [User Manual](https://agentrocko.com/manual/) · [All Projects](https://agentrocko.com/projects/) · [Rocko Apps Guide](https://github.com/aivrar/AgentRocko/wiki/Rocko-Apps) · [Role & Skill Packs Guide](https://github.com/aivrar/AgentRocko/wiki/Role-and-Skill-Packs)

## License

MIT — see [LICENSE](LICENSE).
