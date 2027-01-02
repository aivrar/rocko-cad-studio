"""Hardening tests for Windows PID liveness, host app_state sync, log hygiene, fadvise, and stale cleanup."""

import os
from pathlib import Path
import sqlite3
import tempfile
import time
import types
import unittest
from unittest.mock import patch

from test_rocko_cad_studio import cad, cad_backends, cad_exports, cad_storage


class _FakeFn:
    def __init__(self, impl):
        self._impl = impl
        self.argtypes = None
        self.restype = None

    def __call__(self, *args):
        return self._impl(*args)


class _FakeKernel32:
    def __init__(self, *, handle=123, exit_code=259, get_exit_ok=True, last_error=0):
        self.handle = handle
        self.exit_code = exit_code
        self.get_exit_ok = get_exit_ok
        self.last_error = last_error
        self.closed = []
        self.OpenProcess = _FakeFn(self._open_process)
        self.GetExitCodeProcess = _FakeFn(self._get_exit_code_process)
        self.CloseHandle = _FakeFn(self._close_handle)

    def _open_process(self, desired_access, inherit_handle, pid):
        self.last_open = (desired_access, inherit_handle, pid)
        return self.handle

    def _get_exit_code_process(self, handle, out_ptr):
        if hasattr(out_ptr, "_obj"):
            out_ptr._obj.value = self.exit_code
        else:
            out_ptr.value = self.exit_code
        return self.get_exit_ok

    def _close_handle(self, handle):
        self.closed.append(handle)
        return True


def _fake_ctypes_module(fake_k32):
    class _FakeDWORD:
        def __init__(self, value=0):
            self.value = value

    mod = types.SimpleNamespace(
        WinDLL=lambda name, use_last_error=False: fake_k32 if (name == "kernel32" and use_last_error) else None,
        get_last_error=lambda: fake_k32.last_error,
        byref=lambda obj: obj,
        POINTER=lambda t: t,
        c_ulong=_FakeDWORD,
        wintypes=types.SimpleNamespace(DWORD=_FakeDWORD, BOOL=int, HANDLE=int),
    )
    return mod


class Wave11HardeningTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="rocko_cad_w11_")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.context = {"data_dir": self.temp.name, "workspace_root": self.temp.name}

    def test_windows_pid_alive_checks_exit_code_access_denied_and_never_calls_os_kill(self):
        cases = [
            ("active_still_active", _FakeKernel32(handle=42, exit_code=259), 1234, True, [42]),
            ("exited_process_zero", _FakeKernel32(handle=43, exit_code=0), 1234, False, [43]),
            ("exited_process_nonzero", _FakeKernel32(handle=44, exit_code=1), 1234, False, [44]),
            ("get_exit_failed", _FakeKernel32(handle=45, exit_code=259, get_exit_ok=False), 1234, False, [45]),
            ("access_denied_is_alive", _FakeKernel32(handle=0, last_error=5), 1234, True, []),
            ("not_found_is_dead", _FakeKernel32(handle=0, last_error=87), 1234, False, []),
        ]
        for label, fake_k32, pid, expected, expected_closed in cases:
            with self.subTest(case=label):
                fake_ctypes = _fake_ctypes_module(fake_k32)
                with patch.object(cad_backends.os, "name", "nt"), \
                     patch.object(cad_backends.os, "kill", side_effect=AssertionError("os.kill called on nt")) as kill_mock, \
                     patch.dict("sys.modules", {"ctypes": fake_ctypes, "ctypes.wintypes": fake_ctypes.wintypes}):
                    self.assertIs(cad_backends._pid_alive(pid), expected)
                    kill_mock.assert_not_called()
                    self.assertEqual(fake_k32.closed, expected_closed)

        for bad_pid in (0, -1, True, False, "123", None):
            with self.subTest(bad_pid=bad_pid):
                self.assertFalse(cad_backends._pid_alive(bad_pid))

    def test_host_app_state_sync_preserves_host_columns_and_uses_ctx_db_path(self):
        host_db = self.root / "host_override" / "app.sqlite3"
        host_db.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(host_db)
        try:
            conn.execute(cad_storage.HOST_APP_STATE_SCHEMA)
            conn.execute(
                "INSERT INTO app_state (id, state_json, state_revision, updated_at_ns, "
                "last_actor_kind, last_actor_id, last_actor_label, last_tool) "
                "VALUES (1, ?, 7, 100, 'agent', 'agent-1', 'Rocko', 'host_seed')",
                ('{"keep":"me"}',),
            )
            conn.commit()
        finally:
            conn.close()

        ctx = dict(self.context, db_path=str(host_db))
        # Read-only call must NOT bump state_revision.
        self.assertTrue(cad.invoke("part_list", {}, ctx)["ok"])
        conn = sqlite3.connect(host_db)
        try:
            row = conn.execute(
                "SELECT state_json, state_revision, updated_at_ns, last_actor_kind, last_actor_id, last_actor_label, last_tool "
                "FROM app_state WHERE id = 1"
            ).fetchone()
        finally:
            conn.close()
        self.assertEqual(row[1], 7)

        # Mutating tools MUST bump state_revision and updated_at_ns without clobbering host columns.
        created = cad.invoke("part_create", {"template": "spacer_ring"}, ctx)
        self.assertTrue(created["ok"], created)
        pid = created["part_id"]
        updated = cad.invoke("param_update", {"part_id": pid, "expected_revision": 1, "params": {"height": 8}}, ctx)
        self.assertTrue(updated["ok"], updated)
        exported = cad.invoke("export_mesh", {"part_id": pid, "output_dir": self.temp.name}, ctx)
        self.assertTrue(exported["ok"], exported)

        conn = sqlite3.connect(host_db)
        try:
            row = conn.execute(
                "SELECT state_json, state_revision, updated_at_ns, last_actor_kind, last_actor_id, last_actor_label, last_tool "
                "FROM app_state WHERE id = 1"
            ).fetchone()
        finally:
            conn.close()
        self.assertEqual(row[0], '{"keep":"me"}')
        self.assertEqual(row[1], 10)
        self.assertGreater(row[2], 100)
        self.assertEqual(row[3:], ("agent", "agent-1", "Rocko", "host_seed"))

    def test_log_truncation_strips_ansi_control_chars_and_enforces_utf8_byte_budget(self):
        raw = "\x1b[31mERROR\x1b[0m\x00\x07\x1b]0;title\x07 " + ("é" * 500) + "\nline2"
        for fn in (cad_backends.truncate_output, cad_exports._truncate_text):
            out = fn(raw, limit=120)
            self.assertNotIn("\x1b", out)
            self.assertNotIn("\x00", out)
            self.assertNotIn("\x07", out)
            self.assertTrue(out.startswith("ERROR line") or out.startswith("ERROR "))
            self.assertLessEqual(len(out.encode("utf-8")), 120)
            self.assertTrue(out.endswith("...[truncated]"))

    def test_fadvise_eviction_on_large_exports(self):
        calls = []
        with patch.object(cad_exports.os, "posix_fadvise", side_effect=lambda fd, off, length, adv: calls.append((fd, off, length, adv)), create=True), \
             patch.object(cad_exports.os, "POSIX_FADV_DONTNEED", 4, create=True):
            target = self.root / "big.stl"
            cad_exports.write_export(target, self.root, b"A" * (4 << 20), create_root=True)
            self.assertGreaterEqual(len(calls), 1)
            self.assertEqual(calls[-1][1:], (0, 0, 4))

            calls.clear()
            cad_exports._sha256_file(target)
            self.assertGreaterEqual(len(calls), 1)
            self.assertEqual(calls[-1][1:], (0, 0, 4))

            calls.clear()
            small = self.root / "small.stl"
            cad_exports.write_export(small, self.root, b"small", create_root=True)
            self.assertEqual(calls, [])

    def test_prune_stale_runtime_temp_and_dead_locks(self):
        tmp_root = self.root / "runtime" / ".tmp"
        locks_dir = self.root / "runtime" / ".locks"
        tmp_root.mkdir(parents=True)
        locks_dir.mkdir(parents=True)

        old_dir = tmp_root / ".stage-old"
        old_dir.mkdir()
        (old_dir / "payload").write_text("x", encoding="utf-8")
        old_file = tmp_root / ".dl-old.part"
        old_file.write_text("y", encoding="utf-8")
        fresh_file = tmp_root / ".dl-fresh.part"
        fresh_file.write_text("z", encoding="utf-8")
        dead_lock = locks_dir / "openscad.lock"
        dead_lock.write_text('{"pid": 99999999, "operation": "install"}', encoding="utf-8")

        old_ts = time.time() - (26 * 3600)
        os.utime(old_dir, (old_ts, old_ts))
        os.utime(old_file, (old_ts, old_ts))

        with patch.object(cad_backends, "_pid_alive", return_value=False):
            removed = cad_backends.prune_stale_runtime_temp(self.root)

        self.assertEqual(removed, 3)
        self.assertFalse(old_dir.exists())
        self.assertFalse(old_file.exists())
        self.assertTrue(fresh_file.exists())
        self.assertFalse(dead_lock.exists())


if __name__ == "__main__":
    unittest.main()
