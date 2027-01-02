"""Standard-library contract and workflow tests for Rocko CAD Studio."""

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import stat
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import warnings
import zipfile

APP = Path(__file__).resolve().parents[1]
SRC = APP / "src"
sys.path.insert(0, str(SRC))
spec = importlib.util.spec_from_file_location("rocko_cad_studio_main", SRC / "main.py")
cad = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cad)
import backends as cad_backends  # noqa: E402
import exports as cad_exports  # noqa: E402
import storage as cad_storage  # noqa: E402


def _can_create_symlink(base_dir):
    if os.name != "nt":
        return True
    probe_target = Path(base_dir) / ".sym_probe_target"
    probe_link = Path(base_dir) / ".sym_probe_link"
    try:
        probe_target.write_text("ok", encoding="utf-8")
        probe_link.symlink_to(probe_target)
        return True
    except OSError:
        return False
    finally:
        for p in (probe_link, probe_target):
            try:
                p.unlink()
            except OSError:
                pass


class CadStudioTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._cleanup_temp)
        self.context = {"data_dir": self.temp.name, "workspace_root": self.temp.name}

    def _cleanup_temp(self):
        for attempt in range(6):
            try:
                self.temp.cleanup()
                return
            except PermissionError:
                if attempt == 5:
                    raise
                time.sleep(0.08 * (attempt + 1))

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
        self.assertEqual(len(names), 23)
        self.assertEqual(manifest["version"], "0.5.0")
        self.assertEqual(cad.VERSION, "0.5.0")
        tools_by_name = {tool["name"]: tool for tool in manifest["tools"]}
        self.assertIn("data.write", tools_by_name["export_mesh"]["permissions"])
        self.assertIn("data.write", tools_by_name["openscad_plan"]["permissions"])
        unsupported = {"minLength", "maxLength", "minItems", "maxItems", "pattern"}

        def inspect_schema(value, *, allow_open=False, depth=0):
            if isinstance(value, dict):
                if value.get("type") == "object" and "properties" in value:
                    self.assertLessEqual(len(value["properties"]), 32, value)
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
        self.assertFalse((Path(self.temp.name) / "app.sqlite3").exists())
        self.create()
        self.assertTrue((Path(self.temp.name) / "cad_studio.sqlite3").exists())
        self.assertTrue((Path(self.temp.name) / "app.sqlite3").exists())

    def test_openscad_detection(self):
        fake_bin = str(Path(self.temp.name) / "bin" / ("openscad.exe" if os.name == "nt" else "openscad"))
        for binary in (None, fake_bin):
            with patch.object(cad.shutil, "which", side_effect=lambda name, b=binary: b if name == "openscad" else None):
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
        if _can_create_symlink(self.temp.name):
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
            if path.is_file() and path.suffix in (".js", ".html", ".css"):
                text = path.read_text(encoding="utf-8")
                self.assertNotIn("innerHTML", text)
                self.assertNotIn("eval(", text)
                self.assertNotIn("new Function", text)
                self.assertNotIn("fetch(", text)
                self.assertNotRegex(text, r"https?://")
        html = (APP / "ui" / "index.html").read_text(encoding="utf-8")
        self.assertIn("CAD Engines (1-Click Install &amp; Render)", html)
        self.assertIn('id="engine-accept-license"', html)
        self.assertIn('id="btn-openscad-render"', html)
        self.assertIn('id="btn-cadquery-execute"', html)
        self.assertIn("backend_install", app_js)
        self.assertIn("backend_remove", app_js)
        self.assertIn("openscad_render", app_js)
        self.assertIn("cadquery_execute", app_js)

    def test_backend_install_requires_license_and_blocks_read_only(self):
        expected = {
            "cadquery": ("https://github.com/CadQuery/cadquery", "Apache-2.0"),
            "openscad": ("https://github.com/openscad/openscad", "GPL-2.0-or-later"),
            "freecad": ("https://github.com/FreeCAD/FreeCAD", "LGPL-2.1"),
        }
        for backend, (repo_url, lic) in expected.items():
            for args in ({"backend": backend}, {"backend": backend, "accept_license": False}):
                with self.subTest(backend=backend, args=args):
                    res = self.call_tool("backend_install", args)
                    self.assertFalse(res["ok"])
                    self.assertEqual(res["status"], 400)
                    self.assertEqual(res["error"]["code"], "license_required")
                    self.assertEqual(res["error"]["repository_url"], repo_url)
                    self.assertEqual(res["error"]["license"], lic)

        part = self.create()
        readonly = {"read_only": True, "data_dir": self.temp.name}
        for tool, args in (
            ("backend_install", {"backend": "openscad", "accept_license": True}),
            ("backend_remove", {"backend": "openscad"}),
            ("openscad_render", {"part_id": part["part_id"], "output_format": "stl"}),
            ("cadquery_execute", {"part_id": part["part_id"], "output_format": "stl"}),
        ):
            with self.subTest(readonly_tool=tool):
                res = self.call_tool(tool, args, readonly)
                self.assertFalse(res["ok"])
                self.assertEqual(res["status"], 403)

    def test_backend_path_containment_rejects_c_drive_traversal_and_symlinks(self):
        for bad_dir in ("C:\\temp\\cad", "c:/cad", "/mnt/c/Users/test", f"{self.temp.name}/../escape"):
            ctx = {"data_dir": bad_dir, "workspace_root": self.temp.name}
            res = self.call_tool("backend_install", {"backend": "openscad", "accept_license": True}, ctx)
            self.assertFalse(res["ok"], bad_dir)
            self.assertEqual(res["status"], 403)
            rem = self.call_tool("backend_remove", {"backend": "openscad"}, ctx)
            self.assertFalse(rem["ok"], bad_dir)
            self.assertEqual(rem["status"], 403)

        if _can_create_symlink(self.temp.name):
            runtime_dir = Path(self.temp.name) / "runtime"
            runtime_dir.mkdir()
            escaped = Path(self.temp.name) / "outside_target"
            escaped.mkdir()
            (runtime_dir / "openscad").symlink_to(escaped)
            for tool, args in (
                ("backend_install", {"backend": "openscad", "accept_license": True}),
                ("backend_remove", {"backend": "openscad"}),
                ("runtime_status", {}),
            ):
                res = self.call_tool(tool, args)
                self.assertFalse(res["ok"], tool)
                self.assertEqual(res["status"], 403)
                self.assertEqual(res["error"]["code"], "path_forbidden")

    def test_cadquery_install_isolated_venv_fallback_and_remove(self):
        seen_envs = []

        def fake_run(cmd, **kwargs):
            seen_envs.append((cmd, kwargs.get("env", {})))
            if "-m" in cmd and "venv" in cmd:
                venv_path = Path(cmd[-1])
                py = venv_path / "bin" / "python"
                py.parent.mkdir(parents=True, exist_ok=True)
                py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
                os.chmod(py, 0o755)
                (venv_path / "pyvenv.cfg").write_text("home = /usr/bin\n", encoding="utf-8")
                return subprocess.CompletedProcess(cmd, 0, "", "")
            if "-m" in cmd and "pip" in cmd:
                return subprocess.CompletedProcess(cmd, 0, "Successfully installed cadquery", "")
            if "-c" in cmd:
                return subprocess.CompletedProcess(cmd, 0, json.dumps({"versions": {"cadquery": "2.5.2"}}), "")
            raise AssertionError(f"Unexpected cmd: {cmd}")

        with patch.object(cad_backends.subprocess, "run", side_effect=fake_run):
            res = self.call_tool("backend_install", {"backend": "cadquery", "accept_license": True})

        self.assertTrue(res["ok"], res)
        self.assertTrue(res["verified"])
        self.assertFalse(res["fallback_used"])
        self.assertEqual(res["license"], "Apache-2.0")
        self.assertEqual(res["version"], "2.5.2")
        self.assertEqual(res["packages"], ["cadquery"])
        receipt_path = Path(self.temp.name) / "runtime" / "cadquery" / "install.json"
        self.assertTrue(receipt_path.is_file())
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        self.assertTrue(receipt["license_accepted"])
        self.assertEqual(receipt["version"], "2.5.2")

        tmp_root = str(Path(self.temp.name) / "runtime" / ".tmp")
        for _cmd, env in seen_envs:
            self.assertEqual(env["TMPDIR"], tmp_root)
            self.assertEqual(env["TEMP"], tmp_root)
            self.assertEqual(env["TMP"], tmp_root)
            self.assertTrue(env["PIP_CACHE_DIR"].startswith(tmp_root))

        status = self.call_tool("runtime_status")
        self.assertTrue(status["ok"], status)
        self.assertTrue(status["backends"]["cadquery"])
        self.assertTrue(status["engines"]["cadquery"]["ready"])
        self.assertEqual(status["engines"]["cadquery"]["license"], "Apache-2.0")
        self.assertEqual(status["engines"]["cadquery"]["version"], "2.5.2")

        removed = self.call_tool("backend_remove", {"backend": "cadquery"})
        self.assertTrue(removed["ok"], removed)
        self.assertTrue(removed["removed"])
        self.assertFalse((Path(self.temp.name) / "runtime" / "cadquery").exists())

        # Now verify fallback to trimesh + manifold3d when cadquery wheel fails
        def fake_run_fallback(cmd, **kwargs):
            if "-m" in cmd and "venv" in cmd:
                venv_path = Path(cmd[-1])
                py = venv_path / "bin" / "python"
                py.parent.mkdir(parents=True, exist_ok=True)
                py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
                os.chmod(py, 0o755)
                (venv_path / "pyvenv.cfg").write_text("home = /usr/bin\n", encoding="utf-8")
                return subprocess.CompletedProcess(cmd, 0, "", "")
            if "-m" in cmd and "pip" in cmd:
                if "cadquery" in cmd:
                    return subprocess.CompletedProcess(cmd, 1, "", "No matching distribution found for cadquery")
                return subprocess.CompletedProcess(cmd, 0, "Installed trimesh manifold3d", "")
            if "-c" in cmd:
                return subprocess.CompletedProcess(
                    cmd, 0, json.dumps({"versions": {"trimesh": "4.6.0", "manifold3d": "3.0.1"}}), ""
                )
            raise AssertionError(f"Unexpected cmd: {cmd}")

        with patch.object(cad_backends.subprocess, "run", side_effect=fake_run_fallback):
            fb = self.call_tool("backend_install", {"backend": "cadquery", "accept_license": True})
        self.assertTrue(fb["ok"], fb)
        self.assertTrue(fb["fallback_used"])
        self.assertEqual(fb["packages"], ["trimesh", "manifold3d"])
        st2 = self.call_tool("runtime_status")
        self.assertTrue(st2["backends"]["trimesh"])
        self.assertTrue(st2["backends"]["manifold3d"])
        self.assertTrue(st2["engines"]["cadquery"]["ready"])

    def _fake_appimage_bytes(self, inner_rel_path, version_output):
        script = (
            "#!/bin/sh\n"
            'if [ "$1" = "--appimage-extract" ]; then\n'
            f'  mkdir -p "squashfs-root/{Path(inner_rel_path).parent.as_posix()}"\n'
            f'  cat > "squashfs-root/{inner_rel_path}" <<\'EOF\'\n'
            "#!/bin/sh\n"
            f'echo "{version_output}"\n'
            "EOF\n"
            f'  chmod 755 "squashfs-root/{inner_rel_path}"\n'
            "  exit 0\n"
            "fi\n"
            'echo "dlopen(): error loading libfuse.so.2 - AppImages require FUSE to run" >&2\n'
            "exit 127\n"
        )
        return script.encode("utf-8")

    def _write_fake_appimage(self, path, inner_rel_path, version_output):
        data = self._fake_appimage_bytes(inner_rel_path, version_output)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        os.chmod(path, 0o755)
        return len(data), hashlib.sha256(data).hexdigest()

    @unittest.skipIf(os.name == "nt", "AppImage shell execution requires POSIX/WSL")
    def test_openscad_install_appimage_extract_and_which_detection(self):
        expected_sha = hashlib.sha256(
            self._fake_appimage_bytes("usr/bin/openscad", "OpenSCAD version 2025.01")
        ).hexdigest()
        fake_releases = [{
            "draft": False,
            "prerelease": False,
            "tag_name": "openscad-2025.01",
            "assets": [
                {
                    "name": "OpenSCAD-2025.01-x86_64.AppImage.zsync",
                    "browser_download_url": "https://github.com/openscad/openscad/releases/download/v1/OpenSCAD.AppImage.zsync",
                },
                {
                    "name": "OpenSCAD-2025.01-x86_64.AppImage",
                    "browser_download_url": "https://github.com/openscad/openscad/releases/download/v1/OpenSCAD-2025.01-x86_64.AppImage",
                    "digest": f"sha256:{expected_sha}",
                },
            ],
        }]

        def fake_download(url, dest_path, tmp_root, **kwargs):
            return self._write_fake_appimage(dest_path, "usr/bin/openscad", "OpenSCAD version 2025.01")

        with patch.object(cad.shutil, "which", return_value=None), \
             patch.object(cad_backends, "_fetch_json", return_value=fake_releases), \
             patch.object(cad_backends, "_download_file", side_effect=fake_download):
            res = self.call_tool("backend_install", {"backend": "openscad", "accept_license": True})

        self.assertTrue(res["ok"], res)
        self.assertTrue(res["sha256_verified"])
        self.assertEqual(res["source"], "appimage_extracted")
        self.assertEqual(res["version"], "OpenSCAD version 2025.01")
        self.assertEqual(res["license"], "GPL-2.0-or-later")
        bin_link = Path(self.temp.name) / "runtime" / "openscad" / "bin" / "openscad"
        self.assertTrue(bin_link.exists())
        self.assertEqual(stat.S_IMODE(bin_link.resolve().stat().st_mode) & 0o755, 0o755)
        self.assertTrue((Path(self.temp.name) / "runtime" / "openscad" / "install.json").is_file())

        with patch.object(cad.shutil, "which", return_value=None):
            status = self.call_tool("runtime_status")
        self.assertTrue(status["backends"]["openscad"])
        self.assertTrue(status["engines"]["openscad"]["ready"])
        self.assertEqual(status["engines"]["openscad"]["path"], str(bin_link))
        self.assertEqual(status["engines"]["openscad"]["version"], "OpenSCAD version 2025.01")
        self.assertEqual(status["engines"]["openscad"]["license"], "GPL-2.0-or-later")

        removed = self.call_tool("backend_remove", {"backend": "openscad"})
        self.assertTrue(removed["ok"] and removed["removed"])
        with patch.object(cad.shutil, "which", return_value=None):
            status_after = self.call_tool("runtime_status")
        self.assertFalse(status_after["engines"]["openscad"]["ready"])

        # Also test system PATH detection shortcut for openscad
        sys_bin = Path(self.temp.name) / "sysbin" / "openscad"
        sys_bin.parent.mkdir(parents=True, exist_ok=True)
        sys_bin.write_text("#!/bin/sh\necho 'OpenSCAD version 2024.09'\n", encoding="utf-8")
        os.chmod(sys_bin, 0o755)
        with patch.object(cad.shutil, "which", side_effect=lambda n: str(sys_bin) if n == "openscad" else None):
            res_sys = self.call_tool("backend_install", {"backend": "openscad", "accept_license": True})
        self.assertTrue(res_sys["ok"], res_sys)
        self.assertEqual(res_sys["source"], "system_path")
        self.assertEqual(res_sys["path"], str(sys_bin))
        self.assertEqual(res_sys["version"], "OpenSCAD version 2024.09")

    @unittest.skipIf(os.name == "nt", "AppImage shell execution requires POSIX/WSL")
    def test_freecad_install_github_latest_appimage_extract_and_limits(self):
        self.assertGreaterEqual(cad_backends.MAX_DOWNLOAD_BYTES, 2 * 1024 * 1024 * 1024)
        self.assertGreaterEqual(cad_backends.MAX_EXTRACT_BYTES, 4 * 1024 * 1024 * 1024)

        expected_sha = hashlib.sha256(
            self._fake_appimage_bytes("usr/bin/freecadcmd", "FreeCAD 26.3 Revision: 40000")
        ).hexdigest()
        release_payload = {
            "tag_name": "26.3",
            "assets": [
                {
                    "name": "FreeCAD_26.3-Linux-x86_64.AppImage.zsync",
                    "browser_download_url": "https://github.com/FreeCAD/FreeCAD/releases/download/26.3/FreeCAD_26.3-Linux-x86_64.AppImage.zsync",
                },
                {
                    "name": "FreeCAD_26.3-Linux-aarch64.AppImage",
                    "browser_download_url": "https://github.com/FreeCAD/FreeCAD/releases/download/26.3/FreeCAD_26.3-Linux-aarch64.AppImage",
                },
                {
                    "name": "FreeCAD_26.3-Linux-x86_64.AppImage",
                    "browser_download_url": "https://github.com/FreeCAD/FreeCAD/releases/download/26.3/FreeCAD_26.3-Linux-x86_64.AppImage",
                    "digest": f"sha256:{expected_sha}",
                },
            ],
        }
        chosen_name, chosen_url, tag = cad_backends.select_freecad_asset(release_payload)
        self.assertEqual(chosen_name, "FreeCAD_26.3-Linux-x86_64.AppImage")
        self.assertTrue(chosen_url.endswith("FreeCAD_26.3-Linux-x86_64.AppImage"))
        self.assertEqual(tag, "26.3")

        def fake_download(url, dest_path, tmp_root, **kwargs):
            return self._write_fake_appimage(dest_path, "usr/bin/freecadcmd", "FreeCAD 26.3 Revision: 40000")

        with patch.object(cad.shutil, "which", return_value=None), \
             patch.object(cad_backends, "_fetch_json", return_value=release_payload), \
             patch.object(cad_backends, "_download_file", side_effect=fake_download):
            res = self.call_tool("backend_install", {"backend": "freecad", "accept_license": True})

        self.assertTrue(res["ok"], res)
        self.assertTrue(res["sha256_verified"])
        self.assertEqual(res["source"], "appimage_extracted")
        self.assertEqual(res["license"], "LGPL-2.1")
        self.assertEqual(res["repository"], "FreeCAD/FreeCAD")
        self.assertIn("FreeCAD 26.3", res["version"])
        bin_fc = Path(self.temp.name) / "runtime" / "freecad" / "bin" / "freecadcmd"
        self.assertTrue(bin_fc.exists())
        self.assertTrue((Path(self.temp.name) / "runtime" / "freecad" / "install.json").is_file())

        with patch.object(cad.shutil, "which", return_value=None):
            status = self.call_tool("runtime_status")
        self.assertTrue(status["backends"]["freecad"])
        self.assertTrue(status["backends"]["freecadcmd"])
        self.assertTrue(status["engines"]["freecad"]["ready"])
        self.assertEqual(status["engines"]["freecad"]["license"], "LGPL-2.1")
        self.assertEqual(status["engines"]["freecad"]["path"], str(bin_fc))

        removed = self.call_tool("backend_remove", {"backend": "freecad"})
        self.assertTrue(removed["ok"] and removed["removed"])

    @unittest.skipIf(os.name == "nt", "POSIX fake openscad shell wrapper requires POSIX/WSL")
    def test_openscad_render_live_execution_and_errors(self):
        part = self.create("spacer_ring")
        with patch.object(cad.shutil, "which", return_value=None):
            missing = self.call_tool("openscad_render", {"part_id": part["part_id"], "output_format": "stl"})
        self.assertFalse(missing["ok"])
        self.assertEqual(missing["status"], 503)
        self.assertEqual(missing["error"]["code"], "backend_unavailable")

        # Install a real fake openscad CLI inside data/runtime/openscad/bin/openscad
        fake_openscad = Path(self.temp.name) / "runtime" / "openscad" / "bin" / "openscad"
        fake_openscad.parent.mkdir(parents=True, exist_ok=True)
        fake_openscad.write_text(
            "#!/bin/sh\n"
            'if [ "$1" = "-o" ]; then\n'
            '  OUT="$2"\n'
            '  IN="$3"\n'
            '  if [ ! -f "$IN" ]; then echo "missing scad" >&2; exit 2; fi\n'
            '  printf "RENDERED:%s\\n" "$(head -n 1 "$IN")" > "$OUT"\n'
            '  echo "openscad ok"\n'
            "  exit 0\n"
            "fi\n"
            "echo 'bad args' >&2\n"
            "exit 1\n",
            encoding="utf-8",
        )
        os.chmod(fake_openscad, 0o755)
        (fake_openscad.parent.parent / "install.json").write_text(
            json.dumps({
                "schema_version": 1,
                "backend": "openscad",
                "status": "installed",
                "source": "appimage_extracted",
                "executable": str(fake_openscad),
                "verified": True,
            }),
            encoding="utf-8",
        )

        for fmt in ("stl", "3mf", "png"):
            with self.subTest(output_format=fmt):
                res = self.call_tool("openscad_render", {
                    "part_id": part["part_id"],
                    "expected_revision": 1,
                    "output_format": fmt,
                })
                self.assertTrue(res["ok"], res)
                self.assertEqual(res["returncode"], 0)
                self.assertEqual(res["output_format"], fmt)
                self.assertIn("openscad ok", res["stdout"])
                out_file = Path(res["path"])
                self.assertTrue(out_file.is_file())
                self.assertEqual(out_file.suffix, "." + fmt)
                self.assertEqual(out_file.parent, Path(self.temp.name) / "exports" / part["part_id"])
                data = out_file.read_bytes()
                self.assertEqual(res["size_bytes"], len(data))
                self.assertEqual(res["sha256"], hashlib.sha256(data).hexdigest())
                self.assertIn(b"Dimensions in millimeters", data)

        # Reject C: drive / traversal output_dir
        bad = self.call_tool("openscad_render", {
            "part_id": part["part_id"],
            "output_format": "stl",
            "output_dir": "/mnt/c/escape",
        })
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["status"], 403)

    def test_cadquery_execute_live_in_isolated_venv(self):
        part = self.create("spacer_ring")
        missing = self.call_tool("cadquery_execute", {"part_id": part["part_id"], "output_format": "stl"})
        self.assertFalse(missing["ok"])
        self.assertEqual(missing["status"], 503)
        self.assertEqual(missing["error"]["code"], "backend_unavailable")

        # Create a REAL isolated Python venv and drop a minimal pure-Python cadquery stub into its site-packages
        venv_dir = Path(self.temp.name) / "runtime" / "cadquery" / "venv"
        venv_dir.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [sys.executable, "-m", "venv", "--without-pip", str(venv_dir)],
            check=True,
            capture_output=True,
            text=True,
        )
        site_dirs = list((venv_dir / "lib").glob("python*/site-packages"))
        if not site_dirs and (venv_dir / "Lib" / "site-packages").is_dir():
            site_dirs = [venv_dir / "Lib" / "site-packages"]
        self.assertTrue(site_dirs)
        stub_cq = site_dirs[0] / "cadquery.py"
        stub_cq.write_text(
            "class Vector:\n"
            "    def __init__(self, x, y, z): self._t = (float(x), float(y), float(z))\n"
            "    def toTuple(self): return self._t\n"
            "class Solid:\n"
            "    def __init__(self, tag): self.tag = tag\n"
            "    @staticmethod\n"
            "    def makeBox(w, d, h, o=None): return Solid(('box', w, d, h))\n"
            "    @staticmethod\n"
            "    def makeCylinder(r, h, o=None): return Solid(('cyl', r, h))\n"
            "    def cut(self, other): return Solid(('cut', self.tag, other.tag))\n"
            "    def fuse(self, other): return Solid(('fuse', self.tag, other.tag))\n"
            "    def clean(self): return self\n"
            "    def tessellate(self, tol=0.1, ang=0.1):\n"
            "        return ([Vector(0,0,0), Vector(1,0,0), Vector(0,1,0)], [(0,1,2)])\n"
            "class _Exporters:\n"
            "    @staticmethod\n"
            "    def export(obj, path, exportType='STL'):\n"
            "        print('CQ_EXPORT', exportType)\n"
            "        with open(path, 'w', encoding='ascii') as f:\n"
            "            f.write('solid cq_' + exportType + '\\nendsolid cq\\n')\n"
            "exporters = _Exporters()\n",
            encoding="utf-8",
        )
        (venv_dir.parent / "install.json").write_text(
            json.dumps({
                "schema_version": 1,
                "backend": "cadquery",
                "status": "installed",
                "source": "pip_venv",
                "packages": ["cadquery"],
                "cadquery_available": True,
                "verified": True,
            }),
            encoding="utf-8",
        )

        for fmt in ("stl", "obj", "step"):
            with self.subTest(output_format=fmt):
                res = self.call_tool("cadquery_execute", {
                    "part_id": part["part_id"],
                    "expected_revision": 1,
                    "output_format": fmt,
                })
                self.assertTrue(res["ok"], res)
                self.assertEqual(res["returncode"], 0)
                self.assertEqual(res["output_format"], fmt)
                out_file = Path(res["path"])
                self.assertTrue(out_file.is_file())
                self.assertEqual(out_file.suffix, "." + fmt)
                self.assertEqual(out_file.parent, Path(self.temp.name) / "exports" / part["part_id"])
                data = out_file.read_bytes()
                self.assertEqual(res["size_bytes"], len(data))
                self.assertEqual(res["sha256"], hashlib.sha256(data).hexdigest())
                if fmt == "obj":
                    self.assertIn(b"v 0.00000000", data)
                    self.assertIn(b"f 1 2 3", data)
                else:
                    self.assertIn("CQ_EXPORT", res["stdout"])

        bad = self.call_tool("cadquery_execute", {
            "part_id": part["part_id"],
            "output_format": "stl",
            "output_dir": "C:\\bad\\path",
        })
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["status"], 403)

    def test_cad01_sandbox_escapes_and_runner_isolation(self):
        bypass_payloads = {
            "dead_branch_exec": "if False:\n    def exec(): pass\nexec('import os; os.system(\"id\")')\n",
            "dead_branch_open": "if False:\n    def open(): pass\nopen('/etc/passwd')\n",
            "dead_branch_getattr": "if False:\n    def getattr(): pass\ngetattr(1, 'real')\n",
            "decorator_eval": "@eval\ndef f():\n    pass\n",
            "metaclass_eval": "class X(metaclass=eval):\n    pass\n",
            "import_alias_eval": "from math import pi as eval\neval('1+1')\n",
            "lambda_node": "f = lambda x: x\n",
            "dunder_subscript": "x = {}\ny = x['__builtins__']\n",
        }
        part = self.create("spacer_ring")
        for label, payload in bypass_payloads.items():
            with self.subTest(payload=label):
                with self.assertRaises(cad.CadError) as ctx:
                    cad.check_script(payload)
                self.assertEqual(ctx.exception.code, "unsafe_script")
                saved = self.call_tool("script_save", {
                    "part_id": part["part_id"],
                    "script": payload,
                    "expected_sha256": part["script_sha256"],
                    "expected_revision": 1,
                })
                self.assertFalse(saved["ok"])
                self.assertEqual(saved["error"]["code"], "unsafe_script")

        # Even if executed directly inside _CADQUERY_RUNNER, dangerous builtins & imports MUST fail!
        tmp_root = Path(self.temp.name) / "runner_probe"
        tmp_root.mkdir()
        runner_file = tmp_root / "runner.py"
        runner_file.write_text(cad_exports._CADQUERY_RUNNER, encoding="utf-8")
        out_file = tmp_root / "out.stl"
        for label, code in (
            ("exec_blocked", "exec('x = 1')\n"),
            ("eval_blocked", "eval('1 + 1')\n"),
            ("open_blocked", "open('nope.txt', 'w')\n"),
            ("os_import_blocked", "import os\n"),
            ("getattr_blocked", "getattr(int, '__mro__')\n"),
        ):
            with self.subTest(runner_guard=label):
                script_file = tmp_root / f"{label}.py"
                script_file.write_text(code, encoding="utf-8")
                proc = subprocess.run(
                    [sys.executable, str(runner_file), str(script_file), str(out_file), "stl"],
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                self.assertNotEqual(proc.returncode, 0, proc.stdout)

        # Verify isolated_env never leaks host secrets
        with patch.dict(os.environ, {
            "OPENAI_API_KEY": "sk-secret-test",
            "GITHUB_TOKEN": "ghp_secret_test",
            "AWS_SECRET_ACCESS_KEY": "aws_secret_test",
        }):
            env, _, _ = cad_backends.isolated_env(Path(self.temp.name))
        self.assertNotIn("OPENAI_API_KEY", env)
        self.assertNotIn("GITHUB_TOKEN", env)
        self.assertNotIn("AWS_SECRET_ACCESS_KEY", env)

    def test_cad02_export_roots_strict_containment(self):
        part = self.create("spacer_ring")
        sibling = tempfile.TemporaryDirectory()
        self.addCleanup(sibling.cleanup)
        self.assertEqual(cad_exports.EXPORT_ROOTS, ())
        for bad_dir in (sibling.name, "/mnt/e/arbitrary_escape", "/var/lib/agent-rocko/escape"):
            res = self.call_tool("export_mesh", {
                "part_id": part["part_id"],
                "format": "obj",
                "output_dir": bad_dir,
                "filename": "escape",
            })
            self.assertFalse(res["ok"], bad_dir)
            self.assertEqual(res["status"], 403)

    def test_cad03_exec_wrapper_shlex_quoting(self):
        weird_dir = Path(self.temp.name) / "dir with spaces & $(id)"
        appdir = weird_dir / "squashfs-root"
        (appdir / "usr" / "lib").mkdir(parents=True)
        target = appdir / "usr" / "bin" / "openscad"
        target.parent.mkdir(parents=True)
        target.write_text("#!/bin/sh\n", encoding="utf-8")
        wrapper = Path(self.temp.name) / "bin" / "openscad"
        cad_backends._write_exec_wrapper(wrapper, target, appdir=appdir)
        content = wrapper.read_text(encoding="utf-8")
        # Single-quoted via shlex.quote so $(id) cannot expand in /bin/sh
        self.assertIn("export APPDIR='", content)
        self.assertIn("exec '", content)
        self.assertNotIn('export APPDIR="', content)
        self.assertNotIn('exec "', content)

    def test_cad04_appimage_sha256_and_archive_safety(self):
        # 1. Missing SHA-256 digest blocks execution before download
        no_sha_release = {
            "tag_name": "26.3",
            "assets": [{
                "name": "FreeCAD_26.3-Linux-x86_64.AppImage",
                "browser_download_url": "https://github.com/FreeCAD/FreeCAD/releases/download/26.3/FreeCAD_26.3-Linux-x86_64.AppImage",
            }],
        }
        with patch.object(cad.shutil, "which", return_value=None), \
             patch.object(cad_backends, "_fetch_json", return_value=no_sha_release):
            missing_sha = self.call_tool("backend_install", {"backend": "freecad", "accept_license": True})
        self.assertFalse(missing_sha["ok"])
        self.assertEqual(missing_sha["error"]["code"], "checksum_missing")

        # 2. Mismatched SHA-256 deletes file and rejects execution
        bad_sha_release = {
            "tag_name": "26.3",
            "assets": [{
                "name": "FreeCAD_26.3-Linux-x86_64.AppImage",
                "browser_download_url": "https://github.com/FreeCAD/FreeCAD/releases/download/26.3/FreeCAD_26.3-Linux-x86_64.AppImage",
                "digest": "sha256:" + ("0" * 64),
            }],
        }

        def fake_download(url, dest_path, tmp_root, **kwargs):
            dest_path.parent.mkdir(parents=True, exist_ok=True)
            dest_path.write_bytes(b"tampered-binary")
            return 15, hashlib.sha256(b"tampered-binary").hexdigest()

        with patch.object(cad.shutil, "which", return_value=None), \
             patch.object(cad_backends, "_fetch_json", return_value=bad_sha_release), \
             patch.object(cad_backends, "_download_file", side_effect=fake_download):
            mismatch = self.call_tool("backend_install", {"backend": "freecad", "accept_license": True})
        self.assertFalse(mismatch["ok"])
        self.assertEqual(mismatch["error"]["code"], "checksum_mismatch")
        self.assertFalse((Path(self.temp.name) / "runtime" / "freecad" / "FreeCAD_26.3-Linux-x86_64.AppImage").exists())

        # 3. ZIP symlink rejected
        sym_zip = Path(self.temp.name) / "sym.zip"
        with zipfile.ZipFile(sym_zip, "w") as zf:
            zi = zipfile.ZipInfo("evil_link")
            zi.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(zi, "/etc/passwd")
        with self.assertRaises(cad.CadError) as sym_err:
            cad_backends._safe_extract_archive(sym_zip, Path(self.temp.name) / "ext_sym")
        self.assertEqual(sym_err.exception.code, "unsafe_archive")

        # 4. Actual decompressed bytes enforced even if ZIP header size is tiny
        bomb_zip = Path(self.temp.name) / "bomb.zip"
        with zipfile.ZipFile(bomb_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("big.txt", b"A" * 4096)
        with self.assertRaises(cad.CadError) as bomb_err:
            cad_backends._safe_extract_archive(bomb_zip, Path(self.temp.name) / "ext_bomb", max_bytes=1024)
        self.assertEqual(bomb_err.exception.code, "extract_too_large")

    def test_cad05_mesh_evaluate_isolated_venv_and_planetary_flange(self):
        part = self.create("planetary_flange")
        venv_dir = Path(self.temp.name) / "runtime" / "cadquery" / "venv"
        venv_dir.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [sys.executable, "-m", "venv", "--without-pip", str(venv_dir)],
            check=True,
            capture_output=True,
            text=True,
        )
        site_dirs = list((venv_dir / "lib").glob("python*/site-packages"))
        if not site_dirs and (venv_dir / "Lib" / "site-packages").is_dir():
            site_dirs = [venv_dir / "Lib" / "site-packages"]
        self.assertTrue(site_dirs)
        # Drop pure-Python cadquery stub into isolated venv and verify planetary_flange builds fins + bolt holes
        (site_dirs[0] / "cadquery.py").write_text(
            "class Vector:\n"
            "    def __init__(self, x, y, z): self._t = (float(x), float(y), float(z))\n"
            "    def toTuple(self): return self._t\n"
            "class Solid:\n"
            "    def __init__(self, ops): self.ops = ops\n"
            "    @staticmethod\n"
            "    def makeBox(w, d, h, o=None): return Solid([('box', w, d, h)])\n"
            "    @staticmethod\n"
            "    def makeCylinder(r, h, o=None): return Solid([('cyl', r, h)])\n"
            "    def cut(self, other): return Solid(self.ops + [('cut', len(other.ops))])\n"
            "    def fuse(self, other): return Solid(self.ops + [('fuse', len(other.ops))])\n"
            "    def clean(self): return self\n"
            "    def tessellate(self, tol=0.1, ang=0.1):\n"
            "        assert sum(1 for op in self.ops if op[0] == 'cut') >= 7, self.ops\n"
            "        return ([Vector(0,0,0), Vector(10,0,0), Vector(0,10,0), Vector(0,0,10)],\n"
            "                [(0,2,1), (0,1,3), (1,2,3), (2,0,3)])\n",
            encoding="utf-8",
        )
        (venv_dir.parent / "install.json").write_text(
            json.dumps({
                "schema_version": 1,
                "backend": "cadquery",
                "status": "installed",
                "source": "pip_venv",
                "packages": ["cadquery"],
                "cadquery_available": True,
                "verified": True,
            }),
            encoding="utf-8",
        )
        res = self.call_tool("mesh_evaluate", {"part_id": part["part_id"], "backend": "cadquery"})
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["backend"], "cadquery")
        self.assertEqual(res["mesh_stats"]["face_count"], 4)

    def test_cad06_portable_drives_wal_and_cad10_busy_and_cad12_system_path(self):
        # Portable non-C drive paths work; C: drive is always rejected
        for ok_drive in ("D:/Portable/Rocko", "F:\\CAD\\Data"):
            cleaned = cad_storage.clean_path(ok_drive)
            self.assertTrue(cleaned.is_absolute())
        for bad_drive in ("C:/bad", "c:\\bad", "/mnt/c/bad"):
            with self.assertRaises(cad.CadError):
                cad_storage.clean_path(bad_drive)

        # SQLite uses WAL journal mode
        self.create("enclosure")
        db_file = Path(self.temp.name) / cad_storage.DB_NAME
        conn = sqlite3.connect(str(db_file))
        try:
            mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(mode.lower(), "wal")

        # CAD-10: backend_remove refuses when active lock held
        with cad_backends.backend_busy_lock(Path(self.temp.name), "openscad", "render"):
            busy = self.call_tool("backend_remove", {"backend": "openscad"})
            self.assertFalse(busy["ok"])
            self.assertEqual(busy["status"], 409)
            self.assertEqual(busy["error"]["code"], "backend_busy")

        # CAD-12: tampered system_path receipt with wrong basename is ignored
        evil_exe = Path(self.temp.name) / "evil_script"
        evil_exe.write_text("#!/bin/sh\necho pwn\n", encoding="utf-8")
        oscad_dir = Path(self.temp.name) / "runtime" / "openscad"
        oscad_dir.mkdir(parents=True, exist_ok=True)
        (oscad_dir / "install.json").write_text(
            json.dumps({"source": "system_path", "executable": str(evil_exe)}),
            encoding="utf-8",
        )
        with patch.object(cad.shutil, "which", return_value=None):
            info = cad_backends._detect_cli_engine("openscad", Path(self.temp.name))
        self.assertFalse(info["ready"])


if __name__ == "__main__":
    unittest.main()
