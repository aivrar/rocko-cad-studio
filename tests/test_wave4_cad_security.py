"""Wave 4 security and reliability regression tests for Rocko CAD Studio."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from test_rocko_cad_studio import cad, cad_backends, cad_exports


def _write_valid_cadquery_receipt(runtime_dir, packages=None):
    pkgs = list(packages or ["cadquery"])
    receipt = {
        "schema_version": 1,
        "backend": "cadquery",
        "name": "CadQuery",
        "status": "installed",
        "source": "pip_venv",
        "packages": pkgs,
        "cadquery_available": "cadquery" in pkgs,
        "verified": True,
        "version": "2.5.2",
    }
    runtime_dir.mkdir(parents=True, exist_ok=True)
    (runtime_dir / "install.json").write_text(json.dumps(receipt), encoding="utf-8")


class Wave4CadSecurityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="rocko_cad_w4_")
        self.addCleanup(self._cleanup_temp)
        self.root = Path(self.temp.name)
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
        return cad.invoke(
            tool,
            {} if arguments is None else arguments,
            self.context if context is None else context,
        )

    def create_part(self, template="spacer_ring"):
        res = self.call_tool("part_create", {"template": template})
        self.assertTrue(res["ok"], res)
        return res["part"]

    def test_ast_allowlist_blocks_matchclass_generatorexp_and_disallowed_nodes(self):
        payloads = {
            "match_class_globals": (
                "def probe():\n"
                "    return 1\n"
                "match probe:\n"
                "    case object(__globals__=g):\n"
                "        x = g\n"
            ),
            "match_class_reduce_ex": (
                "x = 1\n"
                "match x:\n"
                "    case int(__reduce_ex__=r):\n"
                "        y = r\n"
            ),
            "match_mapping": (
                "d = {'a': 1}\n"
                "match d:\n"
                "    case {'a': v}:\n"
                "        x = v\n"
            ),
            "match_sequence": (
                "seq = [1, 2]\n"
                "match seq:\n"
                "    case [a, b]:\n"
                "        x = a\n"
            ),
            "match_as": (
                "x = 1\n"
                "match x:\n"
                "    case y:\n"
                "        z = y\n"
            ),
            "generator_exp": "g = (x for x in range(3))\n",
            "walrus_named_expr": "x = (y := 1)\n",
            "fstring_joined_str": "s = f'val_{1}'\n",
            "nested_function_def": "def outer():\n    def inner():\n        return 1\n    return 2\n",
        }
        part = self.create_part()
        for label, source in payloads.items():
            with self.subTest(payload=label):
                with self.assertRaises(cad.CadError) as ctx:
                    cad.check_script(source)
                self.assertEqual(ctx.exception.code, "unsafe_script")
                saved = self.call_tool("script_save", {
                    "part_id": part["part_id"],
                    "script": source,
                    "expected_sha256": part["script_sha256"],
                    "expected_revision": 1,
                })
                self.assertFalse(saved["ok"])
                self.assertEqual(saved["error"]["code"], "unsafe_script")

    def test_reassignment_to_allowed_calls_and_top_level_functiondef_rejected(self):
        payloads = {
            "reassign_top_func_assign": "def helper():\n    return 1\nhelper = 2\n",
            "reassign_top_func_annassign": "def helper():\n    return 1\nhelper: int = 2\n",
            "reassign_top_func_augassign": "def helper():\n    return 1\nhelper += 1\n",
            "reassign_top_func_for": "def helper():\n    return 1\nfor helper in [1]:\n    pass\n",
            "reassign_top_func_comp": "def helper():\n    return 1\nxs = [helper for helper in [1]]\n",
            "reassign_safe_builtin_abs": "abs = 123\n",
            "reassign_safe_builtin_tuple_unpack": "a, len = 1, 2\n",
            "reassign_imported_symbol": "from math import sin\nsin = 1\n",
            "reassign_imported_module": "import cadquery as cq\ncq = 1\n",
            "param_shadows_top_func": "def helper():\n    return 1\ndef other(helper):\n    return helper()\n",
            "param_shadows_builtin": "def other(abs):\n    return abs(1)\n",
            "duplicate_func_def": "def helper():\n    return 1\ndef helper():\n    return 2\n",
            "attribute_mutation": "import math\nmath.pi = 3\n",
            "private_subscript_tuple": "d = {}\nx = d[('_secret', 0)]\n",
            "dunder_string_embedded": "s = 'foo.__globals__'\n",
            "private_kwarg": "def f(a):\n    return a\nf(_bad=1)\n",
        }
        for label, source in payloads.items():
            with self.subTest(payload=label):
                with self.assertRaises(cad.CadError) as ctx:
                    cad.check_script(source)
                self.assertEqual(ctx.exception.code, "unsafe_script")

        # Legitimate modeling script with top-level helper, list comprehension, and math still passes.
        valid_script = (
            "import cadquery as cq\n"
            "from math import cos, sin, tau\n"
            "\n"
            "def bolt_pts(r, count):\n"
            "    return [(r * cos(i * tau / count), r * sin(i * tau / count)) for i in range(count)]\n"
            "\n"
            "pts = bolt_pts(15.0, 6)\n"
            "result = cq.Workplane('XY').circle(20).extrude(5).pushPoints(pts).hole(3)\n"
        )
        cad.check_script(valid_script)

    def test_cadquery_execute_and_mesh_evaluate_use_isolated_flag_and_temp_cwd(self):
        part = self.create_part("spacer_ring")
        venv_dir = self.root / "runtime" / "cadquery" / "venv"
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
        (site_dirs[0] / "cadquery.py").write_text(
            "import os\n"
            "class Vector:\n"
            "    def __init__(self, x, y, z): self._t = (float(x), float(y), float(z))\n"
            "    def toTuple(self): return self._t\n"
            "class Solid:\n"
            "    def __init__(self, tag): self.tag = tag\n"
            "    @staticmethod\n"
            "    def makeCylinder(r, h, o=None): return Solid(('cyl', r, h))\n"
            "    def cut(self, other): return Solid(('cut', self.tag, other.tag))\n"
            "    def clean(self): return self\n"
            "    def tessellate(self, tol=0.1, ang=0.1):\n"
            "        return ([Vector(0,0,0), Vector(1,0,0), Vector(0,1,0)], [(0,1,2)])\n"
            "class _Exporters:\n"
            "    @staticmethod\n"
            "    def export(obj, path, exportType='STL'):\n"
            "        with open(path, 'w', encoding='ascii') as f:\n"
            "            f.write('solid isolated_ok\\nendsolid isolated_ok\\n')\n"
            "exporters = _Exporters()\n",
            encoding="utf-8",
        )
        _write_valid_cadquery_receipt(venv_dir.parent)

        # Plant a decoy cadquery.py inside the export directory; -I + isolated cwd must NEVER import it.
        export_dir = self.root / "exports" / part["part_id"]
        export_dir.mkdir(parents=True, exist_ok=True)
        (export_dir / "cadquery.py").write_text("raise RuntimeError('DECOY_IMPORTED')\n", encoding="utf-8")

        recorded = []
        real_run = cad_exports._run_subprocess_bounded

        def spy_run(command, *, cwd, env, timeout_seconds, **kwargs):
            recorded.append((list(command), Path(cwd).resolve()))
            return real_run(command, cwd=cwd, env=env, timeout_seconds=timeout_seconds, **kwargs)

        with patch.object(cad_exports, "_run_subprocess_bounded", side_effect=spy_run):
            res_exec = self.call_tool("cadquery_execute", {
                "part_id": part["part_id"],
                "output_format": "stl",
            })
            self.assertTrue(res_exec["ok"], res_exec)

            res_mesh = self.call_tool("mesh_evaluate", {
                "part_id": part["part_id"],
                "backend": "cadquery",
            })
            self.assertTrue(res_mesh["ok"], res_mesh)

        self.assertEqual(len(recorded), 2)
        tmp_root_resolved = (self.root / "runtime" / ".tmp").resolve()
        for cmd, cwd_path in recorded:
            self.assertIn("-I", cmd, f"Missing -I flag in command: {cmd}")
            self.assertTrue(cwd_path.is_relative_to(tmp_root_resolved), f"cwd not under tmp_root: {cwd_path}")
            self.assertNotEqual(cwd_path, export_dir.resolve())

    def test_cadquery_execute_atomic_publish_preserves_existing_export_on_failure(self):
        part = self.create_part("spacer_ring")
        venv_dir = self.root / "runtime" / "cadquery" / "venv"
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
        (site_dirs[0] / "cadquery.py").write_text(
            "class Vector:\n"
            "    def __init__(self, x, y, z): pass\n"
            "class Solid:\n"
            "    @staticmethod\n"
            "    def makeCylinder(r, h, o=None): return Solid()\n"
            "    def cut(self, other): return self\n"
            "class _Exporters:\n"
            "    @staticmethod\n"
            "    def export(obj, path, exportType='STL'):\n"
            "        with open(path, 'wb') as f:\n"
            "            f.write(b'partial_corrupt')\n"
            "        raise RuntimeError('boom mid-export')\n"
            "exporters = _Exporters()\n",
            encoding="utf-8",
        )
        _write_valid_cadquery_receipt(venv_dir.parent)

        existing = self.root / "exports" / part["part_id"] / f"{part['part_id']}.stl"
        existing.parent.mkdir(parents=True, exist_ok=True)
        existing.write_bytes(b"good_previous_export")

        res = self.call_tool("cadquery_execute", {"part_id": part["part_id"], "output_format": "stl"})
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], 422)
        self.assertEqual(existing.read_bytes(), b"good_previous_export")

    def test_bounded_subprocess_capture_and_timeout(self):
        # Emit >256 KiB on stdout and stderr, verify capture is strictly bounded.
        noisy = [
            sys.executable, "-c",
            "import sys; sys.stdout.write('A' * 300000); sys.stderr.write('B' * 300000)",
        ]
        proc = cad_exports._run_subprocess_bounded(
            noisy,
            cwd=self.root,
            env=dict(os.environ),
            timeout_seconds=15,
            max_capture_bytes=4096,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertIn("...[truncated]", proc.stdout)
        self.assertIn("...[truncated]", proc.stderr)
        self.assertLessEqual(len(proc.stdout), 4096 + 64)
        self.assertLessEqual(len(proc.stderr), 4096 + 64)

        # Timeout raises TimeoutExpired cleanly without hanging.
        sleeper = [sys.executable, "-c", "import time; time.sleep(10)"]
        with self.assertRaises(subprocess.TimeoutExpired):
            cad_exports._run_subprocess_bounded(
                sleeper,
                cwd=self.root,
                env=dict(os.environ),
                timeout_seconds=0.3,
                max_capture_bytes=4096,
            )

    def test_encode_step_requires_off_c_tmp_root(self):
        part = self.create_part("spacer_ring")
        with self.assertRaises(cad.CadError) as missing_err:
            cad_exports.encode_step(part, tmp_root=None)
        self.assertEqual(missing_err.exception.code, "invalid_path")

        with self.assertRaises(cad.CadError) as c_err:
            cad_exports.encode_step(part, tmp_root="C:\\temp\\cad")
        self.assertEqual(c_err.exception.code, "path_forbidden")

        # export_mesh STEP path on host-python CadQuery passes data_dir/runtime/.tmp as tmp_root.
        seen_tmp_roots = []

        def fake_encode_step(part_arg, python=None, env=None, tmp_root=None):
            seen_tmp_roots.append(tmp_root)
            return (
                b"ISO-10303-21;\nHEADER;\nFILE_SCHEMA(('TEST'));\nENDSEC;\nDATA;\n"
                b"#1 = MANIFOLD_SOLID_BREP('',#2);\nENDSEC;\nEND-ISO-10303-21;\n"
            )

        with patch.object(cad, "backend_status", return_value={"cadquery": True}), \
             patch.object(cad_exports, "encode_step", side_effect=fake_encode_step):
            res = self.call_tool("export_mesh", {
                "part_id": part["part_id"],
                "format": "step",
                "filename": "host_step",
            })
        self.assertTrue(res["ok"], res)
        self.assertEqual(len(seen_tmp_roots), 1)
        self.assertIsNotNone(seen_tmp_roots[0])
        self.assertEqual(Path(seen_tmp_roots[0]).resolve(), (self.root / "runtime" / ".tmp").resolve())

    def test_partial_install_without_receipt_not_ready_and_failed_upgrade_preserves_existing(self):
        # 1. Bare venv python without install.json must NOT be reported ready.
        cq_dir = self.root / "runtime" / "cadquery"
        py_rel = Path("Scripts/python.exe") if os.name == "nt" else Path("bin/python")
        bare_py = cq_dir / "venv" / py_rel
        bare_py.parent.mkdir(parents=True, exist_ok=True)
        bare_py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")

        with patch.object(cad_backends, "find_spec", return_value=None):
            info = cad_backends._detect_cadquery(self.root)
        self.assertFalse(info["ready"])
        self.assertFalse(info["installed"])
        with self.assertRaises(cad.CadError) as exc:
            cad_backends.resolve_cadquery_python(self.root)
        self.assertEqual(exc.exception.code, "backend_unavailable")

        # Unverified receipt (verified=False) must also NOT be reported ready.
        (cq_dir / "install.json").write_text(
            json.dumps({"backend": "cadquery", "status": "installed", "verified": False}),
            encoding="utf-8",
        )
        with patch.object(cad_backends, "find_spec", return_value=None):
            info_unv = cad_backends._detect_cadquery(self.root)
        self.assertFalse(info_unv["ready"])

        # 2. Bare openscad bin without install.json must NOT be reported ready.
        oscad_dir = self.root / "runtime" / "openscad"
        bare_bin = oscad_dir / "bin" / "openscad"
        bare_bin.parent.mkdir(parents=True, exist_ok=True)
        bare_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        with patch.object(cad_backends.shutil, "which", return_value=None):
            info_cli = cad_backends._detect_cli_engine("openscad", self.root)
        self.assertFalse(info_cli["ready"])
        self.assertFalse(info_cli["installed"])

        # 3. Failed staged upgrade cleans staging and preserves pre-existing verified install!
        _write_valid_cadquery_receipt(cq_dir)
        marker = cq_dir / "venv" / "KEEP_ME.txt"
        marker.write_text("previous_good_venv", encoding="utf-8")

        def failing_pip_run(cmd, **kwargs):
            if "-m" in cmd and "venv" in cmd:
                vpath = Path(cmd[-1])
                py = vpath / py_rel
                py.parent.mkdir(parents=True, exist_ok=True)
                py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
                return subprocess.CompletedProcess(cmd, 0, "", "")
            if "-m" in cmd and "pip" in cmd:
                return subprocess.CompletedProcess(cmd, 1, "", "simulated pip failure")
            raise AssertionError(f"Unexpected cmd: {cmd}")

        with patch.object(cad_backends.subprocess, "run", side_effect=failing_pip_run):
            failed = self.call_tool("backend_install", {
                "backend": "cadquery",
                "accept_license": True,
                "force": True,
                "allow_fallback": False,
            })
        self.assertFalse(failed["ok"])
        self.assertEqual(failed["error"]["code"], "install_failed")
        # Previous working venv & receipt remain intact!
        self.assertTrue(marker.is_file())
        self.assertEqual(marker.read_text(encoding="utf-8"), "previous_good_venv")
        # No leftover .stage-cadquery-* dirs in runtime/.tmp!
        tmp_dir = self.root / "runtime" / ".tmp"
        leftovers = list(tmp_dir.glob(".stage-*")) if tmp_dir.exists() else []
        self.assertEqual(leftovers, [])

    def test_lock_resides_outside_backend_dir_and_blocks_mesh_evaluate_and_remove(self):
        part = self.create_part("spacer_ring")
        cq_dir = self.root / "runtime" / "cadquery"
        py_rel = Path("Scripts/python.exe") if os.name == "nt" else Path("bin/python")
        py_file = cq_dir / "venv" / py_rel
        py_file.parent.mkdir(parents=True, exist_ok=True)
        py_file.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        _write_valid_cadquery_receipt(cq_dir)

        with cad_backends.backend_busy_lock(self.root, "cadquery", "install") as lock_file:
            # Lock file MUST live outside runtime/cadquery so atomic swaps & removals work cleanly.
            self.assertFalse(lock_file.resolve().is_relative_to(cq_dir.resolve()))
            self.assertEqual(lock_file.parent.name, ".locks")

            rem = self.call_tool("backend_remove", {"backend": "cadquery"})
            self.assertFalse(rem["ok"])
            self.assertEqual(rem["status"], 409)
            self.assertEqual(rem["error"]["code"], "backend_busy")

            with patch.object(cad, "find_spec", return_value=None):
                me = self.call_tool("mesh_evaluate", {"part_id": part["part_id"], "backend": "cadquery"})
            self.assertFalse(me["ok"])
            self.assertEqual(me["status"], 409)
            self.assertEqual(me["error"]["code"], "backend_busy")

        # After lock release, backend_remove acquires exclusive lock and deletes backend_dir cleanly.
        rem_ok = self.call_tool("backend_remove", {"backend": "cadquery"})
        self.assertTrue(rem_ok["ok"], rem_ok)
        self.assertTrue(rem_ok["removed"])
        self.assertFalse(cq_dir.exists())


if __name__ == "__main__":
    unittest.main()
