# Rocko CAD Studio

![Rocko CAD Studio Hero Banner](docs/assets/hero.png)

> [**App Wiki**](https://github.com/aivrar/rocko-cad-studio/wiki) · [**Releases (`v0.3.4`)**](https://github.com/aivrar/rocko-cad-studio/releases) · [**Agent Rocko Hub**](https://github.com/aivrar/AgentRocko) · [**All 12 Rocko Apps**](https://agentrocko.com/projects/#rocko-apps)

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
- **Isolated local SQLite state** (`cad_studio.sqlite3`) and strict path containment (rejects `C:`, `/mnt/c`, path traversal, symlinks, and protected directories).

## Install in Agent Rocko

Open **Apps → Discover → Search GitHub** in [Agent Rocko](https://github.com/aivrar/AgentRocko), search `rocko-cad-studio`, and click **Install**—or install directly from `https://github.com/aivrar/rocko-cad-studio`.

## Run Tests Locally

```sh
python -W error::ResourceWarning -m unittest discover -s tests -v
```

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
11. `runtime_status` — report version (`0.3.4`), isolated `cad_studio.sqlite3` path, units (`mm`), `backends` flags, and detailed `engines` detection (`data/runtime/<backend>` + `shutil.which`).
12. `openscad_plan` — write a parametric `.scad` source for a saved part and return an offline argument list for STL or 3MF export.
13. `openscad_render` — write the validated `.scad` script and run `openscad -o <output> <input.scad>` for real `.stl`, `.3mf`, or `.png` output.
14. `cadquery_execute` — run the part's AST-validated CadQuery script inside `data/runtime/cadquery/venv` to export real `.stl`, `.obj`, or `.step` files into `data/exports/<part_id>/`.
15. `backend_install` — opt-in 1-click installer for `cadquery` (`Apache-2.0`), `openscad` (`GPL-2.0-or-later`), and `freecad` (`LGPL-2.1`) into `data/runtime/<backend>` with mandatory `accept_license=True`, atomic `install.json` receipts, and version/import verification.
16. `backend_remove` — cleanly remove a managed engine installation from `data/runtime/<backend>`.

See [`docs/SKILL.md`](docs/SKILL.md) for full agent co-driving guidelines.

---

## Part of the Agent Rocko Ecosystem

This app is built for [**Agent Rocko**](https://github.com/aivrar/AgentRocko) — an open-source, MIT-licensed local-first multi-agent AI desktop workspace for Windows and Linux. Install any official app directly from **Apps → Discover** (`topic:agent-rocko-app`) or any official skill pack from **Work → Role Packs** (`topic:agent-rocko-skill`).

### Official MIT Rocko Apps (12 Apps)

| Project | Version | What It Does | Links |
| --- | --- | --- | --- |
| [**Agent Rocko**](https://github.com/aivrar/AgentRocko) | **Core Hub** | Local-first multi-agent AI desktop workspace (Windows & Linux), Canvas apps, Role/Skill Packs & GPU creative studios | [Website](https://agentrocko.com/) · [Wiki](https://github.com/aivrar/AgentRocko/wiki) · [Windows `.exe`](https://github.com/aivrar/AgentRocko/releases/latest) |
| [**Rocko App Manager**](https://github.com/aivrar/rocko-app-manager) | `v1.2.2` | Starter hub & visual App Builder — pin apps, wrap GitHub repos, design `rocko-app.json` blueprints | [Wiki](https://github.com/aivrar/rocko-app-manager/wiki) · [Releases](https://github.com/aivrar/rocko-app-manager/releases) |
| [**Rocko DAW**](https://github.com/aivrar/rocko-daw) | `v0.4.1` | AI-native multi-track DAW — tactile piano roll, live stereo oscilloscope & FFT, per-track FX rack, FluidSynth WAV synthesis, Overtone 48 kHz mastering & ACE-Step 1.5 | [Wiki](https://github.com/aivrar/rocko-daw/wiki) · [Releases](https://github.com/aivrar/rocko-daw/releases) |
| [**Rocko 3D Studio**](https://github.com/aivrar/rocko-3d-studio) | `v0.4.2` | 3D Asset Factory — WebGL2 Cook-Torrance PBR viewport, shared `ashen_core` rendering, opt-in installers (`TRELLIS.2`, `TripoSR`, `UniRig`, `Hunyuan3D-2`, `HY-Motion-1.0`, `nerfstudio`) & procedural meshes | [Wiki](https://github.com/aivrar/rocko-3d-studio/wiki) · [Releases](https://github.com/aivrar/rocko-3d-studio/releases) |
| [**Rocko Game Studio**](https://github.com/aivrar/rocko-game-studio) | `v0.3.3` | Co-driven 2D & 3D playable game workbench — JS engine packs (Three.js/PlayCanvas/Phaser/Rapier/Gelatin/Rigby2D), Godot 4, shared Raea MP4 render & portable HTML5 export | [Wiki](https://github.com/aivrar/rocko-game-studio/wiki) · [Releases](https://github.com/aivrar/rocko-game-studio/releases) |
| **Rocko CAD Studio** *(this app)* | `v0.3.4` | Code-first parametric mechanical CAD & 3D printing workbench in millimeters — CNC 3D viewport, printability & BOM estimator, CadQuery/OpenSCAD/FreeCAD installers & binary STL/OBJ export | [Wiki](https://github.com/aivrar/rocko-cad-studio/wiki) · [Releases](https://github.com/aivrar/rocko-cad-studio/releases) |
| [**Rocko Motion Studio**](https://github.com/aivrar/rocko-motion-studio) | `v0.3.3` | Code-first 60 FPS motion graphics, explainers & launch video workbench — shared `raea` & `ashen_core`, `openmontage`, `bloodshot`, beat-synced timeline, Brand Kits & VME handoff | [Wiki](https://github.com/aivrar/rocko-motion-studio/wiki) · [Releases](https://github.com/aivrar/rocko-motion-studio/releases) |
| [**Rocko Code IDE**](https://github.com/aivrar/rocko-code-ide) | `v0.1.2` | VS Code-inspired co-driven codebase workbench — live diffs, SHA-256 locking, local Git, diagnostics, bounded runner & Stage 2 OpenVSCode status | [Wiki](https://github.com/aivrar/rocko-code-ide/wiki) · [Releases](https://github.com/aivrar/rocko-code-ide/releases) |
| [**Rocko LoRA Studio**](https://github.com/aivrar/rocko-lora-studio) | `v0.2.1` | FLUX.2, Wan 2.2, Qwen-Image, LTX-Video, HunyuanVideo, Z-Image Turbo, Flux, Wan 2.1 & SDXL LoRA training studio wrapping `ostris/ai-toolkit` | [Wiki](https://github.com/aivrar/rocko-lora-studio/wiki) · [Releases](https://github.com/aivrar/rocko-lora-studio/releases) |
| [**Rocko Model Arena**](https://github.com/aivrar/rocko-model-arena) | `v0.1.0` | Zero-dependency blind side-by-side AI evaluation lab — shuffled cards, unique-word diff highlights, local Elo leaderboard (base 1500, K=32) & Markdown/JSON scorecards | [Wiki](https://github.com/aivrar/rocko-model-arena/wiki) · [Releases](https://github.com/aivrar/rocko-model-arena/releases) |
| [**Rocko Talking Studio**](https://github.com/aivrar/rocko-talking-studio) | `v0.3.1` | Audio-driven lip-sync & portrait expression studio — 1-click isolated `MuseTalk` & `LivePortrait` runtime installers, TTS integration & VME handoff | [Wiki](https://github.com/aivrar/rocko-talking-studio/wiki) · [Releases](https://github.com/aivrar/rocko-talking-studio/releases) |
| [**Rocko Torrent**](https://github.com/aivrar/rocko-torrent) | `v0.1.4` | BitTorrent & open-weight AI model downloader — PirateFace, NostrFace, AcademicTorrents, Internet Archive, Torznab, magnets, optional seeding & static GGUF safety scanning | [Wiki](https://github.com/aivrar/rocko-torrent/wiki) · [Releases](https://github.com/aivrar/rocko-torrent/releases) |
| [**Rocko Train Studio**](https://github.com/aivrar/rocko-train-studio) | `v0.2.3` | Full-spectrum local model & adapter trainer (LLM QLoRA, VLM, `FLUX.2`, `Wan 2.2`, `LTX-Video`, `Kokoro-82M`, `ACE-Step 1.5`, `Whisper`, embeddings & `AnyFlow`) + static GGUF safety checks | [Wiki](https://github.com/aivrar/rocko-train-studio/wiki) · [Releases](https://github.com/aivrar/rocko-train-studio/releases) |

### Official Curated MIT Skill Packs (6 Packs · `v2.0.0` · `74` Deep Skills, `140` Lessons · [`topic:agent-rocko-skill`](https://github.com/topics/agent-rocko-skill))

Install directly inside Agent Rocko via **Work → Role Packs → Discover & Import → Search GitHub (Skill Packs)**:

| Skill Pack | Version | Included Craft | Links |
| --- | --- | --- | --- |
| [**Rocko GameDev Skills**](https://github.com/aivrar/rocko-gamedev-skills) | `v2.0.0` | 24 deep skills, 40 lessons — photoreal Three.js/WebGPU, every visual style, GPU/CPU speed & compression, all engines, combat feel, procedural worlds, adaptive audio & rollback netcode | [Wiki](https://github.com/aivrar/rocko-gamedev-skills/wiki) · [Release](https://github.com/aivrar/rocko-gamedev-skills/releases/latest) |
| [**Rocko 3D Blender Skills**](https://github.com/aivrar/rocko-3d-blender-skills) | `v2.0.0` | 12 deep skills, 24 lessons — metric GLB, UV/PBR cage baking, rigging/blendshapes, watertight LODs, bpy automation, Geometry Nodes, CAD decimation & Blender MCP/Ashen handoff | [Wiki](https://github.com/aivrar/rocko-3d-blender-skills/wiki) · [Release](https://github.com/aivrar/rocko-3d-blender-skills/releases/latest) |
| [**Rocko Motion Video Skills**](https://github.com/aivrar/rocko-motion-video-skills) | `v2.0.0` | 10 deep skills, 20 lessons — damped beat-reactor envelopes, spring/easing choreography, 3D/Ashen shots, VME/FFmpeg bt709 rendering, -14 LUFS audio ducking & shortform cuts | [Wiki](https://github.com/aivrar/rocko-motion-video-skills/wiki) · [Release](https://github.com/aivrar/rocko-motion-video-skills/releases/latest) |
| [**Rocko UI Craft Skills**](https://github.com/aivrar/rocko-ui-craft-skills) | `v2.0.0` | 10 deep skills, 20 lessons — OKLCH/WCAG/APCA color systems, fluid typography, concentric surfaces/shadows/icons, purposeful motion, UX copy/tokens & zero-jank Canvas UI | [Wiki](https://github.com/aivrar/rocko-ui-craft-skills/wiki) · [Release](https://github.com/aivrar/rocko-ui-craft-skills/releases/latest) |
| [**Rocko Gemini Dev Skills**](https://github.com/aivrar/rocko-gemini-dev-skills) | `v2.0.0` | 10 deep skills, 20 lessons — context caching, multimodal verification, structured tool loops, thinking budgets, streaming retries, eval harnesses & Search/Code grounding | [Wiki](https://github.com/aivrar/rocko-gemini-dev-skills/wiki) · [Release](https://github.com/aivrar/rocko-gemini-dev-skills/releases/latest) |
| [**Rocko Game Modding Skills**](https://github.com/aivrar/rocko-game-modding-skills) | `v2.0.0` | 8 deep skills, 16 lessons — sandbox isolation, Unreal/Unity/Godot/Bethesda loaders, DDS/BC7 normals, skeleton retargeting, audio banks, digest rollback & VME showcases | [Wiki](https://github.com/aivrar/rocko-game-modding-skills/wiki) · [Release](https://github.com/aivrar/rocko-game-modding-skills/releases/latest) |

> **Explore more:** [agentrocko.com](https://agentrocko.com/) · [User Manual](https://agentrocko.com/manual/) · [All Projects](https://agentrocko.com/projects/) · [Rocko Apps Guide](https://github.com/aivrar/AgentRocko/wiki/Rocko-Apps) · [Role & Skill Packs Guide](https://github.com/aivrar/AgentRocko/wiki/Role-and-Skill-Packs)

## License

MIT — see [LICENSE](LICENSE).
