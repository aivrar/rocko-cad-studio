"""Pro v0.5.0 feature acceptance tests and fleet-wide P0 release gates for Rocko CAD Studio."""

import json
import math
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from test_rocko_cad_studio import APP, cad

from rocko_core import artifacts, budget, durable_io, processes, safe_fs  # noqa: E402


class ProCadStudioTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="rocko_cad_v050_")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.context = {"data_dir": self.temp.name, "workspace_root": self.temp.name}

    def call_tool(self, tool, arguments=None, context=None):
        res = cad.invoke(
            tool,
            {} if arguments is None else arguments,
            self.context if context is None else context,
        )
        # Dual-encoding invariant checked on EVERY tool response!
        a_len, u_len = budget.measure_dual_json_bytes(res)
        self.assertLessEqual(a_len, budget.DEFAULT_MAX_STDOUT_BYTES, f"ASCII size {a_len} > 35 KiB")
        self.assertLessEqual(u_len, budget.DEFAULT_MAX_STDOUT_BYTES, f"UTF-8 size {u_len} > 35 KiB")
        return res

    # --- 1. Manifest Budget & Pack Catalog ---

    def test_manifest_budget_and_host_contract(self):
        manifest_path = APP / "rocko-app.json"
        raw = manifest_path.read_bytes()
        self.assertLessEqual(len(raw), 60_000, f"Manifest exceeds 60 KB: {len(raw)}")
        lines = raw.decode("utf-8").splitlines()
        # Compact 1-tool-per-line check: total lines well under 60
        self.assertLessEqual(len(lines), 60)

        manifest = json.loads(raw.decode("utf-8"))
        self.assertEqual(manifest["version"], "0.5.0")
        self.assertEqual(len(manifest["tools"]), 23)
        self.assertEqual({t["name"] for t in manifest["tools"]}, set(cad.TOOLS))
        self.assertEqual(manifest["python"]["requirements"], [])
        self.assertFalse(manifest["resources"]["gpu"])

        # Validate directly with host contract validator when available on disk
        host_src = Path(r"E:\AgentRocko\src")
        if (host_src / "agent_rocko" / "rocko_apps_contracts.py").is_file():
            if str(host_src) not in sys.path:
                sys.path.insert(0, str(host_src))
            from agent_rocko.rocko_apps_contracts import load_manifest_file, validate_manifest_dict
            parsed = validate_manifest_dict(manifest, expected_app_id="rocko-cad-studio")
            self.assertEqual(len(parsed.tools), 23)
            loaded = load_manifest_file(manifest_path, expected_app_id="rocko-cad-studio")
            self.assertEqual(loaded.version, "0.5.0")

        # Validate rocko-packs.json
        packs_doc = json.loads((APP / "rocko-packs.json").read_text(encoding="utf-8"))
        self.assertEqual(packs_doc["host_app_id"], "rocko-cad-studio")
        pack_ids = {p["pack_id"] for p in packs_doc["packs"]}
        self.assertEqual(
            pack_ids,
            {"cadquery", "openscad", "freecad", "ocp", "ezdxf", "orcaslicer", "prusaslicer"},
        )
        for p in packs_doc["packs"]:
            self.assertFalse(p["default_enabled"])
            self.assertTrue(p["license_badge"])
            self.assertFalse(safe_fs.is_c_drive_string(p["storage_subpath"]))

    # --- 2. 2D Sketch & Constraint Solver ---

    def test_sketch_and_constraint_solver_dimensioned_rect_and_hole(self):
        # Solve dimensioned rectangle (80x50 mm) + centered hole (dia 12 mm) to exact tolerances
        entities = [
            {"id": "plate", "type": "rectangle", "x": 3.5, "y": -2.0, "width": 61.0, "height": 37.0},
            {"id": "hole", "type": "circle", "cx": 15.0, "cy": 11.0, "radius": 3.2},
            {"id": "ref_line", "type": "line", "x1": 0.0, "y1": 0.0, "x2": 10.0, "y2": 4.0, "construction": True},
        ]
        constraints_list = [
            {"id": "c_anchor", "type": "fixed", "entities": ["plate.p0"], "x": 0.0, "y": 0.0},
            {"id": "c_w", "type": "distance", "entities": ["plate"], "dimension": "width", "value": 80.0},
            {"id": "c_h", "type": "distance", "entities": ["plate"], "dimension": "height", "value": 50.0},
            {"id": "c_dia", "type": "diameter", "entities": ["hole"], "value": 12.0},
            {"id": "c_center", "type": "coincident", "entities": ["hole.center", "plate.center"]},
            {"id": "c_ref_anchor", "type": "coincident", "entities": ["ref_line.start", "plate.p0"]},
            {"id": "c_ref_horiz", "type": "horizontal", "entities": ["ref_line"]},
            {"id": "c_ref_len", "type": "distance", "entities": ["ref_line"], "value": 40.0},
        ]
        solved = self.call_tool("constraint_solve", {"entities": entities, "constraints": constraints_list})
        self.assertTrue(solved["ok"], solved)
        self.assertTrue(solved["converged"])
        self.assertEqual(solved["constraint_status"], "fully_constrained")
        self.assertEqual(solved["remaining_dof"], 0)
        self.assertLess(solved["max_residual_mm"], 1e-4)

        by_id = {e["id"]: e for e in solved["entities"]}
        self.assertAlmostEqual(by_id["plate"]["x"], 0.0, places=4)
        self.assertAlmostEqual(by_id["plate"]["y"], 0.0, places=4)
        self.assertAlmostEqual(by_id["plate"]["width"], 80.0, places=4)
        self.assertAlmostEqual(by_id["plate"]["height"], 50.0, places=4)
        self.assertAlmostEqual(by_id["hole"]["cx"], 40.0, places=4)
        self.assertAlmostEqual(by_id["hole"]["cy"], 25.0, places=4)
        self.assertAlmostEqual(by_id["hole"]["radius"], 6.0, places=4)
        self.assertAlmostEqual(by_id["ref_line"]["y2"], 0.0, places=4)
        self.assertAlmostEqual(by_id["ref_line"]["x2"], 40.0, places=4)

        # Persist via sketch_manage (create, add_entity, add_constraint, solve, get, list, delete)
        created = self.call_tool("sketch_manage", {
            "action": "create",
            "name": "Bracket Profile",
            "plane": "XY",
            "entities": entities[:2],
            "constraints": constraints_list[:5],
        })
        self.assertTrue(created["ok"], created)
        sid = created["sketch_id"]
        self.assertEqual(created["sketch"]["solved"]["constraint_status"], "fully_constrained")

        added_slot = self.call_tool("sketch_manage", {
            "action": "add_entity",
            "sketch_id": sid,
            "expected_revision": 1,
            "entity": {"id": "slot1", "type": "slot", "x1": 10, "y1": 10, "x2": 30, "y2": 10, "width": 6},
        })
        self.assertTrue(added_slot["ok"], added_slot)
        self.assertEqual(added_slot["revision"], 2)
        self.assertEqual(added_slot["solve"]["constraint_status"], "under_constrained")
        self.assertGreater(added_slot["solve"]["remaining_dof"], 0)

        listed = self.call_tool("sketch_manage", {"action": "list"})
        self.assertTrue(listed["ok"])
        self.assertTrue(any(s["sketch_id"] == sid for s in listed["sketches"]))

    def test_constraint_solver_geometric_types_and_conflict_detection(self):
        # Test parallel, perpendicular, equal, concentric, symmetric, radius
        geo = self.call_tool("constraint_solve", {
            "entities": [
                {"id": "l1", "type": "line", "x1": 0, "y1": 0, "x2": 20, "y2": 3},
                {"id": "l2", "type": "line", "x1": 0, "y1": 0, "x2": 2, "y2": 18},
                {"id": "c1", "type": "circle", "cx": 10, "cy": 10, "radius": 4},
                {"id": "c2", "type": "circle", "cx": 12, "cy": 11, "radius": 9},
                {"id": "pA", "type": "point", "x": -12, "y": 5},
                {"id": "pB", "type": "point", "x": 15, "y": 7},
            ],
            "constraints": [
                {"id": "f1", "type": "fixed", "entities": ["l1.start"], "x": 0, "y": 0},
                {"id": "h1", "type": "horizontal", "entities": ["l1"]},
                {"id": "d1", "type": "distance", "entities": ["l1"], "value": 25.0},
                {"id": "co1", "type": "coincident", "entities": ["l2.start", "l1.start"]},
                {"id": "perp1", "type": "perpendicular", "entities": ["l1", "l2"]},
                {"id": "eq1", "type": "equal", "entities": ["l1", "l2"]},
                {"id": "conc1", "type": "concentric", "entities": ["c1", "c2"]},
                {"id": "rad1", "type": "radius", "entities": ["c1"], "value": 5.0},
                {"id": "sym1", "type": "symmetric", "entities": ["pA", "pB"], "axis": "y", "axis_value": 0.0},
            ],
        })
        self.assertTrue(geo["ok"], geo)
        self.assertTrue(geo["converged"])
        self.assertLess(geo["max_residual_mm"], 1e-4)
        e_map = {e["id"]: e for e in geo["entities"]}
        self.assertAlmostEqual(e_map["l2"]["x2"], 0.0, places=3)
        self.assertAlmostEqual(abs(e_map["l2"]["y2"]), 25.0, places=3)
        self.assertAlmostEqual(e_map["c1"]["cx"], e_map["c2"]["cx"], places=3)
        self.assertAlmostEqual(e_map["pA"]["x"] + e_map["pB"]["x"], 0.0, places=3)
        self.assertAlmostEqual(e_map["pA"]["y"], e_map["pB"]["y"], places=3)

        # Conflicting constraints MUST be explicitly detected!
        conflict = self.call_tool("constraint_solve", {
            "entities": [{"id": "rect", "type": "rectangle", "x": 0, "y": 0, "width": 50, "height": 30}],
            "constraints": [
                {"id": "c_fix", "type": "fixed", "entities": ["rect.p0"], "x": 0, "y": 0},
                {"id": "c_w60", "type": "distance", "entities": ["rect"], "dimension": "width", "value": 60.0},
                {"id": "c_w90", "type": "distance", "entities": ["rect"], "dimension": "width", "value": 90.0},
                {"id": "c_h40", "type": "distance", "entities": ["rect"], "dimension": "height", "value": 40.0},
            ],
        })
        self.assertTrue(conflict["ok"], conflict)
        self.assertFalse(conflict["converged"])
        self.assertEqual(conflict["constraint_status"], "over_constrained_conflicting")
        self.assertGreater(conflict["max_residual_mm"], 1.0)
        self.assertIn("c_w60", conflict["conflicting_constraints"])
        self.assertIn("c_w90", conflict["conflicting_constraints"])

    # --- 3. Parametric Feature Tree, Dependency Violation, Suppress & Rollback ---

    def test_feature_tree_rollback_suppress_and_regeneration(self):
        part = self.call_tool("part_create", {"template": "mounting_plate", "name": "Sensor Plate"})["part"]
        pid = part["part_id"]
        base_vol = part["mesh_stats"]["volume_cm3"]

        f1 = self.call_tool("feature_edit", {
            "part_id": pid,
            "action": "add",
            "feature_id": "boss_1",
            "name": "Center Boss",
            "type": "extrude",
            "depends_on": ["base_0"],
            "params": {"shape": "cylinder", "diameter_mm": 20.0, "depth_mm": 12.0, "origin_mm": [40.0, 30.0, 4.0]},
        })
        self.assertTrue(f1["ok"], f1)
        vol_with_boss = f1["regeneration"]["mesh_stats"]["volume_cm3"]
        self.assertGreater(vol_with_boss, base_vol)

        f2 = self.call_tool("feature_edit", {
            "part_id": pid,
            "action": "add",
            "feature_id": "pat_1",
            "name": "Boss Linear Pattern",
            "type": "linear_pattern",
            "depends_on": ["boss_1"],
            "params": {"target_feature_id": "boss_1", "count_x": 2, "count_y": 1, "spacing_x_mm": 24.0},
        })
        self.assertTrue(f2["ok"], f2)
        vol_with_pattern = f2["regeneration"]["mesh_stats"]["volume_cm3"]
        self.assertGreater(vol_with_pattern, vol_with_boss)

        # Dependency violation: moving pat_1 before boss_1 must fail 409!
        bad_order = self.call_tool("feature_edit", {
            "part_id": pid,
            "action": "reorder",
            "feature_id": "pat_1",
            "target_index": 1,
        })
        self.assertFalse(bad_order["ok"])
        self.assertEqual(bad_order["status"], 409)
        self.assertEqual(bad_order["error"]["code"], "dependency_violation")

        # Suppressing boss_1 cascades suppressed_by_dependency to pat_1
        sup = self.call_tool("feature_edit", {"part_id": pid, "action": "suppress", "feature_id": "boss_1"})
        self.assertTrue(sup["ok"], sup)
        states = {s["feature_id"]: s["state"] for s in sup["regeneration"]["feature_states"]}
        self.assertEqual(states["boss_1"], "suppressed")
        self.assertEqual(states["pat_1"], "suppressed_by_dependency")
        self.assertAlmostEqual(sup["regeneration"]["mesh_stats"]["volume_cm3"], base_vol, places=3)

        # Unsuppress and rollback to index 0 (base only), then roll forward cleanly
        self.assertTrue(self.call_tool("feature_edit", {"part_id": pid, "action": "unsuppress", "feature_id": "boss_1"})["ok"])
        rb = self.call_tool("feature_edit", {"part_id": pid, "action": "rollback", "rollback_index": 0})
        self.assertTrue(rb["ok"], rb)
        self.assertEqual(rb["regeneration"]["active_feature_count"], 1)
        self.assertEqual(rb["regeneration"]["rolled_back_feature_count"], 2)
        self.assertAlmostEqual(rb["regeneration"]["mesh_stats"]["volume_cm3"], base_vol, places=3)

        rf = self.call_tool("feature_edit", {"part_id": pid, "action": "rollback", "clear_rollback": True})
        self.assertTrue(rf["ok"], rf)
        self.assertEqual(rf["regeneration"]["active_feature_count"], 3)
        self.assertAlmostEqual(rf["regeneration"]["mesh_stats"]["volume_cm3"], vol_with_pattern, places=3)

        # H02: Stale revision 1 MUST fail 409 after feature_edit mutations!
        stale_upd = self.call_tool("param_update", {"part_id": pid, "expected_revision": 1, "params": {"thickness": 6.0}})
        self.assertFalse(stale_upd["ok"])
        self.assertEqual(stale_upd["status"], 409)
        self.assertEqual(stale_upd["error"]["code"], "revision_conflict")

        # param_update with current revision succeeds and automatically regenerates the feature tree
        upd = self.call_tool(
            "param_update",
            {"part_id": pid, "expected_revision": rf["part_revision"], "params": {"thickness": 6.0}},
        )
        self.assertTrue(upd["ok"], upd)
        self.assertTrue(upd.get("feature_tree_regenerated"))

    # --- 4. Assembly Management, Mates, Interference & Exploded View ---

    def test_assembly_interference_mates_explode_and_bom_csv(self):
        p1 = self.call_tool("part_create", {"template": "spacer_ring", "name": "Ring A"})["part"]
        p2 = self.call_tool("part_create", {"template": "spacer_ring", "name": "Ring B"})["part"]

        # Place both rings overlapping at origin -> MUST detect interference!
        asm = self.call_tool("assembly_manage", {
            "action": "create",
            "name": "Dual Ring Stack",
            "components": [
                {"instance_id": "r1", "part_id": p1["part_id"], "name": "Base Ring", "position_mm": [0, 0, 0], "fixed": True},
                {"instance_id": "r2", "part_id": p2["part_id"], "name": "Upper Ring", "position_mm": [5, 0, 2]},
            ],
        })
        self.assertTrue(asm["ok"], asm)
        aid = asm["assembly_id"]
        self.assertTrue(asm["interference"]["has_interference"])
        self.assertEqual(asm["interference"]["collision_count"], 1)
        self.assertGreater(asm["interference"]["collisions"][0]["overlap_volume_mm3"], 0.0)

        # Add coincident mate along Z -> seats r2 directly atop r1 -> zero interference!
        mated = self.call_tool("assembly_manage", {
            "action": "add_mate",
            "assembly_id": aid,
            "mate_type": "coincident",
            "source_instance": "r1",
            "target_instance": "r2",
            "axis": "z",
            "offset_mm": 0.5,
        })
        self.assertTrue(mated["ok"], mated)
        self.assertFalse(mated["interference"]["has_interference"])
        self.assertEqual(mated["interference"]["collision_count"], 0)
        self.assertGreaterEqual(mated["interference"]["min_clearance_mm"], 0.49)

        # Exploded view separates display positions while preserving base coordinates
        exp = self.call_tool("assembly_manage", {
            "action": "explode",
            "assembly_id": aid,
            "explode_factor": 1.5,
        })
        self.assertTrue(exp["ok"], exp)
        c_by_id = {c["instance_id"]: c for c in exp["components"]}
        self.assertNotEqual(c_by_id["r2"]["exploded_position_mm"], c_by_id["r2"]["position_mm"])

        # BOM estimate on assembly_id with CSV export + Artifact Exchange v1 for rocko-data-studio
        bom_res = self.call_tool("bom_estimate", {
            "assembly_id": aid,
            "material": "PETG",
            "export_csv": True,
            "filename": "dual_ring_bom",
        })
        self.assertTrue(bom_res["ok"], bom_res)
        self.assertEqual(bom_res["artifact"]["kind"], "table.csv")
        self.assertIn("rocko-data-studio", bom_res["recommended_consumers"])
        ok_art, msg_art = artifacts.verify_artifact_receipt(bom_res["artifact"], app_root=self.root)
        self.assertTrue(ok_art, msg_art)
        csv_text = Path(bom_res["csv_export"]["path"]).read_text(encoding="utf-8")
        self.assertIn("PLA", csv_text)
        self.assertIn("PETG", csv_text)

    # --- 5. 2D Orthographic Engineering Drawing Export (SVG + R12 DXF) ---

    def test_drawing_export_svg_and_dxf_with_artifacts(self):
        part = self.call_tool("part_create", {"template": "l_bracket", "name": "Servo Bracket"})["part"]
        res = self.call_tool("drawing_export", {
            "part_id": part["part_id"],
            "format": "both",
            "projection": "third_angle",
            "filename": "servo_bracket_dwg",
        })
        self.assertTrue(res["ok"], res)
        self.assertIn("svg", res["files"])
        self.assertIn("dxf", res["files"])

        svg_path = Path(res["files"]["svg"]["path"])
        dxf_path = Path(res["files"]["dxf"]["path"])
        svg_text = svg_path.read_text(encoding="utf-8")
        dxf_text = dxf_path.read_text(encoding="ascii")

        for token in ("<svg", 'id="view-front"', 'id="view-top"', 'id="view-right"', 'id="view-iso"', 'id="dimensions"', 'id="title-block"', 'id="scale-bar"', "35.00 mm", "45.00 mm", "40.00 mm"):
            self.assertIn(token, svg_text)
        self.assertNotIn("http://", svg_text.replace("http://www.w3.org/2000/svg", ""))

        for token in ("SECTION", "HEADER", "AC1009", "$INSUNITS", "TABLES", "LAYER", "ENTITIES", "LINE", "TEXT", "EOF"):
            self.assertIn(token, dxf_text)

        for art in res["artifacts"]:
            ok_v, reason = artifacts.verify_artifact_receipt(art, app_root=self.root)
            self.assertTrue(ok_v, reason)

    # --- 6. Reference 20x20x20 mm Cube Slicing & G-Code Inspection ---

    def test_slice_reference_20mm_cube_and_inspect_gcode(self):
        # Slice a reference 20x20x20 mm cube at 0.20 mm layer height -> exact 100 layers!
        sliced = self.call_tool("slice_execute", {
            "cube_mm": [20.0, 20.0, 20.0],
            "profile": "standard_020",
            "layer_height_mm": 0.20,
            "wall_loops": 2,
            "infill_percent": 20.0,
            "material": "PLA",
            "filename": "ref_cube_20mm",
        })
        self.assertTrue(sliced["ok"], sliced)
        self.assertEqual(sliced["slicer_backend"], "stdlib")
        self.assertFalse(sliced["machine_control_enabled"])
        gcode_path = Path(sliced["path"])
        self.assertTrue(gcode_path.is_file())

        # Verify Artifact Exchange v1 receipt
        ok_v, reason = artifacts.verify_artifact_receipt(sliced["artifact"], app_root=self.root)
        self.assertTrue(ok_v, reason)

        # Inspect generated G-code independently via gcode_inspect (read-only!)
        insp = self.call_tool(
            "gcode_inspect",
            {"gcode_path": str(gcode_path), "material": "PLA", "preview_layer": 50},
            dict(self.context, read_only=True),
        )
        self.assertTrue(insp["ok"], insp)
        self.assertEqual(insp["layer_count"], 100)
        size = insp["bounds_mm"]["size"]
        for axis_idx, label in enumerate(("X", "Y", "Z")):
            self.assertLessEqual(
                abs(size[axis_idx] - 20.0),
                0.1,
                f"{label} bound {size[axis_idx]} differs from 20.0 mm by > 0.1 mm",
            )
        self.assertGreater(insp["filament_mm"], 200.0)
        self.assertGreater(insp["filament_mass_g"], 0.5)
        self.assertGreater(insp["estimated_print_time_seconds"], 10.0)
        self.assertTrue(insp["checks"]["fits_bed"])
        self.assertTrue(insp["checks"]["has_retractions"])
        self.assertGreater(len(insp["preview_segments"]), 4)

        # Also test slicing an exported STL file via stl_path
        part = self.call_tool("part_create", {"template": "spacer_ring"})["part"]
        stl_exp = self.call_tool("export_mesh", {"part_id": part["part_id"], "format": "stl"})
        self.assertTrue(stl_exp["ok"], stl_exp)
        stl_slice = self.call_tool("slice_execute", {"stl_path": stl_exp["path"], "layer_height_mm": 0.20})
        self.assertTrue(stl_slice["ok"], stl_slice)
        self.assertEqual(stl_slice["inspection"]["layer_count"], 30)  # 6.0 / 0.20 = 30

        # Requesting uninstalled external slicer fails gracefully with 503
        with patch.object(cad.slicers, "resolve_external_slicer", return_value=None):
            miss = self.call_tool("slice_execute", {"cube_mm": [10, 10, 10], "slicer_backend": "orcaslicer"})
        self.assertFalse(miss["ok"])
        self.assertEqual(miss["status"], 503)
        self.assertEqual(miss["error"]["code"], "backend_unavailable")

    # --- 7. 3MF Export, Upgraded Mesh/Printability & Artifact Tamper Detection ---

    def test_3mf_export_artifact_roundtrip_and_dfm_upgrades(self):
        part = self.call_tool("part_create", {"template": "enclosure", "name": "Controller Box"})["part"]
        pid = part["part_id"]

        # Section-plane slice via mesh_evaluate
        me = self.call_tool("mesh_evaluate", {"part_id": pid, "section_z_mm": 15.0})
        self.assertTrue(me["ok"], me)
        self.assertGreater(me["section"]["segment_count"], 0)
        self.assertGreater(me["mesh_stats"]["surface_area_cm2"], 0)

        # Upgraded DFM printability_check
        pc = self.call_tool("printability_check", {"part_id": pid, "overhang_angle_deg": 45.0, "nozzle_diameter_mm": 0.4})
        self.assertTrue(pc["ok"], pc)
        self.assertIn("dfm", pc)
        self.assertTrue(pc["dfm"]["manifold_ok"])
        self.assertGreater(pc["dfm"]["bed_contact_area_mm2"], 0)

        # Export 3MF & verify ZIP + Artifact Exchange v1 roundtrip
        exp = self.call_tool("export_mesh", {"part_id": pid, "format": "3mf", "filename": "controller_box"})
        self.assertTrue(exp["ok"], exp)
        self.assertEqual(exp["artifact"]["kind"], "mesh.3mf")
        self.assertIn("rocko-3d-studio", exp["recommended_consumers"])
        out_path = Path(exp["path"])
        with zipfile.ZipFile(out_path, "r") as zf:
            names = set(zf.namelist())
            self.assertIn("[Content_Types].xml", names)
            self.assertIn("_rels/.rels", names)
            self.assertIn("3D/3dmodel.model", names)
            model_xml = zf.read("3D/3dmodel.model").decode("utf-8")
            self.assertIn("<vertex ", model_xml)
            self.assertIn("<triangle ", model_xml)

        ok_v, reason = artifacts.verify_artifact_receipt(exp["artifact"], app_root=self.root)
        self.assertTrue(ok_v, reason)

        # Tampering 1 byte MUST fail integrity verification
        raw = bytearray(out_path.read_bytes())
        raw[-1] ^= 0xFF
        out_path.write_bytes(bytes(raw))
        ok_bad, msg_bad = artifacts.verify_artifact_receipt(exp["artifact"], app_root=self.root)
        self.assertFalse(ok_bad)
        self.assertIn("mismatch", msg_bad.lower())

    # --- 8. P0 Dual ASCII + UTF-8 Stdout Budget (Emoji/CJK/ANSI/NaN) ---

    def test_stdout_dual_encoding_emoji_cjk_control_and_nan(self):
        # Create parts with dense emoji/CJK names to amplify ASCII escaping (~6x-12x expansion for surrogate-pair emoji!)
        emoji_name = ("🔧🚀⚙️🔥部品" * 20)[:110]
        for _ in range(55):
            r = self.call_tool("part_create", {"template": "spacer_ring", "name": emoji_name})
            self.assertTrue(r["ok"], r)

        listed = self.call_tool("part_list", {"limit": 100})
        self.assertTrue(listed["ok"], listed)
        a_bytes, u_bytes = budget.measure_dual_json_bytes(listed)
        self.assertLessEqual(a_bytes, budget.DEFAULT_MAX_STDOUT_BYTES)
        self.assertLessEqual(u_bytes, budget.DEFAULT_MAX_STDOUT_BYTES)
        self.assertTrue(listed["has_more"])
        self.assertIn("next_after", listed)

        # Direct budget test: 2,500 emojis + ANSI codes + control chars
        huge_payload = {
            "ok": True,
            "stdout": "\x1b[31m" + ("🚀漢字" * 2500) + "\x00\x07\x1b[0m",
        }
        bounded = budget.enforce_response_budget(huge_payload)
        a2, u2 = budget.measure_dual_json_bytes(bounded)
        self.assertLessEqual(a2, budget.DEFAULT_MAX_STDOUT_BYTES)
        self.assertLessEqual(u2, budget.DEFAULT_MAX_STDOUT_BYTES)
        self.assertNotIn("\x1b", bounded.get("stdout", ""))
        self.assertNotIn("\x00", bounded.get("stdout", ""))

        # Non-finite floats must be rejected!
        with self.assertRaises(ValueError):
            budget.sanitize_payload({"x": math.nan}, reject_nonfinite=True)
        with self.assertRaises(ValueError):
            budget.sanitize_payload({"x": math.inf}, reject_nonfinite=True)
        p_nan = self.call_tool("part_create", {"template": "spacer_ring"})["part"]
        nan_res = self.call_tool(
            "param_update",
            {"part_id": p_nan["part_id"], "expected_revision": 1, "params": {"height": float("nan")}},
        )
        self.assertFalse(nan_res["ok"])
        self.assertEqual(nan_res["status"], 400)
        self.assertIn("finite", nan_res["error"]["message"].lower())

    # --- 9. P0 Host DB Preservation (DELETE and WAL modes + Custom Columns) ---

    def test_host_revision_preservation_delete_and_wal_modes(self):
        for initial_mode in ("delete", "wal"):
            with self.subTest(journal_mode=initial_mode):
                host_db = self.root / f"host_{initial_mode}" / "app.sqlite3"
                host_db.parent.mkdir(parents=True, exist_ok=True)
                conn = sqlite3.connect(host_db)
                try:
                    conn.execute(f"PRAGMA journal_mode = {initial_mode.upper()}")
                    conn.execute(
                        "CREATE TABLE app_state ("
                        "id INTEGER PRIMARY KEY, state_json TEXT NOT NULL, state_revision INTEGER NOT NULL, "
                        "updated_at_ns INTEGER NOT NULL, last_tool TEXT NOT NULL, custom_owner TEXT NOT NULL)"
                    )
                    conn.execute(
                        "INSERT INTO app_state VALUES (1, '{\"pinned\":true}', 4, 12345, 'host_init', 'custom_val')"
                    )
                    conn.commit()
                finally:
                    conn.close()

                ctx = {"data_dir": str(self.root / f"data_{initial_mode}"), "workspace_root": str(self.root), "db_path": str(host_db)}
                created = self.call_tool("part_create", {"template": "spacer_ring"}, ctx)
                self.assertTrue(created["ok"], created)

                conn = sqlite3.connect(host_db)
                try:
                    actual_mode = conn.execute("PRAGMA journal_mode").fetchone()[0].lower()
                    row = conn.execute(
                        "SELECT state_json, state_revision, updated_at_ns, last_tool, custom_owner FROM app_state WHERE id=1"
                    ).fetchone()
                finally:
                    conn.close()
                self.assertEqual(actual_mode, initial_mode, f"Journal mode mutated from {initial_mode} to {actual_mode}!")
                self.assertEqual(row[0], '{"pinned":true}')
                self.assertEqual(row[1], 5)
                self.assertGreater(row[2], 12345)
                self.assertEqual(row[3], "host_init")
                self.assertEqual(row[4], "custom_val")

    # --- 10. P0 Read-Only Dispatch Across ALL Pro & Existing Write Tools ---

    def test_read_only_dispatch_blocks_all_mutations_and_exports(self):
        ro_dir = self.root / "ro_empty"
        ro_ctx = {"data_dir": str(ro_dir), "workspace_root": str(ro_dir), "read_only": True}
        write_cases = [
            ("part_create", {"template": "spacer_ring"}),
            ("param_update", {"part_id": "p1", "params": {"height": 5}}),
            ("script_save", {"part_id": "p1", "script": "x = 1", "expected_sha256": "0" * 64}),
            ("export_mesh", {"part_id": "p1", "format": "stl"}),
            ("openscad_plan", {"part_id": "p1"}),
            ("openscad_render", {"part_id": "p1"}),
            ("cadquery_execute", {"part_id": "p1"}),
            ("backend_install", {"backend": "openscad", "accept_license": True}),
            ("backend_remove", {"backend": "openscad"}),
            ("sketch_manage", {"action": "create", "name": "S1"}),
            ("feature_edit", {"part_id": "p1", "action": "add", "type": "fillet"}),
            ("assembly_manage", {"action": "create", "name": "A1"}),
            ("drawing_export", {"part_id": "p1", "format": "svg"}),
            ("slice_execute", {"cube_mm": [10, 10, 10]}),
            ("bom_estimate", {"template": "spacer_ring", "export_csv": True}),
        ]
        for tool, args in write_cases:
            with self.subTest(tool=tool):
                res = self.call_tool(tool, args, ro_ctx)
                self.assertFalse(res["ok"], res)
                self.assertEqual(res["status"], 403)
        self.assertFalse(ro_dir.exists(), "Read-only dispatch must never create data_dir or files")

        # Pure read-only Pro tools still succeed in read_only=True
        cs = self.call_tool(
            "constraint_solve",
            {"entities": [{"id": "p1", "type": "point", "x": 1, "y": 2}], "constraints": [{"type": "fixed", "entities": ["p1"], "x": 0, "y": 0}]},
            ro_ctx,
        )
        self.assertTrue(cs["ok"], cs)
        gi = self.call_tool("gcode_inspect", {"gcode_text": "G21\nG90\nM83\n;LAYER:0\nG0 Z0.2\nG1 X10 Y0 E0.5 F1800\n"}, ro_ctx)
        self.assertTrue(gi["ok"], gi)
        self.assertEqual(gi["layer_count"], 1)

    # --- 11. P0 4 MiB Durable Write Ordering (4MiB-1, 4MiB, 4MiB+1) ---

    def test_large_write_durability_4mib_boundary_and_ordering(self):
        threshold = durable_io.LARGE_FILE_THRESHOLD_BYTES
        self.assertEqual(threshold, 4 * 1024 * 1024)

        for label, size, expect_large in (
            ("minus_one", threshold - 1, False),
            ("exact_4mib", threshold, True),
            ("plus_one", threshold + 1, True),
        ):
            with self.subTest(case=label):
                events = []
                real_fsync = os.fsync
                real_replace = os.replace

                def spy_fsync(fd):
                    events.append("fsync")
                    return real_fsync(fd)

                def spy_fadvise(fd, off, length, adv):
                    events.append(("fadvise", off, length, adv))

                def spy_replace(src, dst):
                    events.append("replace")
                    return real_replace(src, dst)

                target = self.root / f"dur_{label}.bin"
                data = b"\x5a" * size
                with patch.object(durable_io.os, "fsync", side_effect=spy_fsync), \
                     patch.object(durable_io.os, "posix_fadvise", side_effect=spy_fadvise, create=True), \
                     patch.object(durable_io.os, "POSIX_FADV_DONTNEED", 4, create=True), \
                     patch.object(durable_io.os, "replace", side_effect=spy_replace):
                    written = durable_io.atomic_write_bytes(target, data, always_fsync=False)

                self.assertEqual(written, size)
                self.assertEqual(target.stat().st_size, size)
                if expect_large:
                    self.assertEqual(events, ["fsync", ("fadvise", 0, 0, 4), "replace"])
                else:
                    self.assertEqual(events, ["replace"])

        # Interrupted write preserves existing file & cleans up temp file
        existing = self.root / "keep.bin"
        existing.write_bytes(b"original_ok")

        def boom(fh):
            fh.write(b"partial")
            raise OSError("disk full")

        with self.assertRaises(OSError):
            durable_io.atomic_write_stream(existing, boom)
        self.assertEqual(existing.read_bytes(), b"original_ok")
        self.assertEqual(list(self.root.glob(".cad-*.tmp")), [])

    # --- 12. P0 Off-C: Portable Paths, Reparse Points & Windows PID Reuse ---

    def test_portable_paths_and_reparse_point_guards(self):
        for bad in (
            r"C:\Users\chris\cad",
            "c:/temp/cad",
            "/mnt/c/Windows",
            "/cygdrive/c/Users",
            r"\\server\share\cad",
            "E:relative_drive",
            str(self.root / ".." / "escape"),
            str(self.root / "file.stl:ads_stream"),
        ):
            with self.subTest(bad_path=bad):
                with self.assertRaises((safe_fs.UnsafePathError, ValueError)):
                    safe_fs.validate_safe_path(bad)

        # Simulate Windows junction / reparse point via lstat st_file_attributes = 0x0400
        junction_path = self.root / "fake_junction"
        junction_path.mkdir()

        class _FakeReparseStat:
            st_mode = 0o040755
            st_reparse_tag = 0
            st_file_attributes = 0x0400

        with patch.object(Path, "lstat", return_value=_FakeReparseStat()):
            self.assertTrue(safe_fs.is_symlink_or_reparse(junction_path))

    def test_windows_process_identity_pid_reuse_guard(self):
        with patch.object(processes.os, "name", "nt"), \
             patch.object(processes.os, "kill", side_effect=AssertionError("os.kill called on nt")):
            with patch.object(processes, "get_process_creation_time", return_value=999999):
                # Fake kernel32 reporting active PID, but creation time mismatches expected!
                import types
                class _D:
                    def __init__(self, value=0): self.value = value
                class _K32:
                    def __init__(self):
                        self.closed = []
                        self.OpenProcess = lambda *a: 77
                        self.GetExitCodeProcess = self._gec
                        self.CloseHandle = lambda h: self.closed.append(h)
                    def _gec(self, h, ptr):
                        ptr.value = 259
                        return True
                k32 = _K32()
                # Attach argtypes/restype attrs
                for fn_name in ("OpenProcess", "GetExitCodeProcess", "CloseHandle"):
                    fn = getattr(k32, fn_name)
                    wrapper = type("_W", (), {"__call__": lambda self, *a, _f=fn: _f(*a), "argtypes": None, "restype": None})()
                    setattr(k32, fn_name, wrapper)
                fake_ct = types.SimpleNamespace(
                    WinDLL=lambda name, use_last_error=False: k32,
                    get_last_error=lambda: 0,
                    byref=lambda o: o,
                    POINTER=lambda t: t,
                    wintypes=types.SimpleNamespace(DWORD=_D, BOOL=int, HANDLE=int),
                )
                with patch.dict("sys.modules", {"ctypes": fake_ct, "ctypes.wintypes": fake_ct.wintypes}):
                    self.assertTrue(processes.is_pid_alive(1234, expected_create_time=999999))
                    self.assertFalse(processes.is_pid_alive(1234, expected_create_time=111111))
                    self.assertEqual(k32.closed, [77, 77])

    # --- 13. Codex Review Regressions: Real CSG, Empty Rollback, H01/H02/H10/M10/M14 ---

    def test_csg_cut_shell_chamfer_patterns_sketch_and_empty_rollback(self):
        part = self.call_tool("part_create", {"template": "mounting_plate", "name": "CSG Plate"})["part"]
        pid = part["part_id"]
        base_vol_mm3 = part["mesh_stats"]["volume_mm3"]
        stl_base = Path(self.call_tool("export_mesh", {"part_id": pid, "format": "stl", "filename": "base_plate"})["path"]).read_bytes()

        # C01: Centered 10x10x4 cut removes EXACTLY 400 mm^3 and changes exported binary STL
        cut1 = self.call_tool("feature_edit", {
            "part_id": pid,
            "action": "add",
            "feature_id": "cut1",
            "type": "cut",
            "depends_on": ["base_0"],
            "params": {"shape": "box", "width_mm": 10.0, "length_mm": 10.0, "depth_mm": 4.0, "origin_mm": [35.0, 25.0, 0.0]},
        })
        self.assertTrue(cut1["ok"], cut1)
        self.assertEqual(cut1["part_revision"], 2)  # H02: part revision bumped!
        self.assertTrue(cut1["regeneration"]["mesh_stats"]["watertight"])  # C01: watertight 0 open edges!
        self.assertEqual(cut1["regeneration"]["mesh_stats"]["open_edge_count"], 0)
        self.assertAlmostEqual(base_vol_mm3 - cut1["regeneration"]["mesh_stats"]["volume_mm3"], 400.0, delta=1.0)
        stl_cut = Path(self.call_tool("export_mesh", {"part_id": pid, "expected_revision": 2, "format": "stl", "filename": "cut_plate"})["path"]).read_bytes()
        self.assertNotEqual(stl_base, stl_cut)

        # H02: Old revision export rejected with 409
        stale_exp = self.call_tool("export_mesh", {"part_id": pid, "expected_revision": 1, "format": "stl"})
        self.assertFalse(stale_exp["ok"])
        self.assertEqual(stale_exp["status"], 409)

        # H01: Template-only OpenSCAD/STEP rejects custom featured part explicitly
        scad_bad = self.call_tool("openscad_plan", {"part_id": pid})
        self.assertFalse(scad_bad["ok"])
        self.assertEqual(scad_bad["status"], 422)
        self.assertEqual(scad_bad["error"]["code"], "unsupported_feature_export")

        # C01: Outside cut leaves volume unchanged
        cut_out = self.call_tool("feature_edit", {
            "part_id": pid,
            "action": "add",
            "feature_id": "cut_out",
            "type": "cut",
            "depends_on": ["cut1"],
            "params": {"shape": "box", "width_mm": 10.0, "length_mm": 10.0, "depth_mm": 4.0, "origin_mm": [500.0, 500.0, 0.0]},
        })
        self.assertTrue(cut_out["ok"], cut_out)
        self.assertAlmostEqual(
            cut_out["regeneration"]["mesh_stats"]["volume_mm3"],
            cut1["regeneration"]["mesh_stats"]["volume_mm3"],
            delta=0.1,
        )

        # C02: Linear pattern of cut subtracts another 400 mm^3 and preserves 4 mm height
        pat = self.call_tool("feature_edit", {
            "part_id": pid,
            "action": "add",
            "feature_id": "pat_cut",
            "type": "linear_pattern",
            "depends_on": ["cut1"],
            "params": {"target_feature_id": "cut1", "count_x": 2, "count_y": 1, "spacing_x_mm": 15.0},
        })
        self.assertTrue(pat["ok"], pat)
        self.assertAlmostEqual(base_vol_mm3 - pat["regeneration"]["mesh_stats"]["volume_mm3"], 800.0, delta=1.5)
        self.assertAlmostEqual(pat["regeneration"]["mesh_stats"]["bounding_box_mm"]["height"], 4.0, delta=0.01)

        # C03: Rollback to -1 makes geometry genuinely empty -> mesh_evaluate & export_mesh return 422 empty_mesh!
        rb_empty = self.call_tool("feature_edit", {"part_id": pid, "action": "rollback", "rollback_index": -1})
        self.assertTrue(rb_empty["ok"], rb_empty)
        self.assertEqual(rb_empty["regeneration"]["mesh_stats"]["face_count"], 0)
        me_empty = self.call_tool("mesh_evaluate", {"part_id": pid})
        self.assertFalse(me_empty["ok"])
        self.assertEqual(me_empty["status"], 422)
        self.assertEqual(me_empty["error"]["code"], "empty_mesh")
        exp_empty = self.call_tool("export_mesh", {"part_id": pid, "format": "stl"})
        self.assertFalse(exp_empty["ok"])
        self.assertEqual(exp_empty["error"]["code"], "empty_mesh")

        # M10 + H02: Extruding persisted sketches on XY/XZ/YZ with offset_mm, AND linked sketch edit bumps part revision!
        p_sk = self.call_tool("part_create", {"template": "mounting_plate", "name": "Sketch Boss Plate"})["part"]
        sk = self.call_tool("sketch_manage", {
            "action": "create",
            "part_id": p_sk["part_id"],
            "name": "Boss Sketch",
            "plane": "XZ",
            "offset_mm": 5.0,
            "entities": [{"id": "r1", "type": "rectangle", "x": 10.0, "y": 10.0, "width": 10.0, "height": 10.0}],
        })
        self.assertTrue(sk["ok"], sk)
        sk_ext = self.call_tool("feature_edit", {
            "part_id": p_sk["part_id"],
            "action": "add",
            "feature_id": "boss_sk",
            "type": "extrude",
            "depends_on": ["base_0"],
            "params": {"sketch_id": sk["sketch_id"], "depth_mm": 5.0, "origin_mm": [0.0, 0.0, 0.0]},
        })
        self.assertTrue(sk_ext["ok"], sk_ext)
        self.assertTrue(sk_ext["regeneration"]["mesh_stats"]["watertight"])
        # XZ extrusion spans Z up to 20 mm (distinct from XY!)
        self.assertGreater(sk_ext["regeneration"]["mesh_stats"]["bounding_box_mm"]["height"], 15.0)
        rev_before_sk_edit = sk_ext["part_revision"]
        # Editing linked sketch MUST bump owning part revision!
        self.assertTrue(self.call_tool("sketch_manage", {
            "action": "update_entity",
            "sketch_id": sk["sketch_id"],
            "entity_id": "r1",
            "entity": {"type": "rectangle", "width": 15.0, "height": 10.0},
        })["ok"])
        p_after = self.call_tool("part_get", {"part_id": p_sk["part_id"]})
        self.assertGreater(p_after["revision"], rev_before_sk_edit)

        # C01 + C02: Watertight attached box extrude and spacer ring shell
        p_ring_sh = self.call_tool("part_create", {"template": "spacer_ring", "params": {"outer_diameter": 30, "inner_diameter": 10, "height": 12}})["part"]
        sh_res = self.call_tool("feature_edit", {
            "part_id": p_ring_sh["part_id"],
            "action": "add",
            "feature_id": "sh1",
            "type": "shell",
            "depends_on": ["base_0"],
            "params": {"wall_thickness_mm": 2.0},
        })
        self.assertTrue(sh_res["ok"], sh_res)
        self.assertTrue(sh_res["regeneration"]["mesh_stats"]["watertight"])
        self.assertEqual(sh_res["regeneration"]["mesh_stats"]["open_edge_count"], 0)

        # H10: Thin 0.2 mm feature AND deep 3.8 mm pocket cut leaving 0.2 mm floor MUST fail printability_check!
        p_deep = self.call_tool("part_create", {"template": "mounting_plate", "name": "Deep Pocket"})["part"]
        self.assertTrue(self.call_tool("feature_edit", {
            "part_id": p_deep["part_id"],
            "action": "add",
            "feature_id": "deep_cut",
            "type": "cut",
            "depends_on": ["base_0"],
            "params": {"shape": "box", "width_mm": 10.0, "length_mm": 10.0, "depth_mm": 3.8, "origin_mm": [35.0, 25.0, 0.2]},
        })["ok"])
        pc_deep = self.call_tool("printability_check", {"part_id": p_deep["part_id"]})
        self.assertTrue(pc_deep["ok"], pc_deep)
        self.assertAlmostEqual(pc_deep["min_wall_mm"], 0.2, places=3)
        self.assertFalse(pc_deep["printable"])

        ring = self.call_tool("part_create", {"template": "spacer_ring", "name": "Thin Fin Ring"})["part"]
        self.assertTrue(self.call_tool("feature_edit", {
            "part_id": ring["part_id"],
            "action": "add",
            "feature_id": "thin_fin",
            "type": "extrude",
            "depends_on": ["base_0"],
            "params": {"shape": "box", "width_mm": 0.2, "length_mm": 10.0, "depth_mm": 5.0, "origin_mm": [0.0, 0.0, 6.0]},
        })["ok"])
        pc = self.call_tool("printability_check", {"part_id": ring["part_id"]})
        self.assertTrue(pc["ok"], pc)
        self.assertAlmostEqual(pc["min_wall_mm"], 0.2, places=3)
        self.assertFalse(pc["checks"]["wall_thickness"])
        self.assertFalse(pc["printable"])

        # M14: Overhang angle comparison direction: 45-deg downward face flagged at 30-deg limit, NOT at 60-deg limit!
        slope_mesh = cad.mesh.Mesh()
        # Outward normal (0, +1/sqrt2, -1/sqrt2) -> downward 45-deg slope from vertical
        slope_mesh.triangle((0.0, 0.0, 0.0), (0.0, 10.0, 10.0), (10.0, 0.0, 0.0))
        st_30 = cad.mesh.stats(slope_mesh, overhang_angle_deg=30.0)
        st_60 = cad.mesh.stats(slope_mesh, overhang_angle_deg=60.0)
        self.assertEqual(st_30["overhang_face_count"], 1)
        self.assertEqual(st_60["overhang_face_count"], 0)

    # --- 14. Codex Review Regressions: Slicer Hole Offsets, External CLI, Modal/Arc/G92 G-code ---

    def test_slicer_hole_offsets_empty_slice_external_cli_and_gcode_parser(self):
        # C04: Spacer ring bore (nominal R=5.0 mm) inner wall must offset OUTWARD into solid (> 5.15 mm)!
        ring = self.call_tool("part_create", {"template": "spacer_ring"})["part"]
        sliced = self.call_tool("slice_execute", {"part_id": ring["part_id"], "profile": "standard_020"})
        self.assertTrue(sliced["ok"], sliced)
        gc_text = Path(sliced["path"]).read_text(encoding="ascii")
        radii = []
        in_l1 = False
        in_outer = False
        for ln in gc_text.splitlines():
            if ln == ";LAYER:1":
                in_l1 = True
            elif ln.startswith(";LAYER:") and in_l1:
                break
            elif in_l1 and ln == ";TYPE:WALL-OUTER":
                in_outer = True
            elif in_l1 and ln.startswith(";TYPE:"):
                in_outer = False
            elif in_l1 and in_outer and ln.startswith("G1 X"):
                coords = {tok[0]: float(tok[1:]) for tok in ln.split() if len(tok) > 1 and tok[0] in ("X", "Y")}
                if "X" in coords and "Y" in coords:
                    radii.append(math.hypot(coords["X"] - 110.0, coords["Y"] - 110.0))
        self.assertGreater(min(radii), 5.15)
        self.assertLess(max(radii), 11.85)

        # C04: Thin 22 mm OD / 20 mm ID ring MUST NEVER extrude across the 20 mm bore!
        thin_ring = self.call_tool("part_create", {
            "template": "spacer_ring",
            "params": {"outer_diameter": 22.0, "inner_diameter": 20.0, "height": 2.0},
        })["part"]
        sl_thin = self.call_tool("slice_execute", {"part_id": thin_ring["part_id"], "profile": "standard_020"})
        self.assertTrue(sl_thin["ok"], sl_thin)
        insp_thin = self.call_tool("gcode_inspect", {"gcode_path": sl_thin["path"], "preview_layer": 1})
        for seg in insp_thin["preview_segments"]:
            if seg["kind"] == "extrude":
                mx = 0.5 * (seg["x0"] + seg["x1"]) - 110.0
                my = 0.5 * (seg["y0"] + seg["y1"]) - 110.0
                self.assertGreaterEqual(math.hypot(mx, my), 9.8, f"Extrusion crossed 20 mm bore: {seg}")

        # H11: Flat single-triangle STL AND mixed closed+open STL rejected cleanly!
        flat_stl = self.root / "flat.stl"
        flat_stl.write_text("solid flat\nfacet normal 0 0 1\nouter loop\nvertex 0 0 0\nvertex 10 0 0\nvertex 5 10 0\nendloop\nendfacet\nendsolid flat\n", encoding="ascii")
        flat_res = self.call_tool("slice_execute", {"stl_path": str(flat_stl), "filename": "should_not_exist"})
        self.assertFalse(flat_res["ok"])
        self.assertEqual(flat_res["error"]["code"], "empty_slice")
        self.assertFalse((self.root / "exports" / "should_not_exist.gcode").exists())

        mixed_m = cad.mesh.Mesh()
        cad.features._append_box(mixed_m, 0, 0, 0, 10, 10, 2)
        mixed_m.triangle((20.0, 0.0, 0.0), (25.0, 0.0, 0.0), (22.0, 5.0, 2.0))  # Open unclosed sheet
        mixed_stl = self.root / "mixed.stl"
        mixed_stl.write_bytes(cad.exports.encode_stl_binary(mixed_m))
        mixed_res = self.call_tool("slice_execute", {"stl_path": str(mixed_stl), "filename": "should_not_exist_mixed"})
        self.assertFalse(mixed_res["ok"])
        self.assertEqual(mixed_res["error"]["code"], "open_contour")

        # H12: Real subprocess execution of PrusaSlicer and OrcaSlicer CLI shims verifying profile files & args!
        fake_gcode = "G21\nG90\nM83\n;LAYER:0\nG0 X10 Y10 Z0.2\nG1 X30 Y10 E1.0 F1800\n"
        shim_py = self.root / "slicer_shim.py"
        shim_py.write_text(
            "import json, sys\nfrom pathlib import Path\nargs = sys.argv[1:]\n"
            "if '--load' in args:\n"
            "    ini = Path(args[args.index('--load') + 1]).read_text(encoding='utf-8')\n"
            "    assert 'temperature = 210' in ini and 'layer_height = 0.2000' in ini\n"
            "    Path(args[args.index('--output') + 1]).write_text(" + repr(fake_gcode) + ", encoding='ascii')\n"
            "else:\n"
            "    mp, pp = args[args.index('--load-settings') + 1].split(';')\n"
            "    mj = json.loads(Path(mp).read_text(encoding='utf-8'))\n"
            "    pj = json.loads(Path(pp).read_text(encoding='utf-8'))\n"
            "    fj = json.loads(Path(args[args.index('--load-filaments') + 1]).read_text(encoding='utf-8'))\n"
            "    assert mj['nozzle_diameter'] == ['0.400'] and pj['layer_height'] == '0.2000' and fj['nozzle_temperature'] == ['210']\n"
            "    out_dir = Path(args[args.index('--outputdir') + 1])\n"
            "    (out_dir / 'orca_out.gcode').write_text(" + repr(fake_gcode) + ", encoding='ascii')\n",
            encoding="utf-8",
        )
        for engine_name, exe_name in (
            ("prusaslicer", "prusa-slicer.cmd" if os.name == "nt" else "prusa-slicer"),
            ("orcaslicer", "orca-slicer.cmd" if os.name == "nt" else "orca-slicer"),
        ):
            bin_dir = self.root / "runtime" / engine_name / "bin"
            bin_dir.mkdir(parents=True, exist_ok=True)
            exe_path = bin_dir / exe_name
            if os.name == "nt":
                exe_path.write_text(f'@echo off\r\n"{sys.executable}" "{shim_py}" %*\r\n', encoding="ascii")
            else:
                exe_path.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{shim_py}" "$@"\n', encoding="ascii")
                exe_path.chmod(0o755)
            ext_res = self.call_tool("slice_execute", {
                "cube_mm": [10.0, 10.0, 10.0],
                "slicer_backend": engine_name,
                "nozzle_temp_c": 210,
                "nozzle_diameter_mm": 0.4,
            })
            self.assertTrue(ext_res["ok"], ext_res)
            self.assertEqual(ext_res["slicer_backend"], engine_name)

        # H13 + H14 + M15: Modal motion, N-numbers, G18 XZ arc, sloped neg-Z bed-fit, no-comment layer0 travel
        insp = self.call_tool("gcode_inspect", {
            "gcode_text": (
                "G21\nG90\nM83\n"
                ";LAYER:0\n"
                "N10 G0 X50 Y50 Z0.2 F6000\n"
                "N20 G92 X0 Y0\n"
                "N30 G1 X10 Y0 E1.0 F1200\n"
                "N40 X20 E1.0\n"
                "N50 G3 X20 Y10 I0 J5 E1.5\n"
                "N60 G5 I1 J1 P1 Q1 X22 Y12\n"
            ),
        })
        self.assertTrue(insp["ok"], insp)
        self.assertAlmostEqual(insp["filament_mm"], 3.5, places=4)
        self.assertAlmostEqual(insp["bounds_mm"]["min"][0], 50.0, places=3)
        self.assertAlmostEqual(insp["bounds_mm"]["max"][0], 75.0, places=3)
        self.assertIn("G5", insp["unsupported_commands"])
        self.assertGreaterEqual(insp["layers"][0]["travel_moves"], 1)

        # H13 G18 XZ arc + M15 no-;LAYER: travel tracking
        g18 = self.call_tool("gcode_inspect", {"gcode_text": "G21\nG90\nM83\nG18\nG0 X10 Y0 Z0\nG3 X20 Z0 I5 K0 E1.0\n"})
        self.assertTrue(g18["ok"], g18)
        self.assertAlmostEqual(g18["bounds_mm"]["max"][2], 5.0, places=2)
        self.assertGreaterEqual(g18["layers"][0]["travel_moves"], 1)

        # H14 sloped extrusion starting below bed Z=-2 -> Z=+1 MUST fail fits_bed!
        slope_neg = self.call_tool("gcode_inspect", {"gcode_text": "G21\nG90\nM83\nG0 X0 Y0 Z-2\nG1 X10 Y0 Z1 E1\n"})
        self.assertTrue(slope_neg["ok"], slope_neg)
        self.assertFalse(slope_neg["checks"]["fits_bed"])
        self.assertAlmostEqual(slope_neg["bounds_mm"]["min"][2], -2.0, places=3)
        self.assertGreaterEqual(slope_neg["bounds_mm"]["size"][2], 0.0)

    # --- 15. Codex Review Regressions: Solver, Assemblies, BOM, API, Drawings, Durability ---

    def test_solver_degeneracy_assembly_mates_bom_api_drawings_and_durability(self):
        # H05: Two coincident free points with distance=10 MUST converge!
        s_coinc = self.call_tool("constraint_solve", {
            "entities": [
                {"id": "p1", "type": "point", "x": 0.0, "y": 0.0},
                {"id": "p2", "type": "point", "x": 0.0, "y": 0.0},
            ],
            "constraints": [{"id": "d10", "type": "distance", "entities": ["p1", "p2"], "value": 10.0}],
        })
        self.assertTrue(s_coinc["ok"], s_coinc)
        self.assertTrue(s_coinc["converged"], s_coinc)
        pts = {e["id"]: e for e in s_coinc["entities"]}
        self.assertAlmostEqual(math.hypot(pts["p2"]["x"] - pts["p1"]["x"], pts["p2"]["y"] - pts["p1"]["y"]), 10.0, places=3)

        # H06: Zero-length line cannot satisfy simultaneous parallel + perpendicular!
        s_deg = self.call_tool("constraint_solve", {
            "entities": [
                {"id": "l1", "type": "line", "x1": 0, "y1": 0, "x2": 10, "y2": 0, "fixed": True},
                {"id": "l2", "type": "line", "x1": 5, "y1": 5, "x2": 5, "y2": 5},
            ],
            "constraints": [
                {"id": "c_par", "type": "parallel", "entities": ["l1", "l2"]},
                {"id": "c_perp", "type": "perpendicular", "entities": ["l1", "l2"]},
            ],
        })
        self.assertTrue(s_deg["ok"], s_deg)
        self.assertFalse(s_deg["converged"])

        # H07: Out-of-bounds radius (6000 > 5000) MUST NOT be persisted as converged!
        s_oob = self.call_tool("constraint_solve", {
            "entities": [{"id": "c1", "type": "circle", "cx": 0, "cy": 0, "radius": 10.0}],
            "constraints": [{"id": "r6000", "type": "radius", "entities": ["c1"], "value": 6000.0}],
        })
        self.assertTrue(s_oob["ok"], s_oob)
        self.assertFalse(s_oob["converged"])

        # M08: Updating circle via diameter replaces radius cleanly
        sk_upd = self.call_tool("sketch_manage", {
            "action": "create",
            "name": "Dia Test",
            "entities": [{"id": "c1", "type": "circle", "cx": 0, "cy": 0, "radius": 5.0}],
        })
        self.assertTrue(sk_upd["ok"], sk_upd)
        sk2 = self.call_tool("sketch_manage", {
            "action": "update_entity",
            "sketch_id": sk_upd["sketch_id"],
            "entity_id": "c1",
            "entity": {"type": "circle", "diameter": 20.0},
        })
        self.assertTrue(sk2["ok"], sk2)
        self.assertAlmostEqual(sk2["sketch"]["entities"][0]["radius"], 10.0, places=4)

        # H04 + M03: Missing required action IDs return clean 400 (no KeyError); read-only actions succeed in read_only=True
        bad_sk = self.call_tool("sketch_manage", {"action": "get"})
        self.assertFalse(bad_sk["ok"])
        self.assertEqual(bad_sk["status"], 400)
        bad_asm = self.call_tool("assembly_manage", {"action": "get"})
        self.assertFalse(bad_asm["ok"])
        self.assertEqual(bad_asm["status"], 400)
        ro_ctx = dict(self.context, read_only=True)
        self.assertTrue(self.call_tool("sketch_manage", {"action": "list"}, ro_ctx)["ok"])
        self.assertTrue(self.call_tool("assembly_manage", {"action": "list"}, ro_ctx)["ok"])

        # H09: Featured BOM parity across single part & assembly_part_ids
        p_ring = self.call_tool("part_create", {"template": "spacer_ring", "name": "Featured Ring"})["part"]
        self.assertTrue(self.call_tool("feature_edit", {
            "part_id": p_ring["part_id"],
            "action": "add",
            "feature_id": "boss_top",
            "type": "extrude",
            "depends_on": ["base_0"],
            "params": {"shape": "box", "width_mm": 10.0, "length_mm": 10.0, "depth_mm": 10.0, "origin_mm": [-5.0, -5.0, 6.0]},
        })["ok"])
        single_bom = self.call_tool("bom_estimate", {"part_id": p_ring["part_id"]})
        asm_ids_bom = self.call_tool("bom_estimate", {"assembly_part_ids": [p_ring["part_id"]]})
        self.assertAlmostEqual(single_bom["solid_volume_cm3"], asm_ids_bom["solid_volume_cm3"], places=3)

        # H08: Reverse mate insertion order (B->C before A->B) produces identical non-overlapping Z stack!
        p_box = self.call_tool("part_create", {"template": "enclosure", "params": {"width": 10, "depth": 10, "height": 10, "wall_thickness": 2}})["part"]
        asm_chain = self.call_tool("assembly_manage", {
            "action": "create",
            "name": "3-Stack",
            "components": [
                {"instance_id": "A", "part_id": p_box["part_id"], "position_mm": [0, 0, 0], "fixed": True},
                {"instance_id": "B", "part_id": p_box["part_id"], "position_mm": [0, 0, 0]},
                {"instance_id": "C", "part_id": p_box["part_id"], "position_mm": [0, 0, 0]},
            ],
        })
        aid_c = asm_chain["assembly_id"]
        self.assertTrue(self.call_tool("assembly_manage", {"action": "add_mate", "assembly_id": aid_c, "mate_type": "coincident", "source_instance": "B", "target_instance": "C", "axis": "z"})["ok"])
        m_done = self.call_tool("assembly_manage", {"action": "add_mate", "assembly_id": aid_c, "mate_type": "coincident", "source_instance": "A", "target_instance": "B", "axis": "z"})
        self.assertTrue(m_done["ok"], m_done)
        by_id = {c["instance_id"]: c for c in m_done["components"]}
        self.assertAlmostEqual(by_id["A"]["position_mm"][2], 0.0, places=2)
        self.assertAlmostEqual(by_id["B"]["position_mm"][2], 10.0, places=2)
        self.assertAlmostEqual(by_id["C"]["position_mm"][2], 20.0, places=2)
        self.assertFalse(m_done["interference"]["has_interference"])

        # M11: Diagonal gap 0.8 mm in X and 0.8 mm in Y => Euclidean distance 1.131 mm > 1.0 mm clearance -> NO violation!
        asm_clr = self.call_tool("assembly_manage", {
            "action": "create",
            "name": "Clearance Test",
            "clearance_mm": 1.0,
            "components": [
                {"instance_id": "c1", "part_id": p_box["part_id"], "position_mm": [0, 0, 0], "fixed": True},
                {"instance_id": "c2", "part_id": p_box["part_id"], "position_mm": [10.8, 10.8, 0]},
            ],
        })
        self.assertTrue(asm_clr["ok"], asm_clr)
        self.assertEqual(asm_clr["interference"]["collision_count"], 0)

        # H03: 200-constraint sketch creation MUST succeed cleanly <= 35 KiB (never post-commit 413!)
        sk_200 = self.call_tool("sketch_manage", {
            "action": "create",
            "name": "Heavy 200 Constraints",
            "entities": [{"id": "c1", "type": "circle", "cx": 0, "cy": 0, "radius": 10.0}],
            "constraints": [{"id": f"r{i}", "type": "radius", "entities": ["c1"], "value": 10.0} for i in range(200)],
        })
        self.assertTrue(sk_200["ok"], sk_200)
        self.assertIn("sketch_id", sk_200)

        # H03: 10 overlapping components MUST NOT fail 413 after commit!
        asm_10 = self.call_tool("assembly_manage", {
            "action": "create",
            "name": "Ten Overlapping",
            "components": [{"instance_id": f"k{i}", "part_id": p_box["part_id"], "position_mm": [i * 0.5, 0, 0]} for i in range(10)],
        })
        self.assertTrue(asm_10["ok"], asm_10)
        self.assertGreater(asm_10["interference"]["collision_count"], 10)

        # M12 + M13: First-angle drawing places Right LEFT of Front, DXF keeps +- and scale bar
        dwg = self.call_tool("drawing_export", {
            "part_id": p_ring["part_id"],
            "format": "both",
            "projection": "first_angle",
            "filename": "first_angle_ring",
        })
        self.assertTrue(dwg["ok"], dwg)
        self.assertNotIn("assembly_id", dwg)  # M05: no null field!
        views = dwg["drawing"]["views"]
        self.assertLess(views["right"]["x"], views["front"]["x"])
        self.assertLess(views["top"]["y"], views["front"]["y"])
        dxf_txt = Path(dwg["files"]["dxf"]["path"]).read_text(encoding="ascii")
        self.assertIn("+-0.10 mm", dxf_txt)
        self.assertIn("SCALE BAR:", dxf_txt)

        # M06: Stream writer that writes 4 MiB then seeks back to patch 4-byte header still triggers fsync + fadvise!
        events = []
        target_seek = self.root / "seek_4mib.bin"

        def write_and_patch(fh):
            fh.write(b"\x00" * durable_io.LARGE_FILE_THRESHOLD_BYTES)
            fh.seek(0)
            fh.write(b"HDR1")

        with patch.object(durable_io.os, "fsync", side_effect=lambda fd: events.append("fsync")), \
             patch.object(durable_io.os, "posix_fadvise", side_effect=lambda fd, off, length, adv: events.append("fadvise"), create=True), \
             patch.object(durable_io.os, "POSIX_FADV_DONTNEED", 4, create=True):
            nbytes = durable_io.atomic_write_stream(target_seek, write_and_patch)
        self.assertEqual(nbytes, durable_io.LARGE_FILE_THRESHOLD_BYTES)
        self.assertEqual(events, ["fsync", "fadvise"])

        # M01: Pre-existing 0-byte host DB file is detected as existing (never alters journal_mode)
        zero_db = self.root / "zero_host.sqlite3"
        zero_db.write_bytes(b"")
        self.assertTrue(cad.storage.host_state.is_existing_sqlite_db(zero_db))


if __name__ == "__main__":
    unittest.main()
