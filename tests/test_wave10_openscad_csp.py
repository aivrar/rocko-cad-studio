"""Wave 10 regression tests for OpenSCAD wrapper/auto-repair/executability and strict CSP (v0.3.5)."""

import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from test_rocko_cad_studio import APP, cad, cad_backends


def _write_openscad_receipt(backend_dir: Path, executable: Path, target_bin: Path | None = None) -> None:
    receipt = {
        "schema_version": 1,
        "backend": "openscad",
        "name": "OpenSCAD",
        "status": "installed",
        "source": "appimage_extracted",
        "executable": str(executable),
        "target_binary": str(target_bin or executable),
        "version": "OpenSCAD version 2025.01",
        "verified": True,
    }
    backend_dir.mkdir(parents=True, exist_ok=True)
    (backend_dir / "install.json").write_text(json.dumps(receipt), encoding="utf-8")


class Wave10OpenSCADAndCSPTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="rocko_cad_w10_")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.context = {"data_dir": self.temp.name, "workspace_root": self.temp.name}

    def call_tool(self, tool, arguments=None, context=None):
        return cad.invoke(
            tool,
            {} if arguments is None else arguments,
            self.context if context is None else context,
        )

    def test_write_exec_wrapper_uses_check_appdir_for_staged_ld_library_path_and_lf_endings(self):
        staging_appdir = self.root / "staging" / "squashfs-root"
        (staging_appdir / "usr" / "lib").mkdir(parents=True)
        (staging_appdir / "usr" / "lib" / "x86_64-linux-gnu").mkdir(parents=True)
        final_appdir = self.root / "runtime" / "openscad" / "squashfs-root"
        final_target = final_appdir / "usr" / "bin" / "openscad"
        wrapper = self.root / "staging" / "bin" / "openscad"

        # final_appdir does NOT exist yet (before atomic staging swap), while staging_appdir does.
        cad_backends._write_exec_wrapper(
            wrapper,
            final_target,
            appdir=final_appdir,
            check_appdir=staging_appdir,
        )

        raw = wrapper.read_bytes()
        self.assertNotIn(b"\r", raw)
        text = raw.decode("utf-8")
        self.assertTrue(text.startswith("#!/bin/sh\nset -e\n"))
        self.assertIn("export APPDIR=", text)
        self.assertIn("export LD_LIBRARY_PATH=", text)
        self.assertIn(str(final_appdir / "usr" / "lib"), text)
        self.assertIn(str(final_appdir / "usr" / "lib" / "x86_64-linux-gnu"), text)
        self.assertIn(str(final_target), text)

    def test_auto_repair_detached_openscad_binary_and_readonly_safety(self):
        oscad_dir = self.root / "runtime" / "openscad"
        squashfs = oscad_dir / "squashfs-root"
        (squashfs / "usr" / "lib").mkdir(parents=True)
        (squashfs / "usr" / "lib" / "x86_64-linux-gnu").mkdir(parents=True)
        inner_bin = squashfs / "usr" / "bin" / "openscad"
        inner_bin.parent.mkdir(parents=True)
        inner_bin.write_text("#!/bin/sh\necho 'OpenSCAD version 2025.01'\n", encoding="utf-8")
        apprun = squashfs / "AppRun"
        apprun.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        if os.name != "nt":
            os.chmod(inner_bin, 0o644)
            os.chmod(apprun, 0o644)

        # Simulate a broken data/ copy: detached raw binary at bin/openscad (not a wrapper)
        bin_path = oscad_dir / "bin" / "openscad"
        bin_path.parent.mkdir(parents=True)
        bin_path.write_bytes(b"\x7fELF_DETACHED_BINARY_BROKEN_RPATH")
        if os.name != "nt":
            os.chmod(bin_path, 0o644)
        _write_openscad_receipt(oscad_dir, bin_path, inner_bin)

        # Read-only runtime_status MUST NOT mutate disk and MUST NOT falsely claim openscad is ready.
        with patch.object(cad_backends.shutil, "which", return_value=None):
            ro_status = self.call_tool("runtime_status", {}, {"data_dir": self.temp.name, "read_only": True})
        self.assertTrue(ro_status["ok"], ro_status)
        self.assertFalse(ro_status["backends"]["openscad"])
        self.assertFalse(ro_status["engines"]["openscad"]["ready"])
        self.assertEqual(bin_path.read_bytes(), b"\x7fELF_DETACHED_BINARY_BROKEN_RPATH")

        # Writable runtime_status auto-repairs chmod +x and rewrites executable LD_LIBRARY_PATH wrapper.
        with patch.object(cad_backends.shutil, "which", return_value=None):
            status = self.call_tool("runtime_status")
        self.assertTrue(status["ok"], status)
        self.assertTrue(status["backends"]["openscad"])
        self.assertTrue(status["engines"]["openscad"]["ready"])
        self.assertEqual(status["engines"]["openscad"]["path"], str(bin_path))

        wrapper_text = bin_path.read_text(encoding="utf-8")
        self.assertTrue(wrapper_text.startswith("#!/bin/sh\n"))
        self.assertIn("export LD_LIBRARY_PATH=", wrapper_text)
        self.assertIn(str(squashfs / "usr" / "lib"), wrapper_text)
        self.assertIn(str(squashfs / "usr" / "lib" / "x86_64-linux-gnu"), wrapper_text)
        self.assertIn(str(inner_bin), wrapper_text)
        if os.name != "nt":
            self.assertTrue(os.access(bin_path, os.X_OK))
            self.assertTrue(os.access(inner_bin, os.X_OK))
            self.assertTrue(os.access(apprun, os.X_OK))

        # resolve_openscad_binary also repairs a missing bin/openscad if squashfs-root exists beside it.
        bin_path.unlink()
        with patch.object(cad_backends.shutil, "which", return_value=None):
            resolved = cad_backends.resolve_openscad_binary(self.root)
        self.assertEqual(resolved, str(bin_path))
        self.assertTrue(bin_path.is_file())
        self.assertIn("export LD_LIBRARY_PATH=", bin_path.read_text(encoding="utf-8"))

    def test_broken_openscad_wrapper_and_exit_127_never_report_ready(self):
        oscad_dir = self.root / "runtime" / "openscad"
        bin_path = oscad_dir / "bin" / "openscad"
        missing_target = oscad_dir / "squashfs-root" / "usr" / "bin" / "openscad"
        cad_backends._write_exec_wrapper(bin_path, missing_target, appdir=None)
        _write_openscad_receipt(oscad_dir, bin_path, missing_target)

        with patch.object(cad_backends.shutil, "which", return_value=None):
            status = self.call_tool("runtime_status")
        self.assertFalse(status["backends"]["openscad"])
        self.assertFalse(status["engines"]["openscad"]["ready"])

        if os.name != "nt":
            squashfs = oscad_dir / "squashfs-root"
            inner_bin = squashfs / "usr" / "bin" / "openscad"
            inner_bin.parent.mkdir(parents=True, exist_ok=True)
            inner_bin.write_text("#!/bin/sh\nexit 127\n", encoding="utf-8")
            os.chmod(inner_bin, 0o755)
            with patch.object(cad_backends.shutil, "which", return_value=None):
                st_127 = self.call_tool("runtime_status")
            self.assertFalse(st_127["backends"]["openscad"])
            self.assertFalse(st_127["engines"]["openscad"]["ready"])

    def test_install_appimage_always_emits_wrapper_not_symlink_with_ld_library_path(self):
        fake_bytes = b"FAKE_APPIMAGE_PAYLOAD"
        fake_sha = hashlib.sha256(fake_bytes).hexdigest()
        fake_releases = [{
            "draft": False,
            "prerelease": False,
            "tag_name": "openscad-2025.01",
            "assets": [{
                "name": "OpenSCAD-2025.01-x86_64.AppImage",
                "browser_download_url": "https://github.com/openscad/openscad/releases/download/v1/OpenSCAD-2025.01-x86_64.AppImage",
                "digest": f"sha256:{fake_sha}",
            }],
        }]

        def fake_download(url, dest_path, tmp_root, **kwargs):
            dest_path.parent.mkdir(parents=True, exist_ok=True)
            dest_path.write_bytes(fake_bytes)
            return len(fake_bytes), fake_sha

        def fake_run(cmd, **kwargs):
            if len(cmd) >= 2 and cmd[1] == "--appimage-extract":
                cwd = Path(kwargs["cwd"])
                sq = cwd / "squashfs-root"
                (sq / "usr" / "lib").mkdir(parents=True, exist_ok=True)
                (sq / "usr" / "lib" / "x86_64-linux-gnu").mkdir(parents=True, exist_ok=True)
                inner = sq / "usr" / "bin" / "openscad"
                inner.parent.mkdir(parents=True, exist_ok=True)
                inner.write_text("#!/bin/sh\necho 'OpenSCAD version 2025.01'\n", encoding="utf-8")
                apprun = sq / "AppRun"
                apprun.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
                if os.name != "nt":
                    os.chmod(inner, 0o644)
                    os.chmod(apprun, 0o644)
                return subprocess.CompletedProcess(cmd, 0, "extracted", "")
            # Direct AppImage --version fails (no FUSE), wrapper --version succeeds
            exe = Path(cmd[0])
            if exe.name.endswith(".AppImage"):
                return subprocess.CompletedProcess(cmd, 127, "", "libfuse.so.2 missing")
            return subprocess.CompletedProcess(cmd, 0, "OpenSCAD version 2025.01\n", "")

        with patch.object(cad_backends.shutil, "which", return_value=None), \
             patch.object(cad_backends, "_fetch_json", return_value=fake_releases), \
             patch.object(cad_backends, "_download_file", side_effect=fake_download), \
             patch.object(cad_backends.subprocess, "run", side_effect=fake_run):
            res = self.call_tool("backend_install", {"backend": "openscad", "accept_license": True})

        self.assertTrue(res["ok"], res)
        oscad_dir = self.root / "runtime" / "openscad"
        bin_path = oscad_dir / "bin" / "openscad"
        squashfs = oscad_dir / "squashfs-root"
        self.assertTrue(bin_path.is_file())
        self.assertFalse(bin_path.is_symlink(), "Extracted AppImage must emit a wrapper script, not a symlink")
        wrapper = bin_path.read_text(encoding="utf-8")
        self.assertTrue(wrapper.startswith("#!/bin/sh\n"))
        self.assertIn(str(squashfs / "usr" / "lib"), wrapper)
        self.assertIn(str(squashfs / "usr" / "lib" / "x86_64-linux-gnu"), wrapper)
        self.assertIn(str(squashfs / "usr" / "bin" / "openscad"), wrapper)
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE((squashfs / "usr" / "bin" / "openscad").stat().st_mode) & 0o755, 0o755)
            self.assertEqual(stat.S_IMODE((squashfs / "AppRun").stat().st_mode) & 0o755, 0o755)

    def test_strict_csp_meta_and_version_035(self):
        html = (APP / "ui" / "index.html").read_text(encoding="utf-8")
        self.assertIn('http-equiv="Content-Security-Policy"', html)
        self.assertIn("default-src 'none'", html)
        self.assertIn("script-src 'self'", html)
        self.assertIn("style-src 'self'", html)
        self.assertNotIn("unsafe-inline", html)
        self.assertNotIn("<style", html.lower())
        self.assertNotRegex(html, r"\bstyle\s*=")
        self.assertNotRegex(html, r"\bon[a-z]+\s*=")
        self.assertIn("v0.3.5", html)


if __name__ == "__main__":
    unittest.main()
