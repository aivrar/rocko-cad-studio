import hashlib
from pathlib import Path
import sys
import tempfile
import unittest
import venv
from unittest.mock import MagicMock, patch

from test_rocko_cad_studio import cad


class StepExportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.context = {"data_dir": tmp.name, "workspace_root": tmp.name}
        self.part = cad.invoke("part_create", {"template": "spacer_ring"}, self.context)["part"]

    def export(self):
        return cad.invoke("export_mesh", {
            "part_id": self.part["part_id"], "format": "step", "filename": "ring",
        }, self.context)

    def mock_backend(self):
        cq = MagicMock()
        for mock in (patch.dict(sys.modules, cadquery=cq),
                     patch.object(cad, "backend_status", return_value={"cadquery": True})):
            mock.start()
            self.addCleanup(mock.stop)
        return cq

    def test_step_delegates_and_publishes_receipt(self):
        backend = self.mock_backend()
        sample = (b"ISO-10303-21;\nHEADER;\nFILE_SCHEMA(('TEST'));\nENDSEC;\nDATA;\n"
                  b"#1 = MANIFOLD_SOLID_BREP('',#2);\nENDSEC;\nEND-ISO-10303-21;\n")
        backend.exporters.export.side_effect = lambda shape, path, exportType: Path(path).write_bytes(sample)
        result = self.export()
        assert result["ok"], result
        shape = backend.Solid.makeCylinder.return_value.cut.return_value.clean.return_value
        args, kwargs = backend.exporters.export.call_args
        assert args[0] is shape and kwargs == {"exportType": "STEP"}
        assert not Path(args[1]).exists()
        target = self.root / "exports" / "ring.step"
        assert Path(result["path"]) == target and target.read_bytes() == sample
        assert result["sha256"] == hashlib.sha256(sample).hexdigest()
        assert result["size_bytes"] == len(sample)
        assert result["backend"] == "cadquery" and result["format"] == "step"
        assert not list(self.root.rglob("*.step-plan.json"))


    def test_missing_cadquery(self):
        with patch.object(cad, "backend_status", return_value={"cadquery": False}):
            result = self.export()
        assert result["status"] == 503 and result["error"]["code"] == "backend_unavailable"
        assert "backend_install" in result["error"]["hint"]
        assert not list(self.root.rglob("*.step*"))


    def test_isolated_runtime_without_cadquery(self):
        runtime = self.root / "runtime" / "cadquery" / "venv"
        venv.create(runtime, with_pip=False)
        with patch.object(cad, "backend_status", return_value={"cadquery": False}):
            result = self.export()
        self.assertEqual(result["status"], 503, result)
        self.assertIn("backend_install", result["error"]["hint"])
        self.assertFalse(list(self.root.rglob("*.step*")))

    def test_empty_shape_never_reaches_step_writer(self):
        backend = self.mock_backend()
        shape = backend.Solid.makeCylinder.return_value.cut.return_value.clean.return_value
        shape.Solids.return_value = []
        result = self.export()
        self.assertEqual(result["status"], 422, result)
        self.assertEqual(result["error"]["code"], "step_export_failed")
        self.assertTrue(result["error"]["hint"])
        backend.exporters.export.assert_not_called()
        self.assertFalse(list(self.root.rglob("*.step*")))

    def test_step_failure_preserves_previous_export(self):
        for failure in ("geometry", "partial", "invalid"):
            with self.subTest(failure=failure):
                self.check_failure(failure)

    def check_failure(self, failure):
        backend = self.mock_backend()
        target = self.root / "exports" / "ring.step"
        target.parent.mkdir(exist_ok=True)
        target.write_bytes(b"previous")

        def write(shape, path, exportType):
            Path(path).write_bytes(b"ISO-10303-21;\nEND-ISO-10303-21;")
            if failure == "partial":
                raise RuntimeError("writer failed")

        if failure == "geometry":
            backend.Solid.makeCylinder.side_effect = ValueError("bad dimensions")
        backend.exporters.export.side_effect = write
        result = self.export()
        assert result["status"] == 422 and result["error"]["code"] == "step_export_failed"
        assert result["error"]["hint"]
        assert target.read_bytes() == b"previous"
        assert list(self.root.rglob("*.step*")) == [target]


    def test_step_round_trip(self):
        try:
            import cadquery as cq
        except ModuleNotFoundError:
            self.skipTest("CadQuery unavailable")
        result = self.export()
        assert result["ok"], result
        shape = cq.importers.importStep(result["path"]).val()
        assert shape.isValid() and shape.Volume() > 0


if __name__ == "__main__":
    unittest.main()
