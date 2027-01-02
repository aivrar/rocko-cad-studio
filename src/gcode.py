"""Real G-code parser and manufacturing toolpath inspector."""
from __future__ import annotations

import math
import re
from typing import Any

import bom as bom_mod
from storage import CadError

FILAMENT_DIAMETER_MM = 1.75
_TOKEN_RE = re.compile(r"([A-Za-z])([-+]?(?:\d+(?:\.\d*)?|\.\d+))")
_LAYER_COMMENT_RE = re.compile(r"^;\s*LAYER\s*:\s*(\d+)\b", re.IGNORECASE)
_LINE_WIDTH_COMMENT_RE = re.compile(r"^;\s*LINE_WIDTH\s*:\s*([0-9]+(?:\.[0-9]+)?)\b", re.IGNORECASE)
_KNOWN_NON_MOTION_G = frozenset({4, 10, 11, 17, 18, 19, 20, 21, 28, 90, 91, 92})


def _format_duration(seconds: float) -> str:
    total_s = max(1, int(round(seconds)))
    hours, rem = divmod(total_s, 3600)
    mins, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}h {mins:02d}m {secs:02d}s"
    if mins > 0:
        return f"{mins}m {secs:02d}s"
    return f"{secs}s"


def _arc_geometry_2d(
    su: float,
    sv: float,
    eu: float,
    ev: float,
    clockwise: bool,
    i_off: float | None,
    j_off: float | None,
    r_param: float | None,
    unit_scale: float,
) -> tuple[float, float, float, float, float, list[tuple[float, float]]]:
    """Compute exact 2D arc length, UV extrema, and polyline points for G2/G3 on G17/G18/G19 (H13)."""
    if i_off is not None or j_off is not None:
        cu = su + (i_off or 0.0) * unit_scale
        cv = sv + (j_off or 0.0) * unit_scale
        r = math.hypot(su - cu, sv - cv)
    elif r_param is not None:
        r_signed = r_param * unit_scale
        r = abs(r_signed)
        du, dv = eu - su, ev - sv
        d = math.hypot(du, dv)
        if d < 1e-9 or r < 0.5 * d - 1e-6:
            return d, min(su, eu), min(sv, ev), max(su, eu), max(sv, ev), [(su, sv), (eu, ev)]
        h = math.sqrt(max(0.0, r * r - 0.25 * d * d))
        mu, mv = 0.5 * (su + eu), 0.5 * (sv + ev)
        uu, uv = -dv / d, du / d
        choose_left = (not clockwise and r_signed > 0) or (clockwise and r_signed < 0)
        sign = 1.0 if choose_left else -1.0
        cu = mu + sign * h * uu
        cv = mv + sign * h * uv
    else:
        d = math.hypot(eu - su, ev - sv)
        return d, min(su, eu), min(sv, ev), max(su, eu), max(sv, ev), [(su, sv), (eu, ev)]

    if r < 1e-7:
        d = math.hypot(eu - su, ev - sv)
        return d, min(su, eu), min(sv, ev), max(su, eu), max(sv, ev), [(su, sv), (eu, ev)]

    a0 = math.atan2(sv - cv, su - cu)
    a1 = math.atan2(ev - cv, eu - cu)
    same_end = math.hypot(eu - su, ev - sv) < 1e-6
    if clockwise:
        sweep = -math.tau if same_end else (a1 - a0)
        while sweep >= 0.0:
            sweep -= math.tau
    else:
        sweep = math.tau if same_end else (a1 - a0)
        while sweep <= 0.0:
            sweep += math.tau

    arc_len = r * abs(sweep)
    us = [su, eu]
    vs = [sv, ev]
    for k in range(-4, 5):
        ang = k * (math.pi * 0.5)
        if clockwise:
            if a0 + sweep <= ang <= a0:
                us.append(cu + r * math.cos(ang))
                vs.append(cv + r * math.sin(ang))
        else:
            if a0 <= ang <= a0 + sweep:
                us.append(cu + r * math.cos(ang))
                vs.append(cv + r * math.sin(ang))

    steps = max(2, min(24, int(math.ceil(abs(sweep) / (math.pi / 8.0)))))
    pts = [(cu + r * math.cos(a0 + sweep * i / steps), cv + r * math.sin(a0 + sweep * i / steps)) for i in range(steps + 1)]
    pts[0] = (su, sv)
    pts[-1] = (eu, ev)
    return arc_len, min(us), min(vs), max(us), max(vs), pts


def _arc_geometry_3d(
    mx: float,
    my: float,
    mz: float,
    nmx: float,
    nmy: float,
    nmz: float,
    clockwise: bool,
    arc_plane: str,
    params: dict[str, float],
    unit_scale: float,
) -> tuple[float, float, float, float, float, float, float, list[tuple[float, float]]]:
    """Compute exact 3D arc length, XYZ extrema, and XY preview points across G17 (XY), G18 (XZ), G19 (YZ)."""
    r_p = params.get("R")
    if arc_plane == "XZ":
        # G18 (ZX right-handed plane viewed from +Y): u=Z (K), v=X (I)
        alen, min_z, min_x, max_z, max_x, uv_pts = _arc_geometry_2d(
            mz, mx, nmz, nmx, clockwise, params.get("K"), params.get("I"), r_p, unit_scale
        )
        dist_3d = math.hypot(alen, nmy - my)
        xy_pts = [(v_x, my + (nmy - my) * (idx / max(1, len(uv_pts) - 1))) for idx, (_u_z, v_x) in enumerate(uv_pts)]
        return dist_3d, min_x, min(my, nmy), min_z, max_x, max(my, nmy), max_z, xy_pts
    if arc_plane == "YZ":
        # G19 (YZ plane viewed from +X): u=Y (J), v=Z (K)
        alen, min_y, min_z, max_y, max_z, uv_pts = _arc_geometry_2d(
            my, mz, nmy, nmz, clockwise, params.get("J"), params.get("K"), r_p, unit_scale
        )
        dist_3d = math.hypot(alen, nmx - mx)
        xy_pts = [(mx + (nmx - mx) * (idx / max(1, len(uv_pts) - 1)), u_y) for idx, (u_y, _v_z) in enumerate(uv_pts)]
        return dist_3d, min(mx, nmx), min_y, min_z, max(mx, nmx), max_y, max_z, xy_pts
    # Default G17 (XY plane): u=X (I), v=Y (J)
    alen, min_x, min_y, max_x, max_y, uv_pts = _arc_geometry_2d(
        mx, my, nmx, nmy, clockwise, params.get("I"), params.get("J"), r_p, unit_scale
    )
    dist_3d = math.hypot(alen, nmz - mz)
    return dist_3d, min_x, min_y, min(mz, nmz), max_x, max_y, max(mz, nmz), uv_pts


def inspect_gcode(
    text: str,
    *,
    material: str = "PLA",
    filament_diameter_mm: float = FILAMENT_DIAMETER_MM,
    bed_mm: list[float] | None = None,
    layer_start: int = 0,
    layer_limit: int = 50,
    preview_layer: int | None = None,
    max_preview_segments: int = 240,
) -> dict[str, Any]:
    """Parse FDM G-code and compute exact layer count, bounds, filament mass/cost, time, and checks."""
    if not isinstance(text, str) or not text.strip():
        raise CadError(400, "empty_gcode", "G-code content is empty.")
    if material not in bom_mod.MATERIAL_PRESETS:
        raise CadError(400, "invalid_material", f"Unsupported material '{material}'.")
    preset = bom_mod.MATERIAL_PRESETS[material]
    bed = [float(v) for v in (bed_mm or [220.0, 220.0, 250.0])]
    if len(bed) != 3 or any(v <= 0 for v in bed):
        raise CadError(400, "invalid_arguments", "bed_mm must have 3 positive mm dimensions.")

    unit_scale = 1.0  # G21 = mm, G20 = inches
    abs_xyz = True
    abs_e = True
    arc_plane = "XY"  # H13: G17=XY, G18=XZ, G19=YZ
    active_motion: str | None = None  # H13: modal G0/G1/G2/G3 motion

    # H14: Separate machine coordinates (mx, my, mz) from G92 logical offsets (off_x, off_y, off_z)
    mx = my = mz = 0.0
    off_x = off_y = off_z = 0.0
    e = 0.0
    feed_mm_min = 1800.0  # default 30 mm/s
    header_line_width_mm = 0.0

    min_x = min_y = min_z = float("inf")
    max_x = max_y = max_z = float("-inf")
    has_extrusion = False

    extrusion_moves = 0
    travel_moves = 0
    retraction_moves = 0
    extrusion_dist_mm = 0.0
    travel_dist_mm = 0.0
    filament_used_mm = 0.0
    total_time_s = 0.0

    layers_by_key: dict[int, dict[str, Any]] = {}
    layer_order: list[int] = []
    current_layer_idx: int | None = None
    saw_layer_comments = False
    z_to_layer_idx: dict[int, int] = {}
    pending_travel_before_layer = 0
    pending_retract_before_layer = 0
    unsupported_commands: list[str] = []
    unsupported_seen: set[str] = set()

    preview_segments: list[dict[str, Any]] = []

    def ensure_layer(idx: int, z_val: float) -> dict[str, Any]:
        if idx not in layers_by_key:
            layers_by_key[idx] = {
                "index": idx,
                "z_mm": round(z_val, 4),
                "extrusion_moves": 0,
                "travel_moves": 0,
                "retraction_moves": 0,
                "filament_mm": 0.0,
                "min_x": float("inf"),
                "min_y": float("inf"),
                "max_x": float("-inf"),
                "max_y": float("-inf"),
            }
            layer_order.append(idx)
        return layers_by_key[idx]

    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        if stripped.startswith(";"):
            m_layer = _LAYER_COMMENT_RE.match(stripped)
            if m_layer:
                saw_layer_comments = True
                current_layer_idx = int(m_layer.group(1))
                # M15: create layer record immediately so initial travel/retract moves are tracked
                ensure_layer(current_layer_idx, mz)
                continue
            m_lw = _LINE_WIDTH_COMMENT_RE.match(stripped)
            if m_lw:
                lw_val = float(m_lw.group(1))
                if math.isfinite(lw_val) and 0.05 <= lw_val <= 5.0:
                    header_line_width_mm = lw_val
            continue

        # Strip inline comment and optional *checksum
        code_part = stripped.split(";", 1)[0].split("*", 1)[0].strip()
        if not code_part:
            continue
        tokens = _TOKEN_RE.findall(code_part)
        if not tokens:
            continue

        # H13: Strip optional leading N<line_number> token
        idx_tok = 0
        if tokens[0][0].upper() == "N":
            idx_tok = 1
        if idx_tok >= len(tokens):
            continue

        # Collect command tokens (G/M) and axis/parameter tokens on this line
        cmd_list: list[str] = []
        params: dict[str, float] = {}
        for letter, val_str in tokens[idx_tok:]:
            k = letter.upper()
            try:
                v = float(val_str)
            except ValueError:
                continue
            if not math.isfinite(v):
                continue
            if k in ("G", "M"):
                cmd_list.append(f"{k}{int(v)}")
            else:
                params[k] = v

        # Handle non-motion state commands present on the line
        motion_cmd: str | None = None
        skip_line = False
        for c in cmd_list:
            if c == "G17":
                arc_plane = "XY"
            elif c == "G18":
                arc_plane = "XZ"
            elif c == "G19":
                arc_plane = "YZ"
            elif c == "G20":
                unit_scale = 25.4
            elif c == "G21":
                unit_scale = 1.0
            elif c == "G90":
                abs_xyz = True
            elif c == "G91":
                abs_xyz = False
            elif c == "M82":
                abs_e = True
            elif c == "M83":
                abs_e = False
            elif c == "G28":
                # Home axes: reset machine position and G92 offset for homed axes
                home_all = not any(a in params for a in ("X", "Y", "Z"))
                if home_all or "X" in params:
                    mx = 0.0
                    off_x = 0.0
                if home_all or "Y" in params:
                    my = 0.0
                    off_y = 0.0
                if home_all or "Z" in params:
                    mz = 0.0
                    off_z = 0.0
                skip_line = True
            elif c == "G92":
                # H14: G92 sets logical coordinate offset without physically moving machine axes
                if "X" in params:
                    off_x = mx - params["X"] * unit_scale
                if "Y" in params:
                    off_y = my - params["Y"] * unit_scale
                if "Z" in params:
                    off_z = mz - params["Z"] * unit_scale
                if "E" in params:
                    e = params["E"] * unit_scale
                skip_line = True
            elif c in ("G0", "G1", "G2", "G3"):
                motion_cmd = c
                active_motion = c
            elif c.startswith("G"):
                g_num = int(c[1:])
                if g_num not in _KNOWN_NON_MOTION_G and c not in unsupported_seen:
                    unsupported_seen.add(c)
                    if len(unsupported_commands) < 16:
                        unsupported_commands.append(c)

        if skip_line:
            continue

        # H13: If line has no explicit command but carries motion params, use modal active_motion
        if motion_cmd is None:
            if cmd_list:
                continue  # M-code or state-only line (e.g. M104 S200)
            if active_motion in ("G0", "G1", "G2", "G3") and any(k in params for k in ("X", "Y", "Z", "E", "I", "J", "K", "R")):
                motion_cmd = active_motion
            else:
                continue

        if "F" in params and params["F"] > 0.0:
            feed_mm_min = params["F"] * unit_scale

        # Compute target machine coordinates from logical params + G92 offsets
        if "X" in params:
            nmx = (params["X"] * unit_scale + off_x) if abs_xyz else (mx + params["X"] * unit_scale)
        else:
            nmx = mx
        if "Y" in params:
            nmy = (params["Y"] * unit_scale + off_y) if abs_xyz else (my + params["Y"] * unit_scale)
        else:
            nmy = my
        if "Z" in params:
            nmz = (params["Z"] * unit_scale + off_z) if abs_xyz else (mz + params["Z"] * unit_scale)
        else:
            nmz = mz

        de = 0.0
        if "E" in params:
            ev = params["E"] * unit_scale
            if abs_e:
                de = ev - e
                e = ev
            else:
                de = ev
                e += ev

        dx, dy, dz = nmx - mx, nmy - my, nmz - mz
        is_arc = motion_cmd in ("G2", "G3")
        arc_pts: list[tuple[float, float]] = []
        if is_arc:
            dist_xyz, seg_min_x, seg_min_y, seg_min_z, seg_max_x, seg_max_y, seg_max_z, arc_pts = _arc_geometry_3d(
                mx, my, mz, nmx, nmy, nmz, motion_cmd == "G2", arc_plane, params, unit_scale
            )
            is_spatial_move = dist_xyz > 1e-6
            is_xy_move = is_spatial_move
        else:
            dist_xyz = math.sqrt(dx * dx + dy * dy + dz * dz)
            seg_min_x, seg_max_x = min(mx, nmx), max(mx, nmx)
            seg_min_y, seg_max_y = min(my, nmy), max(my, nmy)
            seg_min_z, seg_max_z = min(mz, nmz), max(mz, nmz)
            is_xy_move = (dx * dx + dy * dy) > 1e-10
            is_spatial_move = dist_xyz > 1e-6

        speed_mm_s = max(1.0, feed_mm_min / 60.0)
        if dist_xyz > 0.0:
            total_time_s += dist_xyz / speed_mm_s
        elif abs(de) > 0.0:
            total_time_s += abs(de) / speed_mm_s

        if de < -1e-6:
            retraction_moves += 1
            if current_layer_idx is not None and current_layer_idx in layers_by_key:
                layers_by_key[current_layer_idx]["retraction_moves"] += 1
            elif not saw_layer_comments:
                pending_retract_before_layer += 1
        elif de > 1e-6 and is_spatial_move:
            has_extrusion = True
            extrusion_moves += 1
            extrusion_dist_mm += dist_xyz
            filament_used_mm += de

            if not saw_layer_comments:
                z_key = round(nmz * 1000)
                if z_key not in z_to_layer_idx:
                    z_to_layer_idx[z_key] = len(z_to_layer_idx)
                current_layer_idx = z_to_layer_idx[z_key]
            elif current_layer_idx is None:
                current_layer_idx = 0

            lrec = ensure_layer(current_layer_idx, nmz)
            if pending_travel_before_layer or pending_retract_before_layer:
                lrec["travel_moves"] += pending_travel_before_layer
                lrec["retraction_moves"] += pending_retract_before_layer
                pending_travel_before_layer = 0
                pending_retract_before_layer = 0
            lrec["z_mm"] = round(nmz, 4)
            lrec["extrusion_moves"] += 1
            lrec["filament_mm"] += de
            lrec["min_x"] = min(lrec["min_x"], seg_min_x)
            lrec["min_y"] = min(lrec["min_y"], seg_min_y)
            lrec["max_x"] = max(lrec["max_x"], seg_max_x)
            lrec["max_y"] = max(lrec["max_y"], seg_max_y)

            min_x = min(min_x, seg_min_x)
            min_y = min(min_y, seg_min_y)
            # H14: track BOTH start and end (and arc) Z extrema so sloped moves below bed fail fits_bed!
            min_z = min(min_z, seg_min_z)
            max_x = max(max_x, seg_max_x)
            max_y = max(max_y, seg_max_y)
            max_z = max(max_z, seg_max_z)

            if preview_layer is not None and current_layer_idx == preview_layer:
                if is_arc and len(arc_pts) >= 2:
                    for pi in range(len(arc_pts) - 1):
                        if len(preview_segments) >= max_preview_segments:
                            break
                        preview_segments.append({
                            "x0": round(arc_pts[pi][0], 3),
                            "y0": round(arc_pts[pi][1], 3),
                            "x1": round(arc_pts[pi + 1][0], 3),
                            "y1": round(arc_pts[pi + 1][1], 3),
                            "kind": "extrude",
                        })
                elif len(preview_segments) < max_preview_segments:
                    preview_segments.append({
                        "x0": round(mx, 3),
                        "y0": round(my, 3),
                        "x1": round(nmx, 3),
                        "y1": round(nmy, 3),
                        "kind": "extrude",
                    })
        elif dist_xyz > 1e-6:
            travel_moves += 1
            travel_dist_mm += dist_xyz
            if not saw_layer_comments and abs(dz) > 1e-4:
                z_key = round(nmz * 1000)
                if z_key not in z_to_layer_idx:
                    z_to_layer_idx[z_key] = len(z_to_layer_idx)
                current_layer_idx = z_to_layer_idx[z_key]
                ensure_layer(current_layer_idx, nmz)
            if current_layer_idx is not None and current_layer_idx in layers_by_key:
                layers_by_key[current_layer_idx]["travel_moves"] += 1
            elif not saw_layer_comments:
                pending_travel_before_layer += 1
            if (
                preview_layer is not None
                and current_layer_idx == preview_layer
                and is_xy_move
                and len(preview_segments) < max_preview_segments
            ):
                preview_segments.append({
                    "x0": round(mx, 3),
                    "y0": round(my, 3),
                    "x1": round(nmx, 3),
                    "y1": round(nmy, 3),
                    "kind": "travel",
                })

        mx, my, mz = nmx, nmy, nmz

    active_layers = [layers_by_key[i] for i in layer_order if layers_by_key[i]["extrusion_moves"] > 0]
    layer_count = len(active_layers)

    half_lw = 0.5 * header_line_width_mm
    if has_extrusion:
        tx_min, ty_min, tz_min = round(min_x, 4), round(min_y, 4), round(min_z, 4)
        tx_max, ty_max, tz_max = round(max_x, 4), round(max_y, 4), round(max_z, 4)
        t_size_x = round(max(0.0, tx_max - tx_min), 4)
        t_size_y = round(max(0.0, ty_max - ty_min), 4)
        # H14: always nonnegative Z span; if printing above bed Z=0, print height is tz_max
        t_size_z = round(max(0.0, tz_max if tz_min >= 0.0 else (tz_max - tz_min)), 4)

        # Physical printed envelope includes half extrusion width on each XY side when declared
        bx_min = round(min_x - half_lw, 4)
        by_min = round(min_y - half_lw, 4)
        bz_min = tz_min
        bx_max = round(max_x + half_lw, 4)
        by_max = round(max_y + half_lw, 4)
        bz_max = tz_max
        size_x = round(max(0.0, bx_max - bx_min), 4)
        size_y = round(max(0.0, by_max - by_min), 4)
        size_z = t_size_z
    else:
        tx_min = ty_min = tz_min = tx_max = ty_max = tz_max = 0.0
        t_size_x = t_size_y = t_size_z = 0.0
        bx_min = by_min = bz_min = bx_max = by_max = bz_max = 0.0
        size_x = size_y = size_z = 0.0

    area_mm2 = math.pi * (float(filament_diameter_mm) * 0.5) ** 2
    filament_cm3 = (filament_used_mm * area_mm2) / 1000.0
    filament_mass_g = filament_cm3 * preset["density_g_cm3"]
    est_cost_usd = (filament_mass_g / 1000.0) * preset["cost_per_kg_usd"]

    overhang_layers: list[int] = []
    for idx in range(1, len(active_layers)):
        prev_l = active_layers[idx - 1]
        curr_l = active_layers[idx]
        dz_l = max(0.05, curr_l["z_mm"] - prev_l["z_mm"])
        max_step = max(
            prev_l["min_x"] - curr_l["min_x"],
            curr_l["max_x"] - prev_l["max_x"],
            prev_l["min_y"] - curr_l["min_y"],
            curr_l["max_y"] - prev_l["max_y"],
        )
        if max_step > dz_l * 1.43 + 0.35:
            overhang_layers.append(curr_l["index"])

    # H14: validate ALL six axis bounds (including bz_min >= -0.5 and bz_max >= 0)
    fits_bed = (
        has_extrusion
        and bx_min >= -0.5
        and by_min >= -0.5
        and bz_min >= -0.5
        and bx_max <= bed[0] + 0.5
        and by_max <= bed[1] + 0.5
        and bz_max >= 0.0
        and bz_max <= bed[2] + 0.5
    )
    total_path = extrusion_dist_mm + travel_dist_mm
    travel_ratio_pct = round((travel_dist_mm / total_path) * 100.0, 2) if total_path > 0 else 0.0

    warnings: list[str] = []
    if not has_extrusion:
        warnings.append("No positive extrusion moves detected in G-code.")
    if has_extrusion and not fits_bed:
        warnings.append(f"Toolpath bounds exceed bed envelope {bed[0]}x{bed[1]}x{bed[2]} mm.")
    if overhang_layers:
        warnings.append(f"Potential unsupported overhang growth on {len(overhang_layers)} layer(s).")
    if travel_ratio_pct > 45.0:
        warnings.append(f"High non-printing travel ratio ({travel_ratio_pct:.1f}%).")
    if travel_moves > 10 and retraction_moves == 0:
        warnings.append("No retraction moves detected despite multiple travel moves.")
    if unsupported_commands:
        warnings.append(f"Skipped unsupported G-code commands: {', '.join(unsupported_commands)}.")

    start = max(0, int(layer_start))
    limit = max(1, min(200, int(layer_limit)))
    sliced_layers = active_layers[start : start + limit]
    public_layers = [
        {
            "index": lr["index"],
            "z_mm": lr["z_mm"],
            "extrusion_moves": lr["extrusion_moves"],
            "travel_moves": lr["travel_moves"],
            "retraction_moves": lr["retraction_moves"],
            "filament_mm": round(lr["filament_mm"], 3),
            "bbox_xy_mm": [
                round(lr["min_x"], 3),
                round(lr["min_y"], 3),
                round(lr["max_x"], 3),
                round(lr["max_y"], 3),
            ],
        }
        for lr in sliced_layers
    ]

    result: dict[str, Any] = {
        "units": "mm",
        "material": material,
        "layer_count": layer_count,
        "line_width_mm": round(header_line_width_mm, 4),
        "bounds_mm": {
            "min": [bx_min, by_min, bz_min],
            "max": [bx_max, by_max, bz_max],
            "size": [size_x, size_y, size_z],
        },
        "toolpath_bounds_mm": {
            "min": [tx_min, ty_min, tz_min],
            "max": [tx_max, ty_max, tz_max],
            "size": [t_size_x, t_size_y, t_size_z],
        },
        "filament_mm": round(filament_used_mm, 3),
        "filament_m": round(filament_used_mm / 1000.0, 4),
        "filament_cm3": round(filament_cm3, 4),
        "filament_mass_g": round(filament_mass_g, 4),
        "estimated_cost_usd": round(est_cost_usd, 4),
        "estimated_print_time_seconds": round(total_time_s, 1),
        "estimated_print_time_minutes": round(total_time_s / 60.0, 2),
        "estimated_print_time_formatted": _format_duration(total_time_s),
        "move_counts": {
            "extrusion": extrusion_moves,
            "travel": travel_moves,
            "retraction": retraction_moves,
            "total": extrusion_moves + travel_moves + retraction_moves,
        },
        "extrusion_distance_mm": round(extrusion_dist_mm, 3),
        "travel_distance_mm": round(travel_dist_mm, 3),
        "travel_ratio_pct": travel_ratio_pct,
        "checks": {
            "has_extrusion": has_extrusion,
            "fits_bed": fits_bed,
            "has_retractions": retraction_moves > 0,
            "overhang_layer_count": len(overhang_layers),
            "unsupported_command_count": len(unsupported_commands),
        },
        "unsupported_commands": unsupported_commands,
        "warnings": warnings,
        "layers": public_layers,
        "layers_has_more": (start + limit) < layer_count,
    }
    if preview_layer is not None:
        result["preview_layer"] = int(preview_layer)
        result["preview_segments"] = preview_segments
    return result
