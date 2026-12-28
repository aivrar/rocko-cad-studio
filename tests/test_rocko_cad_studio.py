"""Standard-library contract and workflow tests for Rocko CAD Studio."""

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import warnings

APP = Path(__file__).resolve().parents[1]
SRC = APP / "src"
sys.path.insert(0, str(SRC))
spec = importlib.util.spec_from_file_location("rocko_cad_studio_main", SRC / "main.py")
cad = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cad)


class CadStudioTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.context = {"data_dir": self.temp.name, "workspace_root": self.temp.name}

    def call_tool(self, tool, arguments=None, context=None):
        result = cad.invoke(tool, {} if arguments is None else arguments,
                            self.context if context is None else context)
        self.assertIsInstance(result, dict)
        self.assertIn("ok", result)
        self.assertLess(len(json.dumps(result, ensure_ascii=False).encode("utf-8")), 36_000)
        return result

    def create(self, template="spacer_ring", **kwargs):
        result = self.call_tool("part_create", {"template": template, **kwargs})
        self.assertTrue(result["ok"], result)
        return result["part"]

    def test_manifest_and_tool_contract(self):
        manifest = json.loads((APP / "rocko-app.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["app_id"], "rocko-cad-studio")
        self.assertEqual(manifest["tier"], 2)
        self.assertTrue(manifest["isolate_from_shared"])
        self.assertEqual(manifest["uses_rocko_components"], [])
        self.assertEqual(manifest["python"]["requirements"], [])
        self.assertFalse(manifest["python"]["allow_source_builds"])
        names = {tool["name"] for tool in manifest["tools"]}
        self.assertEqual(names, set(cad.TOOLS))
        self.assertEqual(len(names), 11)
        self.assertEqual(manifest["version"], "0.2.2")
        unsupported = {"minLength", "maxLength", "minItems", "maxItems", "pattern"}

        def inspect_schema(value, *, allow_open=False, depth=0):
            if isinstance(value, dict):
                if value.get("type") == "object" and "properties" in value:
                    if allow_open and depth > 0:
                        self.assertIsInstance(value.get("additionalProperties"), bool, value)
                    else:
                        self.assertIs(value.get("additionalProperties"), False, value)
                self.assertFalse(unsupported.intersection(value))
                for child in (value.get("properties") or {}).values():
                    inspect_schema(child, allow_open=allow_open, depth=depth + 1)
                if "items" in value:
                    inspect_schema(value["items"], allow_open=allow_open, depth=depth + 1)

        for tool in manifest["tools"]:
            inspect_schema(tool["input_schema"], allow_open=False, depth=0)
            inspect_schema(tool["output_schema"], allow_open=True, depth=0)

    def test_templates_create_get_and_list(self):
        listed = self.call_tool("part_list")
        self.assertTrue(listed["ok"], listed)
        self.assertEqual({row["template"] for row in listed["templates"]},
                         {"planetary_flange", "enclosure", "l_bracket", "mounting_plate", "spacer_ring"})
        part = self.create(params={"outer_diameter": 24, "inner_diameter": 8, "height": 5})
        self.assertEqual(part["revision"], 1)
        self.assertEqual(part["template"], "spacer_ring")
        loaded = self.call_tool("part_get", {"part_id": part["part_id"]})
        self.assertTrue(loaded["ok"], loaded)
        self.assertEqual(loaded["part"]["revision"], 1)
        self.assertTrue(loaded["part"]["feature_tree"])
        self.assertTrue(loaded["part"]["mesh_stats"]["face_count"] > 0)
        self.assertTrue(any(row["part_id"] == part["part_id"] for row in
                            self.call_tool("part_list")["parts"]))

    def test_template_parameters_and_invalid_inputs(self):
        for template in ("planetary_flange", "enclosure", "l_bracket", "mounting_plate", "spacer_ring"):
            with self.subTest(template=template):
                self.assertTrue(self.call_tool("part_create", {"template": template})["ok"])
        for arguments in ({}, {"template": "unknown"}, {"template": "spacer_ring", "extra": 1},
                          {"template": "spacer_ring", "params": {"width": -1}},
                          {"template": "spacer_ring", "params": {"unknown": 3}},
                          {"template": "planetary_flange", "params": {"flange_diameter": 60, "outer_diameter": 66}},
                          {"template": "planetary_flange", "params": {"fin_count": 30}},
                          {"template": "planetary_flange", "params": {"bolt_holes": 2}}):
            result = self.call_tool("part_create", arguments)
            self.assertFalse(result["ok"], result)
            self.assertIsInstance(result["status"], int)
            self.assertIn("error", result)

    def test_revision_updates_and_conflicts(self):
        part = self.create()
        updated = self.call_tool("param_update", {"part_id": part["part_id"],
            "params": {"height": 7}, "expected_revision": 1})
        self.assertTrue(updated["ok"], updated)
        self.assertEqual(updated["revision"], 2)
        conflict = self.call_tool("param_update", {"part_id": part["part_id"],
            "params": {"height": 9}, "expected_revision": 1})
        self.assertFalse(conflict["ok"])
        self.assertEqual(conflict["status"], 409)
        self.assertEqual(conflict["error"]["current_revision"], 2)

    def test_script_save_hash_lock_and_ast_rejection(self):
        part = self.create()
        source = "import cadquery as cq\nresult = cq.Workplane('XY').box(2, 3, 4)\n"
        saved = self.call_tool("script_save", {"part_id": part["part_id"], "script": source,
            "expected_sha256": part["script_sha256"], "expected_revision": 1})
        self.assertTrue(saved["ok"], saved)
        expected = hashlib.sha256(source.encode()).hexdigest()
        self.assertEqual(saved["script_sha256"], expected)
        self.assertEqual(saved["revision"], 2)
        stale = self.call_tool("script_save", {"part_id": part["part_id"], "script": source,
            "expected_sha256": part["script_sha256"], "expected_revision": 1})
        self.assertEqual(stale["status"], 409)
        unsafe = self.call_tool("script_save", {"part_id": part["part_id"],
            "script": "import os\nos.system('whoami')\n",
            "expected_sha256": expected, "expected_revision": 2})
        self.assertFalse(unsafe["ok"])
        self.assertNotEqual(unsafe["error"]["code"], "database_error")

    def test_mesh_and_printability(self):
        part = self.create("mounting_plate")
        result = self.call_tool("mesh_evaluate", {"part_id": part["part_id"]})
        self.assertTrue(result["ok"], result)
        stats = result["mesh_stats"]
        self.assertGreater(stats["face_count"], 0)
        self.assertGreater(stats["volume_cm3"], 0)
        self.assertIn("bounding_box_mm", stats)
        printable = self.call_tool("printability_check", {"part_id": part["part_id"]})
        self.assertTrue(printable["ok"], printable)
        self.assertIn("bed_fit", printable["checks"])
        self.assertGreaterEqual(printable["estimated_pla_grams"], 0)
        bad_bed = self.call_tool("printability_check", {"part_id": part["part_id"], "bed_mm": [1, 1, 1]})
        self.assertTrue(bad_bed["ok"], bad_bed)
        self.assertFalse(bad_bed["fits_bed"])

    def test_planetary_flange_mechanical_assembly(self):
        part = self.create("planetary_flange", name="CNC Servo Gearbox Housing")
        stats = part["mesh_stats"]
        self.assertTrue(stats["watertight"])
        self.assertGreaterEqual(stats["triangle_count"], 1500)
        self.assertLessEqual(stats["triangle_count"], 4500)
        self.assertEqual(stats["overhang_face_count"], 0)
        self.assertEqual(tuple(round(v, 3) for v in stats["bounding_box_mm"]["size"]), (96.0, 96.0, 54.0))
        # Verify Euler characteristic for genus 1 + bolt_holes (1 bearing bore + 6 countersunk bolts)
        v_cnt = stats["vertex_count"]
        f_cnt = stats["face_count"]
        self.assertEqual(v_cnt - (f_cnt * 3 // 2) + f_cnt, 2 - 2 * (1 + part["params"]["bolt_holes"]))

        evaluated = self.call_tool("mesh_evaluate", {"part_id": part["part_id"]})
        self.assertTrue(evaluated["ok"], evaluated)
        self.assertTrue(evaluated["watertight"])
        self.assertEqual(evaluated["triangle_count"], f_cnt)

        printable = self.call_tool("printability_check", {"part_id": part["part_id"]})
        self.assertTrue(printable["ok"], printable)
        self.assertTrue(printable["printable"])
        self.assertTrue(printable["watertight"])
        self.assertTrue(printable["fits_bed"])
        self.assertGreaterEqual(printable["min_wall_mm"], 1.2)
        self.assertFalse(printable["overhang_risk"])

        # Starter CadQuery script must pass AST safety check and save cleanly
        saved = self.call_tool("script_save", {
            "part_id": part["part_id"],
            "script": part["script"] + "\n# Verified CNC flange script\n",
            "expected_sha256": part["script_sha256"],
            "expected_revision": 1,
        })
        self.assertTrue(saved["ok"], saved)

        # Parametric update changes geometry while remaining watertight
        updated = self.call_tool("param_update", {
            "part_id": part["part_id"],
            "params": {"fin_count": 12, "bolt_holes": 8, "flange_diameter": 104, "height": 58},
            "expected_revision": saved["revision"],
        })
        self.assertTrue(updated["ok"], updated)
        upd_stats = updated["part"]["mesh_stats"]
        self.assertTrue(upd_stats["watertight"])
        self.assertEqual(upd_stats["overhang_face_count"], 0)
        self.assertEqual(tuple(round(v, 3) for v in upd_stats["bounding_box_mm"]["size"]), (104.0, 104.0, 58.0))

        # STL and OBJ exports succeed with verified SHA-256
        exported = self.call_tool("export_mesh", {
            "part_id": part["part_id"],
            "format": "stl",
            "output_dir": self.temp.name,
            "filename": "gearbox_housing",
        })
        self.assertTrue(exported["ok"], exported)
        stl_bytes = Path(exported["path"]).read_bytes()
        self.assertEqual(exported["sha256"], hashlib.sha256(stl_bytes).hexdigest())
        self.assertEqual(struct.unpack("<I", stl_bytes[80:84])[0], upd_stats["triangle_count"])

    def test_export_formats_receipts_and_containment(self):
        part = self.create()
        receipts = {}
        for format_name, suffix in (("stl", ".stl"), ("obj", ".obj")):
            result = self.call_tool("export_mesh", {"part_id": part["part_id"],
                "format": format_name, "output_dir": self.temp.name, "filename": format_name})
            self.assertTrue(result["ok"], result)
            path = Path(result["path"])
            self.assertEqual(path.suffix, suffix)
            data = path.read_bytes()
            self.assertEqual(result["sha256"], hashlib.sha256(data).hexdigest())
            receipts[format_name] = data
        self.assertEqual(len(receipts["stl"]), 84 + struct.unpack("<I", receipts["stl"][80:84])[0] * 50)
        self.assertIn(b"v ", receipts["obj"])
        denied = self.call_tool("export_mesh", {"part_id": part["part_id"],
            "format": "obj", "output_dir": str(Path(self.temp.name) / ".." / "escape")})
        self.assertFalse(denied["ok"])
        self.assertEqual(denied["status"], 403)

    def test_read_only_guard_and_unknown_tool(self):
        part = self.create()
        readonly = {"read_only": True, "data_dir": self.temp.name}
        for tool, arguments in (("part_create", {"template": "spacer_ring"}),
            ("param_update", {"part_id": part["part_id"], "params": {"height": 4}}),
            ("script_save", {"part_id": part["part_id"], "script": part["script"],
                "expected_sha256": part["script_sha256"]}),
            ("export_mesh", {"part_id": part["part_id"], "output_dir": self.temp.name})):
            with self.subTest(tool=tool):
                result = self.call_tool(tool, arguments, readonly)
                self.assertFalse(result["ok"])
                self.assertEqual(result["status"], 403)
        self.assertEqual(self.call_tool("not_a_tool")["status"], 404)

    def test_runtime_preflight_and_isolated_database(self):
        status = self.call_tool("runtime_status")
        self.assertTrue(status["ok"], status)
        self.assertEqual(Path(status["db_path"]).name, "cad_studio.sqlite3")
        self.assertNotEqual(Path(status["db_path"]).name, "app.sqlite3")
        self.assertEqual(status["units"], "mm")
        self.assertTrue(self.call_tool("preflight")["ok"])
        self.assertFalse((Path(self.temp.name) / "cad_studio.sqlite3").exists())
        part = self.create()
        self.assertTrue((Path(self.temp.name) / "cad_studio.sqlite3").exists())
        self.assertFalse((Path(self.temp.name) / "app.sqlite3").exists())

    def test_openscad_detection(self):
        for binary in (None, "/local/bin/openscad"):
            with patch.object(cad.shutil, "which", side_effect=lambda name: binary if name == "openscad" else None):
                status = self.call_tool("runtime_status")
            self.assertEqual(status["backends"]["openscad"], bool(binary))
            self.assertTrue(status["openscad"]["opt_in_required"])
            self.assertEqual(status["openscad"]["license"], "GPL-2.0-or-later + CGAL — user-installed external CLI")

    def test_openscad_plans(self):
        for template in cad.TEMPLATE_NAMES:
            part = self.create(template)
            for fmt in ("3mf", "stl"):
                args = dict(part_id=part["part_id"], format=fmt, expected_revision=1)
                plan = self.call_tool("openscad_plan", args)
                self.assertTrue(plan["ok"], plan)
                path = Path(plan["path"])
                self.assertEqual(path.suffix, ".scad")
                self.assertEqual(plan["command"], ["openscad", "-o", str(path.with_suffix("." + fmt)), str(path)])
                self.assertFalse(path.with_suffix("." + fmt).exists())
                self.assertEqual(plan["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
                for key in part["params"]:
                    self.assertIn(key + " = ", path.read_text())
                self.assertEqual(plan, self.call_tool("openscad_plan", args))

    def test_openscad_plan_guards(self):
        args = dict(part_id=self.create()["part_id"], filename="demo", output_dir=self.temp.name)
        self.assertFalse(self.call_tool("openscad_plan", args, dict(self.context, read_only=True))["ok"])
        for changes in (dict(filename="../demo"), dict(output_dir="../outside"), dict(format="svg"),
                        dict(expected_revision=2)):
            self.assertFalse(self.call_tool("openscad_plan", dict(args, **changes))["ok"])
        target = Path(self.temp.name) / "demo.stl"
        target.symlink_to("/outside")
        self.assertFalse(self.call_tool("openscad_plan", args)["ok"])
        self.assertFalse(target.with_suffix(".scad").exists())

    def test_sqlite_connections_are_closed_without_resource_warnings(self):
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", ResourceWarning)
            part = self.create("enclosure")
            self.call_tool("part_get", {"part_id": part["part_id"]})
            self.call_tool("param_update", {"part_id": part["part_id"], "params": {"height": 35}})
            self.call_tool("runtime_status")
            import gc
            gc.collect()
        self.assertEqual([str(item.message) for item in caught
                          if issubclass(item.category, ResourceWarning)], [])

    def test_source_and_ui_host_contracts(self):
        source = (SRC / "main.py").read_text(encoding="utf-8")
        self.assertIn("def invoke(tool: str, arguments: dict, context: dict | None = None) -> dict:", source)
        bridge = (APP / "ui" / "bridge.js").read_text(encoding="utf-8")
        app_js = (APP / "ui" / "app.js").read_text(encoding="utf-8")
        self.assertIn("arguments", bridge)
        self.assertNotIn("innerHTML", bridge)
        self.assertNotIn("new Function", bridge)
        self.assertNotIn("eval(", bridge)
        self.assertNotIn("fetch(", bridge)
        self.assertIn(".filter(Boolean)", app_js)
        self.assertIn("replaceChildren", app_js)
        for path in (APP / "ui").iterdir():
            if path.is_file() and path.suffix == ".js":
                text = path.read_text(encoding="utf-8")
                self.assertNotIn("innerHTML", text)
                self.assertNotIn("eval(", text)
                self.assertNotIn("new Function", text)
                self.assertNotIn("fetch(", text)
                self.assertNotRegex(text, r"https?://")


if __name__ == "__main__":
    unittest.main()
