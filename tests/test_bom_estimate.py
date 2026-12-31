"""Unit tests for bom_estimate and v0.3.4 BOM/Tolerance UI & contract checks."""

import json
import math
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from test_rocko_cad_studio import APP, cad

EXPECTED_MATERIALS = ["PLA", "PETG", "ABS", "ASA", "TPU", "Resin_Standard", "Resin_Tough"]
EXPECTED_LAYERS = [0.12, 0.16, 0.2, 0.28]
EXPECTED_FASTENERS = ["M2", "M2.5", "M3", "M4", "M5", "M6", "M8"]


class BomEstimateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="rocko_cad_bom_")
        self.addCleanup(self.temp.cleanup)
        self.context = {"data_dir": self.temp.name, "workspace_root": self.temp.name}

    def call_tool(self, tool, arguments=None, context=None):
        res = cad.invoke(tool, {} if arguments is None else arguments, self.context if context is None else context)
        self.assertLess(len(json.dumps(res, ensure_ascii=False).encode("utf-8")), 36_000)
        return res

    def test_bom_estimate_saved_part_all_materials_layers_and_fasteners(self):
        created = self.call_tool("part_create", {"template": "planetary_flange", "name": "Servo Housing"})
        self.assertTrue(created["ok"], created)
        part = created["part"]

        res = self.call_tool(
            "bom_estimate",
            {
                "part_id": part["part_id"],
                "material": "PETG",
                "layer_height_mm": 0.16,
                "infill_percent": 25,
                "quantity": 2,
            },
        )
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["part_id"], part["part_id"])
        self.assertEqual(res["revision"], 1)
        self.assertEqual(res["units"], "mm")
        self.assertEqual(res["quantity"], 2)
        self.assertGreater(res["bounding_volume_cm3"], res["solid_volume_cm3"])
        self.assertAlmostEqual(res["solid_volume_cm3"], part["mesh_stats"]["volume_cm3"], places=3)
        self.assertGreater(res["surface_area_cm2"], 0)

        est = res["estimate"]
        self.assertGreater(est["unit_weight_g"], 0)
        self.assertAlmostEqual(est["total_weight_g"], est["unit_weight_g"] * 2, places=2)
        self.assertGreater(est["unit_cost_usd"], 0)
        self.assertAlmostEqual(est["total_cost_usd"], est["unit_cost_usd"] * 2, places=2)
        self.assertGreater(est["print_time_minutes"], 0)
        self.assertGreater(est["layer_count"], 0)

        # All 7 material presets present and ordered
        mats = res["material_comparison"]
        self.assertEqual([m["material"] for m in mats], EXPECTED_MATERIALS)
        by_mat = {m["material"]: m for m in mats}
        self.assertEqual(by_mat["Resin_Standard"]["process"], "SLA")
        self.assertEqual(by_mat["Resin_Tough"]["process"], "SLA")
        self.assertGreater(by_mat["Resin_Tough"]["total_cost_usd"], by_mat["Resin_Standard"]["total_cost_usd"])
        self.assertGreater(by_mat["PETG"]["unit_weight_g"], by_mat["ABS"]["unit_weight_g"])

        # All 4 layer heights present and print time strictly decreases with thicker layers
        lh_rows = res["print_time_by_layer_height"]
        self.assertEqual([row["layer_height_mm"] for row in lh_rows], EXPECTED_LAYERS)
        times = [row["print_time_minutes"] for row in lh_rows]
        self.assertGreater(times[0], times[1])
        self.assertGreater(times[1], times[2])
        self.assertGreater(times[2], times[3])

        # Complete M2..M8 metric fastener clearance & press/slip/loose tolerance table
        fasteners = res["fastener_tolerances"]
        self.assertEqual([f["size"] for f in fasteners], EXPECTED_FASTENERS)
        for row in fasteners:
            self.assertLess(row["tap_drill_mm"], row["nominal_mm"])
            self.assertLess(row["nominal_mm"], row["clearance_close_mm"])
            self.assertLess(row["clearance_close_mm"], row["clearance_normal_mm"])
            self.assertLess(row["clearance_normal_mm"], row["clearance_loose_mm"])
            self.assertLess(row["press_fit_hole_mm"], row["slip_fit_hole_mm"])
            self.assertLess(row["slip_fit_hole_mm"], row["loose_fit_hole_mm"])
            self.assertGreater(row["cbore_dia_mm"], row["shcs_head_dia_mm"])

        self.assertIn("fdm", res["fit_tolerances_mm"])
        self.assertIn("sla_resin", res["fit_tolerances_mm"])

    def test_bom_infill_monotonicity_resin_modes_and_assembly(self):
        p1 = self.call_tool("part_create", {"template": "enclosure"})["part"]
        p2 = self.call_tool("part_create", {"template": "l_bracket"})["part"]

        # Higher infill increases weight and print time
        low = self.call_tool("bom_estimate", {"part_id": p1["part_id"], "material": "PLA", "infill_percent": 10})
        high = self.call_tool("bom_estimate", {"part_id": p1["part_id"], "material": "PLA", "infill_percent": 80})
        self.assertTrue(low["ok"] and high["ok"])
        self.assertGreater(high["estimate"]["unit_weight_g"], low["estimate"]["unit_weight_g"])
        self.assertGreater(high["estimate"]["print_time_minutes"], low["estimate"]["print_time_minutes"])

        # Resin_Tough SLA mode
        resin = self.call_tool(
            "bom_estimate",
            {"part_id": p1["part_id"], "material": "Resin_Tough", "layer_height_mm": 0.12, "infill_percent": 100},
        )
        self.assertTrue(resin["ok"], resin)
        self.assertEqual(resin["settings"]["process"], "SLA")
        self.assertGreater(resin["estimate"]["unit_weight_g"], 0)

        # Multi-part assembly estimate sums both parts
        asm = self.call_tool(
            "bom_estimate",
            {"assembly_part_ids": [p1["part_id"], p2["part_id"]], "material": "ASA", "fastener_sizes": ["M3", "M5"]},
        )
        self.assertTrue(asm["ok"], asm)
        self.assertEqual(len(asm["items"]), 2)
        self.assertAlmostEqual(asm["bounding_box_mm"][0], sum(i["bounding_box_mm"][0] for i in asm["items"]))
        expected_solid = p1["mesh_stats"]["volume_cm3"] + p2["mesh_stats"]["volume_cm3"]
        self.assertAlmostEqual(asm["solid_volume_cm3"], expected_solid, places=3)
        self.assertEqual([f["size"] for f in asm["fastener_tolerances"]], ["M3", "M5"])

    def test_tiny_batch_preserves_volume_mass_cost_and_layers(self):
        for material in EXPECTED_MATERIALS:
            with self.subTest(material=material):
                report = self.call_tool("bom_estimate", {
                    "bounding_box_mm": [0.1] * 3, "material": material,
                    "quantity": 1000, "layer_height_mm": 0.12, "cost_per_kg_usd": 1000,
                }, dict(self.context, read_only=True))
                self.assertEqual(report["bounding_volume_cm3"], 1e-6)
                self.assertEqual(report["solid_volume_cm3"], 3.5e-7)
                self.assertEqual(report["bounding_fill_ratio_pct"], 35)
                est = report["estimate"]
                self.assertEqual(est["layer_count"], 1)
                row = next(r for r in report["material_comparison"] if r["material"] == material)
                grams = 3.5e-4 * row["density_g_cm3"] * report["settings"]["waste_factor"]
                self.assertAlmostEqual(est["total_weight_g"], grams, places=11)
                self.assertAlmostEqual(est["total_cost_usd"], grams, places=11)
                for key in ("unit_weight_g", "unit_cost_usd", "total_weight_g", "total_cost_usd"):
                    self.assertGreater(est[key], 0)
                    self.assertEqual(est[key], row[key])

    def test_layer_boundaries_and_maximum_box(self):
        for height, count in ((1.08, 9), (1.08001, 10)):
            report = self.call_tool("bom_estimate", {"bounding_box_mm": [1, 1, height], "layer_height_mm": 0.12})
            self.assertEqual(report["estimate"]["layer_count"], count)
        large = self.call_tool("bom_estimate", {"bounding_box_mm": [10000] * 3, "quantity": 1000})
        self.assertEqual(large["bounding_volume_cm3"], 1e9)
        for row in large["material_comparison"]:
            for key in ("total_weight_g", "total_cost_usd", "print_time_minutes"):
                self.assertTrue(math.isfinite(row[key]) and row[key] > 0)

    def test_bom_read_only_custom_dimensions_and_validation(self):
        # Strictly read-only: succeeds with read_only=True and never creates DB file
        ro_ctx = {"read_only": True, "data_dir": self.temp.name}
        ref = self.call_tool("bom_estimate", {}, ro_ctx)
        self.assertTrue(ref["ok"], ref)
        self.assertFalse((Path(self.temp.name) / "cad_studio.sqlite3").exists())

        custom = self.call_tool(
            "bom_estimate",
            {"bounding_box_mm": [100, 50, 20], "solid_volume_cm3": 42.5, "material": "TPU", "cost_per_kg_usd": 45.0},
            ro_ctx,
        )
        self.assertTrue(custom["ok"], custom)
        self.assertEqual(custom["bounding_volume_cm3"], 100.0)
        self.assertEqual(custom["solid_volume_cm3"], 42.5)
        self.assertEqual(custom["settings"]["cost_per_kg_usd"], 45.0)

        # Reject invalid combinations and bad values
        for bad_args in (
            {"material": "UNOBTAINIUM"},
            {"layer_height_mm": 0.35},
            {"infill_percent": 120},
            {"quantity": 0},
            {"bounding_box_mm": [10, 20]},
            {"bounding_box_mm": [0, 1, 1]},
            {"bounding_box_mm": [1, 1, 10001]},
            {"bounding_box_mm": [1, 1, 1], "solid_volume_cm3": 0.002},
            {"assembly_part_ids": ["../escape"]},
            {"template": "enclosure", "solid_volume_cm3": 10},
            {"assembly_part_ids": []},
            {"part_id": "nonexistent_part_id"},
        ):
            with self.subTest(bad_args=bad_args):
                bad = self.call_tool("bom_estimate", bad_args)
                self.assertFalse(bad["ok"], bad)

    @unittest.skipUnless(shutil.which("node"), "Node required for UI preview")
    def test_preview_layer_boundary_and_fastener_parity(self):
        js = (APP / "ui" / "app.js").read_text(encoding="utf-8")
        presets = js[js.index("const BOM_MATERIAL_PRESETS"):js.index("const CAD_ENGINES_CATALOG")]
        fallback = js[js.index("function formatBomMinutes"):js.index("function renderBomReport")]
        probe = """
        const dom = {bomLayerHeight: {value: '0.12'}};
        const state = {meshStatsOverride: {bbox_size: [10, 10, 1.08]}};
        console.log(JSON.stringify(computeLocalBomFallback()));
        """
        preview = json.loads(subprocess.check_output(["node", "-e", presets + fallback + probe]))
        self.assertEqual(preview["estimate"]["layer_count"], 9)
        rows = self.call_tool("bom_estimate")["fastener_tolerances"]
        self.assertEqual(len(preview["fastener_tolerances"]), len(rows))
        for local, server in zip(preview["fastener_tolerances"], rows):
            self.assertEqual(local, {key: server[key] for key in local})

    def test_ui_bom_panel_and_strict_csp(self):
        html = (APP / "ui" / "index.html").read_text(encoding="utf-8")
        app_js = (APP / "ui" / "app.js").read_text(encoding="utf-8")
        css = (APP / "ui" / "styles.css").read_text(encoding="utf-8")

        self.assertIn("BOM, Material Cost &amp; Tolerances", html)
        self.assertIn('id="btn-bom-estimate"', html)
        self.assertIn('id="bom-materials-tbody"', html)
        self.assertIn('id="bom-fasteners-tbody"', html)
        self.assertNotIn("<style", html.lower())
        self.assertNotRegex(html, r"\sstyle\s*=")
        self.assertNotRegex(html, r"\son[a-z]+\s*=")
        self.assertIn("'bom_estimate'", app_js)
        self.assertIn("tabular-nums", css)


if __name__ == "__main__":
    unittest.main()
