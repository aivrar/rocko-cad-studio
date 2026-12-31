"""Pure-Python BOM, filament/resin mass, print-time & metric tolerance estimator."""

from __future__ import annotations

import math

MATERIAL_ORDER = (
    "PLA",
    "PETG",
    "ABS",
    "ASA",
    "TPU",
    "Resin_Standard",
    "Resin_Tough",
)

MATERIAL_PRESETS = {
    "PLA": {
        "material": "PLA",
        "process": "FDM",
        "density_g_cm3": 1.24,
        "cost_per_kg_usd": 22.0,
        "speed_factor": 1.00,
        "nozzle_temp_c": 210,
        "bed_temp_c": 60,
        "shrinkage_pct": 0.3,
        "waste_factor": 1.05,
    },
    "PETG": {
        "material": "PETG",
        "process": "FDM",
        "density_g_cm3": 1.27,
        "cost_per_kg_usd": 26.0,
        "speed_factor": 0.85,
        "nozzle_temp_c": 240,
        "bed_temp_c": 80,
        "shrinkage_pct": 0.4,
        "waste_factor": 1.05,
    },
    "ABS": {
        "material": "ABS",
        "process": "FDM",
        "density_g_cm3": 1.04,
        "cost_per_kg_usd": 25.0,
        "speed_factor": 0.88,
        "nozzle_temp_c": 250,
        "bed_temp_c": 100,
        "shrinkage_pct": 0.8,
        "waste_factor": 1.06,
    },
    "ASA": {
        "material": "ASA",
        "process": "FDM",
        "density_g_cm3": 1.07,
        "cost_per_kg_usd": 32.0,
        "speed_factor": 0.85,
        "nozzle_temp_c": 255,
        "bed_temp_c": 105,
        "shrinkage_pct": 0.6,
        "waste_factor": 1.06,
    },
    "TPU": {
        "material": "TPU",
        "process": "FDM",
        "density_g_cm3": 1.21,
        "cost_per_kg_usd": 36.0,
        "speed_factor": 0.55,
        "nozzle_temp_c": 225,
        "bed_temp_c": 50,
        "shrinkage_pct": 0.4,
        "waste_factor": 1.05,
    },
    "Resin_Standard": {
        "material": "Resin_Standard",
        "process": "SLA",
        "density_g_cm3": 1.12,
        "cost_per_kg_usd": 38.0,
        "speed_factor": 1.00,
        "nozzle_temp_c": 0,
        "bed_temp_c": 0,
        "shrinkage_pct": 1.5,
        "waste_factor": 1.08,
    },
    "Resin_Tough": {
        "material": "Resin_Tough",
        "process": "SLA",
        "density_g_cm3": 1.18,
        "cost_per_kg_usd": 58.0,
        "speed_factor": 0.82,
        "nozzle_temp_c": 0,
        "bed_temp_c": 0,
        "shrinkage_pct": 1.2,
        "waste_factor": 1.08,
    },
}

LAYER_HEIGHTS_MM = (0.12, 0.16, 0.20, 0.28)
NOZZLE_LINE_WIDTH_MM = 0.42

# ISO 273 metric fastener clearance + practical 3D-printed press/slip/loose fit holes (M2..M8)
METRIC_FASTENERS = (
    {
        "size": "M2",
        "nominal_mm": 2.0,
        "pitch_mm": 0.40,
        "tap_drill_mm": 1.60,
        "heat_set_insert_hole_mm": 3.20,
        "clearance_close_mm": 2.20,
        "clearance_normal_mm": 2.40,
        "clearance_loose_mm": 2.60,
        "shcs_head_dia_mm": 3.80,
        "cbore_dia_mm": 4.40,
        "press_fit_hole_mm": 2.05,
        "slip_fit_hole_mm": 2.20,
        "loose_fit_hole_mm": 2.45,
    },
    {
        "size": "M2.5",
        "nominal_mm": 2.5,
        "pitch_mm": 0.45,
        "tap_drill_mm": 2.05,
        "heat_set_insert_hole_mm": 3.80,
        "clearance_close_mm": 2.70,
        "clearance_normal_mm": 2.90,
        "clearance_loose_mm": 3.10,
        "shcs_head_dia_mm": 4.50,
        "cbore_dia_mm": 5.10,
        "press_fit_hole_mm": 2.55,
        "slip_fit_hole_mm": 2.70,
        "loose_fit_hole_mm": 2.95,
    },
    {
        "size": "M3",
        "nominal_mm": 3.0,
        "pitch_mm": 0.50,
        "tap_drill_mm": 2.50,
        "heat_set_insert_hole_mm": 4.00,
        "clearance_close_mm": 3.20,
        "clearance_normal_mm": 3.40,
        "clearance_loose_mm": 3.60,
        "shcs_head_dia_mm": 5.50,
        "cbore_dia_mm": 6.00,
        "press_fit_hole_mm": 3.05,
        "slip_fit_hole_mm": 3.20,
        "loose_fit_hole_mm": 3.50,
    },
    {
        "size": "M4",
        "nominal_mm": 4.0,
        "pitch_mm": 0.70,
        "tap_drill_mm": 3.30,
        "heat_set_insert_hole_mm": 5.60,
        "clearance_close_mm": 4.30,
        "clearance_normal_mm": 4.50,
        "clearance_loose_mm": 4.80,
        "shcs_head_dia_mm": 7.00,
        "cbore_dia_mm": 7.60,
        "press_fit_hole_mm": 4.05,
        "slip_fit_hole_mm": 4.25,
        "loose_fit_hole_mm": 4.55,
    },
    {
        "size": "M5",
        "nominal_mm": 5.0,
        "pitch_mm": 0.80,
        "tap_drill_mm": 4.20,
        "heat_set_insert_hole_mm": 6.40,
        "clearance_close_mm": 5.30,
        "clearance_normal_mm": 5.50,
        "clearance_loose_mm": 5.80,
        "shcs_head_dia_mm": 8.50,
        "cbore_dia_mm": 9.20,
        "press_fit_hole_mm": 5.05,
        "slip_fit_hole_mm": 5.25,
        "loose_fit_hole_mm": 5.60,
    },
    {
        "size": "M6",
        "nominal_mm": 6.0,
        "pitch_mm": 1.00,
        "tap_drill_mm": 5.00,
        "heat_set_insert_hole_mm": 8.00,
        "clearance_close_mm": 6.40,
        "clearance_normal_mm": 6.60,
        "clearance_loose_mm": 7.00,
        "shcs_head_dia_mm": 10.00,
        "cbore_dia_mm": 10.80,
        "press_fit_hole_mm": 6.05,
        "slip_fit_hole_mm": 6.30,
        "loose_fit_hole_mm": 6.65,
    },
    {
        "size": "M8",
        "nominal_mm": 8.0,
        "pitch_mm": 1.25,
        "tap_drill_mm": 6.80,
        "heat_set_insert_hole_mm": 9.60,
        "clearance_close_mm": 8.40,
        "clearance_normal_mm": 9.00,
        "clearance_loose_mm": 10.00,
        "shcs_head_dia_mm": 13.00,
        "cbore_dia_mm": 14.00,
        "press_fit_hole_mm": 8.05,
        "slip_fit_hole_mm": 8.30,
        "loose_fit_hole_mm": 8.70,
    },
)

FIT_TOLERANCES_MM = {
    "fdm": {
        "press_fit": {
            "radial_clearance_mm": 0.05,
            "diametral_clearance_mm": 0.10,
            "notes": "Tight friction / light mallet fit for calibrated 0.4 mm FDM nozzle.",
        },
        "slip_fit": {
            "radial_clearance_mm": 0.15,
            "diametral_clearance_mm": 0.30,
            "notes": "Smooth hand-assembled sliding or locating fit.",
        },
        "loose_fit": {
            "radial_clearance_mm": 0.25,
            "diametral_clearance_mm": 0.50,
            "notes": "Free-moving hinge, snap lid, or cross-printer clearance.",
        },
    },
    "sla_resin": {
        "press_fit": {
            "radial_clearance_mm": 0.025,
            "diametral_clearance_mm": 0.05,
            "notes": "Precision friction fit after UV post-cure.",
        },
        "slip_fit": {
            "radial_clearance_mm": 0.075,
            "diametral_clearance_mm": 0.15,
            "notes": "Smooth sliding fit for MSLA/SLA cured resin.",
        },
        "loose_fit": {
            "radial_clearance_mm": 0.15,
            "diametral_clearance_mm": 0.30,
            "notes": "Generous free-running clearance for cured resin assemblies.",
        },
    },
}


def mesh_surface_area_cm2(geometry) -> float:
    """Compute closed/open triangle mesh surface area in cm^2 (vertices are in mm)."""
    area_mm2 = 0.0
    verts = geometry.vertices
    for i, j, k in geometry.faces:
        ax, ay, az = verts[i]
        bx, by, bz = verts[j]
        cx, cy, cz = verts[k]
        ux, uy, uz = bx - ax, by - ay, bz - az
        vx, vy, vz = cx - ax, cy - ay, cz - az
        nx = uy * vz - uz * vy
        ny = uz * vx - ux * vz
        nz = ux * vy - uy * vx
        area_mm2 += 0.5 * math.hypot(nx, ny, nz)
    return round(area_mm2 / 100.0, 4)


def format_duration(minutes: float) -> str:
    total_min = max(1, int(round(minutes)))
    hours, rem = divmod(total_min, 60)
    if hours > 0:
        return f"{hours}h {rem:02d}m"
    return f"{rem}m"


def _effective_volume_cm3(
    solid_cm3: float,
    surface_area_cm2: float,
    infill_percent: float,
    wall_loops: int,
    process: str,
) -> tuple[float, float, float]:
    """Return (effective_volume_cm3, shell_volume_cm3, infill_volume_cm3)."""
    if solid_cm3 <= 0:
        return 0.0, 0.0, 0.0
    infill_frac = max(0.0, min(1.0, infill_percent / 100.0))
    if process == "SLA":
        if infill_frac >= 0.999:
            return solid_cm3, solid_cm3, 0.0
        # Hollowed resin shell (~2.0 mm wall thickness)
        shell_cm3 = min(solid_cm3, surface_area_cm2 * 0.20 * 0.65)
        interior_cm3 = max(0.0, solid_cm3 - shell_cm3)
        infill_cm3 = interior_cm3 * infill_frac
        return shell_cm3 + infill_cm3, shell_cm3, infill_cm3

    # FDM perimeter shell + top/bottom skin approximation
    shell_thickness_cm = (max(1, wall_loops) * NOZZLE_LINE_WIDTH_MM) / 10.0
    shell_cm3 = min(solid_cm3, surface_area_cm2 * shell_thickness_cm * 0.65)
    interior_cm3 = max(0.0, solid_cm3 - shell_cm3)
    infill_cm3 = interior_cm3 * infill_frac
    return shell_cm3 + infill_cm3, shell_cm3, infill_cm3


def _estimate_print_minutes(
    effective_cm3: float,
    height_mm: float,
    layer_height_mm: float,
    preset: dict,
    quantity: int,
) -> tuple[float, int]:
    """Estimate single-batch print time (minutes) and Z layer count."""
    # Decimal multiples such as 1.08 / 0.12 can land one ULP above an integer.
    layers = max(1, math.ceil(math.nextafter(height_mm / layer_height_mm, 0.0)))
    if preset["process"] == "SLA":
        # Resin exposure depends on Z height + batch peel overhead (scales lightly with qty on one plate)
        bottom_layers = min(6, layers)
        normal_layers = max(0, layers - bottom_layers)
        exposure_s = 2.6 / preset["speed_factor"]
        lift_s = 4.6
        plate_time_s = bottom_layers * 28.0 + normal_layers * (exposure_s + lift_s) + 180.0
        # Multiple batches if qty > 4 on typical MSLA plate
        batches = max(1, int(math.ceil(quantity / 4.0)))
        return round((plate_time_s * batches) / 60.0, 1), layers

    # FDM physics: extrusion path length / linear speed + per-layer travel overhead + warmup
    total_mm3 = effective_cm3 * 1000.0 * quantity
    cross_section_mm2 = NOZZLE_LINE_WIDTH_MM * layer_height_mm
    path_mm = total_mm3 / max(0.01, cross_section_mm2)
    # Effective average extrusion speed (mm/s) considering acceleration & outer walls
    eff_speed_mm_s = 46.0 * preset["speed_factor"] * (0.90 if layer_height_mm <= 0.16 else 1.0)
    extrusion_s = path_mm / max(5.0, eff_speed_mm_s)
    travel_overhead_s = layers * (1.8 + 0.45 * min(quantity, 10))
    warmup_s = 210.0
    return round((extrusion_s + travel_overhead_s + warmup_s) / 60.0, 1), layers


def estimate_bom(
    *,
    source: str,
    bounding_box_mm: tuple[float, float, float],
    solid_volume_cm3: float,
    surface_area_cm2: float,
    material: str = "PLA",
    layer_height_mm: float = 0.20,
    infill_percent: float = 20.0,
    wall_loops: int = 3,
    quantity: int = 1,
    cost_per_kg_usd: float | None = None,
    fastener_sizes: list[str] | None = None,
    items: list[dict] | None = None,
) -> dict:
    """Compute BOM volume, material mass/cost across all 7 presets, print times, and M2..M8 tolerances."""
    if material not in MATERIAL_PRESETS:
        raise ValueError(f"Unsupported material '{material}'.")
    bx, by, bz = bounding_box_mm
    bbox_vol_cm3 = bx * by * bz / 1000.0
    solid_cm3 = solid_volume_cm3
    surf_cm2 = surface_area_cm2
    fill_ratio_pct = round(min(100.0, solid_cm3 / bbox_vol_cm3 * 100.0), 2)

    selected_preset = MATERIAL_PRESETS[material]
    sel_price_kg = float(cost_per_kg_usd) if cost_per_kg_usd is not None else selected_preset["cost_per_kg_usd"]
    material_comparison = []
    for mat_name in MATERIAL_ORDER:
        preset = MATERIAL_PRESETS[mat_name]
        eff_cm3, shell_cm3, infill_cm3 = _effective_volume_cm3(
            solid_cm3, surf_cm2, infill_percent, wall_loops, preset["process"]
        )
        price_kg = sel_price_kg if (mat_name == material and cost_per_kg_usd is not None) else preset["cost_per_kg_usd"]
        unit_g = eff_cm3 * preset["density_g_cm3"] * preset["waste_factor"]
        tot_g = unit_g * quantity
        mins, layers = _estimate_print_minutes(eff_cm3, bz, layer_height_mm, preset, quantity)
        metrics = {
            "effective_volume_cm3": round(eff_cm3, 12),
            "unit_weight_g": round(unit_g, 12),
            "total_weight_g": round(tot_g, 12),
            "unit_cost_usd": round(unit_g * price_kg / 1000, 12),
            "total_cost_usd": round(tot_g * price_kg / 1000, 12),
            "print_time_minutes": mins,
            "print_time_formatted": format_duration(mins),
        }
        if mat_name == material:
            sel_eff_cm3 = eff_cm3
            estimate = {
                **metrics,
                "shell_volume_cm3": round(shell_cm3, 12),
                "infill_volume_cm3": round(infill_cm3, 12),
                "layer_count": layers,
            }
        material_comparison.append(
            {
                "material": mat_name,
                "process": preset["process"],
                "density_g_cm3": preset["density_g_cm3"],
                "cost_per_kg_usd": price_kg,
                **metrics,
                "nozzle_temp_c": preset["nozzle_temp_c"],
                "bed_temp_c": preset["bed_temp_c"],
                "shrinkage_pct": preset["shrinkage_pct"],
            }
        )

    print_time_by_layer_height = []
    for lh in LAYER_HEIGHTS_MM:
        mins, lcount = _estimate_print_minutes(sel_eff_cm3, bz, lh, selected_preset, quantity)
        quality_label = {
            0.12: "Fine Detail",
            0.16: "Quality",
            0.20: "Standard",
            0.28: "Draft / Fast",
        }[lh]
        print_time_by_layer_height.append(
            {
                "layer_height_mm": lh,
                "quality": quality_label,
                "layer_count": lcount,
                "print_time_minutes": mins,
                "print_time_formatted": format_duration(mins),
            }
        )

    if fastener_sizes:
        wanted = set(fastener_sizes)
        fasteners = [dict(row) for row in METRIC_FASTENERS if row["size"] in wanted]
    else:
        fasteners = [dict(row) for row in METRIC_FASTENERS]

    return {
        "source": source,
        "units": "mm",
        "quantity": quantity,
        "bounding_box_mm": [round(v, 12) for v in bounding_box_mm],
        "bounding_volume_cm3": round(bbox_vol_cm3, 12),
        "solid_volume_cm3": round(solid_cm3, 12),
        "surface_area_cm2": round(surf_cm2, 12),
        "bounding_fill_ratio_pct": fill_ratio_pct,
        "settings": {
            "material": material,
            "process": selected_preset["process"],
            "layer_height_mm": round(float(layer_height_mm), 2),
            "infill_percent": round(float(infill_percent), 1),
            "wall_loops": int(wall_loops),
            "cost_per_kg_usd": sel_price_kg,
            "waste_factor": selected_preset["waste_factor"],
        },
        "estimate": estimate,
        "material_comparison": material_comparison,
        "print_time_by_layer_height": print_time_by_layer_height,
        "fastener_tolerances": fasteners,
        "fit_tolerances_mm": FIT_TOLERANCES_MM,
        "items": items if items is not None else [],
    }
