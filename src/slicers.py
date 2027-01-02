"""Deterministic pure-Python FDM layer slicer + optional OrcaSlicer/PrusaSlicer CLI adapter.

Strictly offline toolpath G-code generation only — machine operation and printer control
are explicitly outside the slicer workflow.
"""
from __future__ import annotations

from collections import defaultdict
import json
import math
from pathlib import Path
import shutil
import struct
from tempfile import TemporaryDirectory
from typing import Any

import bom as bom_mod
import exports as exports_mod
import mesh as mesh_mod
from rocko_core import safe_fs
from storage import CadError

FILAMENT_DIAMETER_MM = 1.75
FILAMENT_AREA_MM2 = math.pi * (FILAMENT_DIAMETER_MM * 0.5) ** 2

SLICER_PROFILES = {
    "draft_028": {
        "layer_height_mm": 0.28,
        "line_width_mm": 0.44,
        "wall_loops": 2,
        "infill_percent": 15.0,
        "top_layers": 3,
        "bottom_layers": 3,
        "print_speed_mm_s": 70.0,
        "travel_speed_mm_s": 160.0,
        "retraction_mm": 0.8,
        "retraction_speed_mm_s": 35.0,
    },
    "standard_020": {
        "layer_height_mm": 0.20,
        "line_width_mm": 0.42,
        "wall_loops": 2,
        "infill_percent": 20.0,
        "top_layers": 3,
        "bottom_layers": 3,
        "print_speed_mm_s": 60.0,
        "travel_speed_mm_s": 150.0,
        "retraction_mm": 0.8,
        "retraction_speed_mm_s": 35.0,
    },
    "quality_016": {
        "layer_height_mm": 0.16,
        "line_width_mm": 0.42,
        "wall_loops": 3,
        "infill_percent": 20.0,
        "top_layers": 4,
        "bottom_layers": 4,
        "print_speed_mm_s": 50.0,
        "travel_speed_mm_s": 140.0,
        "retraction_mm": 0.8,
        "retraction_speed_mm_s": 35.0,
    },
    "fine_012": {
        "layer_height_mm": 0.12,
        "line_width_mm": 0.40,
        "wall_loops": 3,
        "infill_percent": 25.0,
        "top_layers": 5,
        "bottom_layers": 5,
        "print_speed_mm_s": 42.0,
        "travel_speed_mm_s": 130.0,
        "retraction_mm": 0.8,
        "retraction_speed_mm_s": 35.0,
    },
}


def parse_stl_bytes(data: bytes) -> mesh_mod.Mesh:
    """Parse binary or ASCII STL bytes into a Mesh."""
    if not data or len(data) < 15:
        raise CadError(422, "invalid_stl", "STL input is empty or too short.")
    if len(data) >= 84:
        tri_count = struct.unpack("<I", data[80:84])[0]
        if 84 + tri_count * 50 == len(data) and tri_count > 0:
            m = mesh_mod.Mesh()
            off = 84
            for _ in range(tri_count):
                vals = struct.unpack_from("<12fH", data, off)
                off += 50
                a = (vals[3], vals[4], vals[5])
                b = (vals[6], vals[7], vals[8])
                c = (vals[9], vals[10], vals[11])
                m.triangle(a, b, c)
            return m

    try:
        text = data.decode("ascii", errors="ignore")
    except Exception as exc:
        raise CadError(422, "invalid_stl", "Could not decode STL file.") from exc
    m = mesh_mod.Mesh()
    verts: list[tuple[float, float, float]] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if line.lower().startswith("vertex "):
            parts = line.split()
            if len(parts) >= 4:
                try:
                    pt = (float(parts[1]), float(parts[2]), float(parts[3]))
                except ValueError:
                    continue
                if all(math.isfinite(v) for v in pt):
                    verts.append(pt)
                if len(verts) == 3:
                    m.triangle(verts[0], verts[1], verts[2])
                    verts.clear()
    if not m.faces:
        raise CadError(422, "invalid_stl", "No valid triangles found in STL payload.")
    return m


def _slice_triangle_z(
    a: tuple[float, float, float],
    b: tuple[float, float, float],
    c: tuple[float, float, float],
    z: float,
) -> tuple[tuple[float, float], tuple[float, float]] | None:
    """Intersect a 3D triangle with horizontal plane Z = z."""
    pts = []
    for p, q in ((a, b), (b, c), (c, a)):
        zp, zq = p[2], q[2]
        if (zp < z <= zq) or (zq < z <= zp):
            t = (z - zp) / (zq - zp)
            pts.append((p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1])))
    if len(pts) == 2:
        if math.hypot(pts[1][0] - pts[0][0], pts[1][1] - pts[0][1]) > 1e-6:
            return pts[0], pts[1]
    return None


def _signed_area_2d(loop: list[tuple[float, float]]) -> float:
    n = len(loop)
    if n < 3:
        return 0.0
    total = 0.0
    for i in range(n):
        x0, y0 = loop[i]
        x1, y1 = loop[(i + 1) % n]
        total += x0 * y1 - x1 * y0
    return 0.5 * total


def _clean_loop(loop: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Remove duplicate consecutive points and redundant collinear mid-vertices."""
    pts: list[tuple[float, float]] = []
    for p in loop:
        if not pts or math.hypot(p[0] - pts[-1][0], p[1] - pts[-1][1]) > 1e-5:
            pts.append(p)
    while len(pts) >= 2 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) <= 1e-5:
        pts.pop()
    if len(pts) < 3:
        return pts

    # Simplify collinear consecutive edges so miter normals stay exact
    changed = True
    while changed and len(pts) >= 3:
        changed = False
        out: list[tuple[float, float]] = []
        n = len(pts)
        for i in range(n):
            a = pts[(i - 1) % n]
            b = pts[i]
            c = pts[(i + 1) % n]
            ux, uy = b[0] - a[0], b[1] - a[1]
            vx, vy = c[0] - b[0], c[1] - b[1]
            lu, lv = math.hypot(ux, uy), math.hypot(vx, vy)
            if lu < 1e-6 or lv < 1e-6:
                changed = True
                continue
            cross = abs((ux * vy - uy * vx) / (lu * lv))
            dot = (ux * vx + uy * vy) / (lu * lv)
            if cross < 1e-5 and dot > 0.0:
                changed = True
                continue
            out.append(b)
        pts = out
    return pts


def _chain_segments_to_loops(
    segments: list[tuple[tuple[float, float], tuple[float, float]]]
) -> tuple[list[list[tuple[float, float]]], int]:
    """Chain unordered 2D intersection segments into strictly closed loops and report open chain count (H11)."""
    if not segments:
        return [], 0

    def qkey(pt: tuple[float, float]) -> tuple[int, int]:
        return (round(pt[0] * 1000), round(pt[1] * 1000))

    adj: dict[tuple[int, int], list[tuple[int, tuple[float, float], tuple[float, float]]]] = defaultdict(list)
    for idx, (p0, p1) in enumerate(segments):
        k0, k1 = qkey(p0), qkey(p1)
        if k0 == k1:
            continue
        adj[k0].append((idx, p0, p1))
        adj[k1].append((idx, p1, p0))

    used: set[int] = set()
    loops: list[list[tuple[float, float]]] = []
    open_chains = 0

    for idx, (p0, p1) in enumerate(segments):
        if idx in used:
            continue
        k0, k1 = qkey(p0), qkey(p1)
        if k0 == k1:
            continue
        used.add(idx)
        chain = [p0, p1]
        start_key = k0
        curr_key = k1
        guard = len(segments) + 4
        while curr_key != start_key and guard > 0:
            guard -= 1
            nxt = None
            for eidx, _a, b in adj.get(curr_key, ()):
                if eidx not in used:
                    used.add(eidx)
                    nxt = b
                    break
            if nxt is None:
                break
            chain.append(nxt)
            curr_key = qkey(nxt)

        # H11: strictly require closed loop! Count any open/incomplete chain so caller rejects non-manifold slices.
        if curr_key != start_key:
            open_chains += 1
            continue
        if len(chain) >= 4:
            chain.pop()
            cleaned = _clean_loop(chain)
            if len(cleaned) >= 3 and abs(_signed_area_2d(cleaned)) > 1e-3:
                loops.append(cleaned)
    return loops, open_chains


def _point_in_polygon(pt: tuple[float, float], poly: list[tuple[float, float]]) -> bool:
    px, py = pt
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > py) != (y2 > py):
            x_int = x1 + (py - y1) * (x2 - x1) / (y2 - y1)
            if px < x_int:
                inside = not inside
    return inside


def _classify_and_orient_loops(
    loops: list[list[tuple[float, float]]]
) -> list[tuple[list[tuple[float, float]], bool]]:
    """Classify each closed loop as outer (CCW, is_hole=False) or hole (CW, is_hole=True) (C04)."""
    classified: list[tuple[list[tuple[float, float]], bool]] = []
    for idx, lp in enumerate(loops):
        # Use midpoint of edge 0 slightly nudged or vertex 0 for nesting parity
        sample = lp[0]
        depth = 0
        for jdx, other in enumerate(loops):
            if idx == jdx:
                continue
            if _point_in_polygon(sample, other):
                depth += 1
        is_hole = (depth % 2) == 1
        area = _signed_area_2d(lp)
        oriented = list(lp)
        if not is_hole and area < 0.0:
            oriented.reverse()
        elif is_hole and area > 0.0:
            oriented.reverse()
        classified.append((oriented, is_hole))
    return classified


def _segments_intersect_proper(
    a1: tuple[float, float],
    a2: tuple[float, float],
    b1: tuple[float, float],
    b2: tuple[float, float],
) -> bool:
    """Return True if open segments (a1,a2) and (b1,b2) strictly cross."""
    def cross(o: tuple[float, float], p: tuple[float, float], q: tuple[float, float]) -> float:
        return (p[0] - o[0]) * (q[1] - o[1]) - (p[1] - o[1]) * (q[0] - o[0])

    if max(a1[0], a2[0]) < min(b1[0], b2[0]) - 1e-7 or max(b1[0], b2[0]) < min(a1[0], a2[0]) - 1e-7:
        return False
    if max(a1[1], a2[1]) < min(b1[1], b2[1]) - 1e-7 or max(b1[1], b2[1]) < min(a1[1], a2[1]) - 1e-7:
        return False
    d1 = cross(a1, a2, b1)
    d2 = cross(a1, a2, b2)
    d3 = cross(b1, b2, a1)
    d4 = cross(b1, b2, a2)
    return (d1 * d2 < -1e-9) and (d3 * d4 < -1e-9)


def _loop_self_intersects(loop: list[tuple[float, float]]) -> bool:
    n = len(loop)
    if n < 4:
        return False
    for i in range(n):
        a1, a2 = loop[i], loop[(i + 1) % n]
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue
            b1, b2 = loop[j], loop[(j + 1) % n]
            if _segments_intersect_proper(a1, a2, b1, b2):
                return True
    return False


def _loops_cross(loop_a: list[tuple[float, float]], loop_b: list[tuple[float, float]]) -> bool:
    na, nb = len(loop_a), len(loop_b)
    for i in range(na):
        a1, a2 = loop_a[i], loop_a[(i + 1) % na]
        for j in range(nb):
            if _segments_intersect_proper(a1, a2, loop_b[j], loop_b[(j + 1) % nb]):
                return True
    return False


def _offset_oriented_loop(loop: list[tuple[float, float]], dist_mm: float) -> list[tuple[float, float]] | None:
    """Offset a CCW outer loop INWARD or a CW hole loop OUTWARD into solid material by dist_mm (C04)."""
    if dist_mm <= 1e-9:
        return list(loop)
    orig_area = _signed_area_2d(loop)
    if abs(orig_area) < 1e-3:
        return None
    n = len(loop)
    if n < 3:
        return None

    # Precompute unit edge vectors and left-hand normals (always pointing into solid material!)
    edges: list[tuple[float, float, float, float]] = []
    for i in range(n):
        p0 = loop[i]
        p1 = loop[(i + 1) % n]
        dx, dy = p1[0] - p0[0], p1[1] - p0[1]
        length = math.hypot(dx, dy)
        if length < 1e-7:
            return None
        ux, uy = dx / length, dy / length
        # Left normal (-uy, ux): inward for CCW outer, outward for CW hole!
        edges.append((ux, uy, -uy, ux))

    out: list[tuple[float, float]] = []
    miter_limit = 2.6 * dist_mm
    for i in range(n):
        _, _, n0x, n0y = edges[(i - 1) % n]
        _, _, n1x, n1y = edges[i]
        px, py = loop[i]

        mx = n0x + n1x
        my = n0y + n1y
        mlen = math.hypot(mx, my)
        if mlen < 1e-5:
            # 180-degree spike -> bevel with two offset endpoints
            out.append((px + n0x * dist_mm, py + n0y * dist_mm))
            out.append((px + n1x * dist_mm, py + n1y * dist_mm))
            continue

        mux, muy = mx / mlen, my / mlen
        cos_half = mux * n0x + muy * n0y
        if cos_half > 0.35:
            step = min(dist_mm / cos_half, miter_limit)
            out.append((px + mux * step, py + muy * step))
        else:
            # Sharp corner -> clean bevel
            out.append((px + n0x * dist_mm, py + n0y * dist_mm))
            out.append((px + n1x * dist_mm, py + n1y * dist_mm))

    cleaned = _clean_loop(out)
    if len(cleaned) < 3:
        return None
    new_area = _signed_area_2d(cleaned)
    # Must preserve orientation sign (prevent inverted collapse) and non-trivial area
    if orig_area * new_area <= 0.0 or abs(new_area) < 0.05:
        return None
    # Verify no edge inverted direction completely on simple convex/orthogonal shrink
    if _loop_self_intersects(cleaned):
        return None
    return cleaned


def _offset_layer_contours(
    classified_loops: list[tuple[list[tuple[float, float]], bool]],
    dist_mm: float,
) -> list[tuple[list[tuple[float, float]], bool]]:
    """Offset outer (CCW) and hole (CW) contours into solid material while preserving hole topology (C04).

    Crucially, if a hole's outward offset collides with or exceeds its enclosing outer contour
    (meaning the thin wall between outer and bore is narrower than 2 * dist_mm), the entire
    collapsed solid region (both outer and hole) is dropped so a bore is NEVER filled across!
    """
    orig_outers = [(idx, lp, abs(_signed_area_2d(lp))) for idx, (lp, is_h) in enumerate(classified_loops) if not is_h]
    orig_holes = [lp for lp, is_h in classified_loops if is_h]

    # Map each hole to its smallest enclosing original outer contour
    children_by_outer: dict[int, list[list[tuple[float, float]]]] = {idx: [] for idx, _lp, _a in orig_outers}
    for h_orig in orig_holes:
        parent_idx = None
        parent_area = float("inf")
        for idx, o_orig, o_area in orig_outers:
            if o_area < parent_area and _point_in_polygon(h_orig[0], o_orig):
                parent_idx = idx
                parent_area = o_area
        if parent_idx is not None:
            children_by_outer[parent_idx].append(h_orig)

    result: list[tuple[list[tuple[float, float]], bool]] = []
    for idx, o_orig, _o_area in orig_outers:
        o_off = _offset_oriented_loop(o_orig, dist_mm)
        if o_off is None:
            continue
        o_off_area = abs(_signed_area_2d(o_off))
        region_holes: list[list[tuple[float, float]]] = []
        region_collapsed = False
        for h_orig in children_by_outer[idx]:
            h_off = _offset_oriented_loop(h_orig, dist_mm)
            if h_off is None:
                region_collapsed = True
                break
            h_off_area = abs(_signed_area_2d(h_off))
            if (
                h_off_area >= o_off_area - 1e-3
                or _loops_cross(h_off, o_off)
                or not _point_in_polygon(h_off[0], o_off)
                or any(_point_in_polygon(pt, h_off) for pt in o_off)
            ):
                # Thin wall collapsed between outer and bore -> drop whole offset region!
                region_collapsed = True
                break
            region_holes.append(h_off)
        if region_collapsed:
            continue
        # Ensure sibling holes do not collide with each other inside this region
        if len(region_holes) > 1:
            holes_collide = False
            for a_i in range(len(region_holes)):
                for b_i in range(a_i + 1, len(region_holes)):
                    if _loops_cross(region_holes[a_i], region_holes[b_i]):
                        holes_collide = True
                        break
                if holes_collide:
                    break
            if holes_collide:
                continue
        result.append((o_off, False))
        for h_off in region_holes:
            result.append((h_off, True))

    return result


def _scanline_infill(
    classified_loops: list[tuple[list[tuple[float, float]], bool]],
    spacing_mm: float,
    horizontal: bool,
    inset_mm: float,
) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    """Generate even-odd clipped rectilinear infill across topology-aware offset contours (C04)."""
    if not classified_loops or spacing_mm <= 0.05:
        return []
    offset_pairs = _offset_layer_contours(classified_loops, inset_mm)
    clipped_loops = [lp for lp, _is_hole in offset_pairs if len(lp) >= 3]
    if not clipped_loops:
        return []
    orig_holes = [lp for lp, is_hole in classified_loops if is_hole]

    def seg_safe_outside_holes(p0: tuple[float, float], p1: tuple[float, float]) -> bool:
        if not orig_holes:
            return True
        mid = (0.5 * (p0[0] + p1[0]), 0.5 * (p0[1] + p1[1]))
        q1 = (0.25 * p0[0] + 0.75 * p1[0], 0.25 * p0[1] + 0.75 * p1[1])
        q3 = (0.75 * p0[0] + 0.25 * p1[0], 0.75 * p0[1] + 0.25 * p1[1])
        for h in orig_holes:
            if _point_in_polygon(mid, h) or _point_in_polygon(q1, h) or _point_in_polygon(q3, h):
                return False
        return True

    all_x = [p[0] for lp in clipped_loops for p in lp]
    all_y = [p[1] for lp in clipped_loops for p in lp]
    lo_x, hi_x = min(all_x), max(all_x)
    lo_y, hi_y = min(all_y), max(all_y)

    segs: list[tuple[tuple[float, float], tuple[float, float]]] = []
    if horizontal:
        y = lo_y + 0.5 * spacing_mm
        toggle = False
        while y < hi_y - 1e-4:
            xs = []
            for lp in clipped_loops:
                n = len(lp)
                for i in range(n):
                    ax, ay = lp[i]
                    bx, by = lp[(i + 1) % n]
                    if (ay <= y < by) or (by <= y < ay):
                        t = (y - ay) / (by - ay)
                        xs.append(ax + t * (bx - ax))
            xs.sort()
            row_segs = []
            for k in range(0, len(xs) - 1, 2):
                if xs[k + 1] - xs[k] > 0.25:
                    p0, p1 = (xs[k], y), (xs[k + 1], y)
                    if seg_safe_outside_holes(p0, p1):
                        row_segs.append((p0, p1))
            if toggle:
                row_segs = [(b, a) for a, b in reversed(row_segs)]
            segs.extend(row_segs)
            toggle = not toggle
            y += spacing_mm
    else:
        x = lo_x + 0.5 * spacing_mm
        toggle = False
        while x < hi_x - 1e-4:
            ys = []
            for lp in clipped_loops:
                n = len(lp)
                for i in range(n):
                    ax, ay = lp[i]
                    bx, by = lp[(i + 1) % n]
                    if (ax <= x < bx) or (bx <= x < ax):
                        t = (x - ax) / (bx - ax)
                        ys.append(ay + t * (by - ay))
            ys.sort()
            col_segs = []
            for k in range(0, len(ys) - 1, 2):
                if ys[k + 1] - ys[k] > 0.25:
                    p0, p1 = (x, ys[k]), (x, ys[k + 1])
                    if seg_safe_outside_holes(p0, p1):
                        col_segs.append((p0, p1))
            if toggle:
                col_segs = [(b, a) for a, b in reversed(col_segs)]
            segs.extend(col_segs)
            toggle = not toggle
            x += spacing_mm
    return segs


def resolve_profile(args: dict[str, Any]) -> dict[str, Any]:
    profile_name = str(args.get("profile") or "standard_020").strip().lower()
    if profile_name not in SLICER_PROFILES:
        raise CadError(400, "invalid_profile", f"Unsupported slicer profile '{profile_name}'.")
    cfg = dict(SLICER_PROFILES[profile_name])
    cfg["profile_name"] = profile_name

    material = str(args.get("material") or "PLA")
    if material not in bom_mod.MATERIAL_PRESETS:
        raise CadError(400, "invalid_material", f"Unsupported FDM material '{material}'.")
    mat_preset = bom_mod.MATERIAL_PRESETS[material]
    if mat_preset["process"] != "FDM":
        raise CadError(400, "invalid_material", f"Material '{material}' is {mat_preset['process']}, not FDM.")

    cfg["material"] = material
    cfg["density_g_cm3"] = mat_preset["density_g_cm3"]
    cfg["cost_per_kg_usd"] = mat_preset["cost_per_kg_usd"]
    cfg["nozzle_temp_c"] = int(args.get("nozzle_temp_c", mat_preset["nozzle_temp_c"]))
    cfg["bed_temp_c"] = int(args.get("bed_temp_c", mat_preset["bed_temp_c"]))
    cfg["nozzle_diameter_mm"] = float(args.get("nozzle_diameter_mm", 0.4))

    for key in (
        "layer_height_mm",
        "line_width_mm",
        "wall_loops",
        "infill_percent",
        "top_layers",
        "bottom_layers",
        "print_speed_mm_s",
        "travel_speed_mm_s",
        "retraction_mm",
        "retraction_speed_mm_s",
    ):
        if key in args and args[key] is not None:
            cfg[key] = float(args[key]) if key not in ("wall_loops", "top_layers", "bottom_layers") else int(args[key])

    bed = args.get("bed_mm", [220.0, 220.0, 250.0])
    if not isinstance(bed, list) or len(bed) != 3 or any(v <= 0 for v in bed):
        raise CadError(400, "invalid_arguments", "bed_mm must be [x, y, z] positive mm.")
    cfg["bed_mm"] = [float(v) for v in bed]
    cfg["center_on_bed"] = bool(args.get("center_on_bed", True))
    return cfg


def slice_mesh_stdlib(geometry: mesh_mod.Mesh, cfg: dict[str, Any]) -> bytes:
    """Slice a triangle mesh deterministically into multi-layer FDM G-code bytes."""
    if not geometry.faces:
        raise CadError(422, "empty_mesh", "Cannot slice an empty mesh.")

    xs = [v[0] for v in geometry.vertices]
    ys = [v[1] for v in geometry.vertices]
    zs = [v[2] for v in geometry.vertices]
    lo_x, hi_x = min(xs), max(xs)
    lo_y, hi_y = min(ys), max(ys)
    lo_z, hi_z = min(zs), max(zs)
    sx, sy, sz = hi_x - lo_x, hi_y - lo_y, hi_z - lo_z

    if sz < 1e-4 or sx < 1e-4 or sy < 1e-4:
        raise CadError(422, "empty_slice", "Mesh has zero printable thickness and cannot be sliced.")

    bed_x, bed_y, bed_z = cfg["bed_mm"]
    if sx > bed_x + 1e-4 or sy > bed_y + 1e-4 or sz > bed_z + 1e-4:
        raise CadError(
            422,
            "exceeds_bed",
            f"Mesh ({sx:.2f}x{sy:.2f}x{sz:.2f} mm) exceeds printer bed ({bed_x}x{bed_y}x{bed_z} mm).",
        )

    shift_x = (0.5 * bed_x - 0.5 * (lo_x + hi_x)) if cfg["center_on_bed"] else (-lo_x)
    shift_y = (0.5 * bed_y - 0.5 * (lo_y + hi_y)) if cfg["center_on_bed"] else (-lo_y)
    shift_z = -lo_z

    tris: list[tuple[float, float, tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]] = []
    for i, j, k in geometry.faces:
        va = geometry.vertices[i]
        vb = geometry.vertices[j]
        vc = geometry.vertices[k]
        a = (va[0] + shift_x, va[1] + shift_y, va[2] + shift_z)
        b = (vb[0] + shift_x, vb[1] + shift_y, vb[2] + shift_z)
        c = (vc[0] + shift_x, vc[1] + shift_y, vc[2] + shift_z)
        tmin = min(a[2], b[2], c[2])
        tmax = max(a[2], b[2], c[2])
        if tmax > tmin + 1e-9:
            tris.append((tmin, tmax, a, b, c))

    if not tris:
        raise CadError(422, "empty_slice", "Mesh contains no vertical cross-section triangles to slice.")

    lh = float(cfg["layer_height_mm"])
    lw = float(cfg["line_width_mm"])
    wall_loops = max(1, int(cfg["wall_loops"]))
    infill_pct = max(0.0, min(100.0, float(cfg["infill_percent"])))
    top_layers = max(0, int(cfg["top_layers"]))
    bottom_layers = max(0, int(cfg["bottom_layers"]))
    f_print = int(round(float(cfg["print_speed_mm_s"]) * 60.0))
    f_first = int(round(min(30.0, float(cfg["print_speed_mm_s"]) * 0.55) * 60.0))
    f_travel = int(round(float(cfg["travel_speed_mm_s"]) * 60.0))
    retract = float(cfg["retraction_mm"])
    f_retract = int(round(float(cfg["retraction_speed_mm_s"]) * 60.0))

    layer_count = max(1, math.ceil(math.nextafter(sz / lh, 0.0)))
    if layer_count > 5000:
        raise CadError(422, "too_many_layers", f"Layer count ({layer_count}) exceeds 5000-layer limit.")

    extrusion_factor = (lw * lh) / FILAMENT_AREA_MM2

    lines = [
        "; Generated by Rocko CAD Studio 0.5.0 (stdlib deterministic FDM slicer)",
        "; Offline toolpath file only -- machine operation is outside the slicer workflow",
        f";PROFILE:{cfg['profile_name']}",
        f";MATERIAL:{cfg['material']}",
        f";LAYER_HEIGHT:{lh:.4f}",
        f";LINE_WIDTH:{lw:.4f}",
        f";WALL_LOOPS:{wall_loops}",
        f";INFILL_PERCENT:{infill_pct:.1f}",
        f";LAYER_COUNT:{layer_count}",
        "G21 ; millimeters",
        "G90 ; absolute positioning",
        "M83 ; relative extrusion mode",
        f"M140 S{cfg['bed_temp_c']} ; set bed temp",
        f"M104 S{cfg['nozzle_temp_c']} ; set nozzle temp",
        "G28 ; home axes",
        "G92 E0",
    ]

    cur_x = 0.0
    cur_y = 0.0
    retracted = False
    extruded_moves = 0

    def move_travel(tx: float, ty: float) -> None:
        nonlocal cur_x, cur_y, retracted
        dist = math.hypot(tx - cur_x, ty - cur_y)
        if dist < 1e-4:
            return
        if dist > 2.0 and retract > 0.0 and not retracted:
            lines.append(f"G1 E-{retract:.4f} F{f_retract}")
            retracted = True
        lines.append(f"G0 X{tx:.3f} Y{ty:.3f} F{f_travel}")
        cur_x, cur_y = tx, ty

    def extrude_to(tx: float, ty: float, feed: int) -> None:
        nonlocal cur_x, cur_y, retracted, extruded_moves
        dist = math.hypot(tx - cur_x, ty - cur_y)
        if dist < 1e-5:
            return
        if retracted and retract > 0.0:
            lines.append(f"G1 E{retract:.4f} F{f_retract}")
            retracted = False
        de = dist * extrusion_factor
        lines.append(f"G1 X{tx:.3f} Y{ty:.3f} E{de:.5f} F{feed}")
        cur_x, cur_y = tx, ty
        extruded_moves += 1

    for layer_idx in range(layer_count):
        z_top = min(sz, round((layer_idx + 1) * lh, 4))
        z_slice = min(sz - 1e-5, (layer_idx + 0.5) * lh)
        feed = f_first if layer_idx == 0 else f_print

        segs = []
        for tmin, tmax, a, b, c in tris:
            if tmin <= z_slice <= tmax:
                seg = _slice_triangle_z(a, b, c, z_slice)
                if seg is not None:
                    segs.append(seg)

        raw_loops, open_chains = _chain_segments_to_loops(segs)
        if open_chains > 0:
            raise CadError(
                422,
                "open_contour",
                f"Layer {layer_idx} contains {open_chains} unclosed/non-manifold contour(s); repair geometry before slicing.",
            )
        lines.append(f";LAYER:{layer_idx}")
        lines.append(f"G0 Z{z_top:.3f} F{f_travel}")

        if not raw_loops:
            continue

        classified = _classify_and_orient_loops(raw_loops)

        # Wall #0 (WALL-OUTER): offset 0.5 * lw INTO solid (outer shrinks by 0.5*lw; holes expand by 0.5*lw!)
        outer_walls = _offset_layer_contours(classified, 0.5 * lw)
        if outer_walls:
            lines.append(";TYPE:WALL-OUTER")
            for loop, _is_hole in outer_walls:
                move_travel(loop[0][0], loop[0][1])
                for pt in loop[1:]:
                    extrude_to(pt[0], pt[1], feed)
                extrude_to(loop[0][0], loop[0][1], feed)

        # Inner perimeter walls (WALL-INNER): offset (w_idx + 0.5) * lw into solid
        if wall_loops > 1:
            lines.append(";TYPE:WALL-INNER")
            for w_idx in range(1, wall_loops):
                inner_walls = _offset_layer_contours(classified, (w_idx + 0.5) * lw)
                for loop, _is_hole in inner_walls:
                    move_travel(loop[0][0], loop[0][1])
                    for pt in loop[1:]:
                        extrude_to(pt[0], pt[1], feed)
                    extrude_to(loop[0][0], loop[0][1], feed)

        # Top/Bottom solid skin or sparse rectilinear infill clipped inside wall_loops * lw
        is_skin = (layer_idx < bottom_layers) or (layer_idx >= layer_count - top_layers)
        inset_total = max(0.25, wall_loops * lw)
        if is_skin:
            lines.append(";TYPE:SOLID-INFILL")
            skin_segs = _scanline_infill(classified, lw * 1.05, (layer_idx % 2 == 0), inset_total)
            for p0, p1 in skin_segs:
                move_travel(p0[0], p0[1])
                extrude_to(p1[0], p1[1], feed)
        elif infill_pct > 0.0:
            lines.append(";TYPE:SPARSE-INFILL")
            spacing = max(lw * 1.2, lw / (infill_pct / 100.0))
            infill_segs = _scanline_infill(classified, spacing, (layer_idx % 2 == 0), inset_total)
            for p0, p1 in infill_segs:
                move_travel(p0[0], p0[1])
                extrude_to(p1[0], p1[1], feed)

    if extruded_moves == 0:
        raise CadError(422, "empty_slice", "Mesh produced no closed printable contours or positive extrusion.")

    if retract > 0.0 and not retracted:
        lines.append(f"G1 E-{retract:.4f} F{f_retract}")
    lines.extend([
        ";END_GCODE",
        "M104 S0 ; nozzle off",
        "M140 S0 ; bed off",
        "M84 ; disable motors",
        "",
    ])
    return ("\n".join(lines)).encode("ascii")


def resolve_external_slicer(backend: str, data_dir: Path) -> str | None:
    """Locate an optional installed OrcaSlicer or PrusaSlicer CLI strictly off-C:."""
    names = {
        "orcaslicer": ("orca-slicer", "orcaslicer", "OrcaSlicer", "orca-slicer.exe", "orcaslicer.exe", "orca-slicer.cmd"),
        "prusaslicer": ("prusa-slicer", "prusaslicer", "PrusaSlicer", "prusa-slicer-console.exe", "prusaslicer.exe", "prusa-slicer.cmd"),
    }.get(backend)
    if not names:
        return None
    rt_bin_dir = data_dir / "runtime" / backend / "bin"
    if rt_bin_dir.is_dir() and not safe_fs.is_symlink_or_reparse(rt_bin_dir):
        for n in names:
            cand = rt_bin_dir / n
            if cand.is_file() and not safe_fs.is_symlink_or_reparse(cand):
                res = cand.resolve()
                if not safe_fs.is_c_drive_path(res):
                    return str(cand)
    for n in names:
        found = shutil.which(n)
        if not found or safe_fs.is_c_drive_string(found):
            continue
        try:
            res = Path(found).resolve()
        except OSError:
            continue
        if not safe_fs.is_c_drive_path(res):
            return found
    return None


def _build_prusaslicer_ini(cfg: dict[str, Any]) -> str:
    """Serialize all configured FDM profile settings into a PrusaSlicer INI config."""
    return "\n".join([
        f"layer_height = {cfg['layer_height_mm']:.4f}",
        f"first_layer_height = {cfg['layer_height_mm']:.4f}",
        f"extrusion_width = {cfg['line_width_mm']:.4f}",
        f"perimeters = {int(cfg['wall_loops'])}",
        f"fill_density = {int(round(cfg['infill_percent']))}%",
        f"top_solid_layers = {int(cfg['top_layers'])}",
        f"bottom_solid_layers = {int(cfg['bottom_layers'])}",
        f"nozzle_diameter = {cfg['nozzle_diameter_mm']:.3f}",
        f"filament_diameter = {FILAMENT_DIAMETER_MM:.2f}",
        f"temperature = {int(cfg['nozzle_temp_c'])}",
        f"first_layer_temperature = {int(cfg['nozzle_temp_c'])}",
        f"bed_temperature = {int(cfg['bed_temp_c'])}",
        f"first_layer_bed_temperature = {int(cfg['bed_temp_c'])}",
        f"retract_length = {cfg['retraction_mm']:.3f}",
        f"retract_speed = {cfg['retraction_speed_mm_s']:.1f}",
        f"perimeter_speed = {cfg['print_speed_mm_s']:.1f}",
        f"infill_speed = {cfg['print_speed_mm_s']:.1f}",
        f"travel_speed = {cfg['travel_speed_mm_s']:.1f}",
        "use_relative_e_distances = 1",
        "",
    ])


def _build_orcaslicer_configs(cfg: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Serialize machine, process, and filament JSON profiles for OrcaSlicer CLI (H12)."""
    bed_x, bed_y, bed_z = cfg["bed_mm"]
    machine_cfg = {
        "type": "machine",
        "name": "rocko_fdm_machine",
        "nozzle_diameter": [f"{cfg['nozzle_diameter_mm']:.3f}"],
        "printable_area": ["0x0", f"{bed_x:.1f}x0", f"{bed_x:.1f}x{bed_y:.1f}", f"0x{bed_y:.1f}"],
        "printable_height": f"{bed_z:.1f}",
        "use_relative_e_distances": "1",
    }
    process_cfg = {
        "type": "process",
        "name": f"rocko_{cfg['profile_name']}",
        "layer_height": f"{cfg['layer_height_mm']:.4f}",
        "initial_layer_print_height": f"{cfg['layer_height_mm']:.4f}",
        "line_width": f"{cfg['line_width_mm']:.4f}",
        "wall_loops": str(int(cfg["wall_loops"])),
        "sparse_infill_density": f"{int(round(cfg['infill_percent']))}%",
        "top_shell_layers": str(int(cfg["top_layers"])),
        "bottom_shell_layers": str(int(cfg["bottom_layers"])),
        "outer_wall_speed": f"{cfg['print_speed_mm_s']:.1f}",
        "inner_wall_speed": f"{cfg['print_speed_mm_s']:.1f}",
        "sparse_infill_speed": f"{cfg['print_speed_mm_s']:.1f}",
        "travel_speed": f"{cfg['travel_speed_mm_s']:.1f}",
    }
    filament_cfg = {
        "type": "filament",
        "name": f"rocko_{cfg['material']}",
        "filament_type": [cfg["material"]],
        "filament_diameter": [f"{FILAMENT_DIAMETER_MM:.2f}"],
        "nozzle_temperature": [str(int(cfg["nozzle_temp_c"]))],
        "nozzle_temperature_initial_layer": [str(int(cfg["nozzle_temp_c"]))],
        "hot_plate_temp": [str(int(cfg["bed_temp_c"]))],
        "hot_plate_temp_initial_layer": [str(int(cfg["bed_temp_c"]))],
        "retraction_length": [f"{cfg['retraction_mm']:.3f}"],
        "retraction_speed": [f"{cfg['retraction_speed_mm_s']:.1f}"],
    }
    return machine_cfg, process_cfg, filament_cfg


def slice_with_external_cli(
    backend: str,
    slicer_bin: str,
    stl_bytes: bytes,
    cfg: dict[str, Any],
    env: dict[str, str],
    tmp_root: Path,
    timeout_seconds: int = 120,
) -> bytes:
    """Invoke an installed OrcaSlicer or PrusaSlicer CLI in an isolated temp dir with full profile settings (H12)."""
    tmp_dir = exports_mod._ensure_safe_tmp_root(tmp_root)
    with TemporaryDirectory(dir=str(tmp_dir)) as work_dir:
        work_path = Path(work_dir)
        in_stl = work_path / "input.stl"
        out_gcode = work_path / "output.gcode"
        in_stl.write_bytes(stl_bytes)

        if backend == "orcaslicer":
            mach_cfg, proc_cfg, fil_cfg = _build_orcaslicer_configs(cfg)
            mach_json = work_path / "orca_machine.json"
            proc_json = work_path / "orca_process.json"
            fil_json = work_path / "orca_filament.json"
            mach_json.write_text(json.dumps(mach_cfg, indent=2) + "\n", encoding="utf-8")
            proc_json.write_text(json.dumps(proc_cfg, indent=2) + "\n", encoding="utf-8")
            fil_json.write_text(json.dumps(fil_cfg, indent=2) + "\n", encoding="utf-8")
            cmd = [
                str(slicer_bin),
                "--slice", "0",
                "--load-settings", f"{mach_json};{proc_json}",
                "--load-filaments", str(fil_json),
                "--arrange", "1" if cfg.get("center_on_bed", True) else "0",
                "--outputdir", str(work_path),
                str(in_stl),
            ]
        elif backend == "prusaslicer":
            ini_path = work_path / "prusaslicer_profile.ini"
            ini_path.write_text(_build_prusaslicer_ini(cfg), encoding="utf-8")
            cmd = [
                str(slicer_bin),
                "--export-gcode",
                "--load", str(ini_path),
                "--output", str(out_gcode),
            ]
            if cfg.get("center_on_bed"):
                bed = cfg["bed_mm"]
                cmd.extend(["--center", f"{bed[0] * 0.5:.1f},{bed[1] * 0.5:.1f}"])
            cmd.append(str(in_stl))
        else:
            raise CadError(400, "invalid_slicer", f"Unsupported external slicer backend '{backend}'.")

        try:
            proc = exports_mod._run_subprocess_bounded(
                cmd, cwd=work_dir, env=env, timeout_seconds=timeout_seconds
            )
        except Exception as exc:
            raise CadError(500, "slicer_failed", f"{backend} execution failed: {exc}") from exc
        if proc.returncode != 0:
            raise CadError(
                422,
                "slicer_failed",
                f"{backend} exited with status {proc.returncode}.",
                stderr=exports_mod._truncate_text(proc.stderr, 800),
            )
        if not out_gcode.is_file() or safe_fs.is_symlink_or_reparse(out_gcode):
            candidates = sorted(
                p for p in work_path.glob("*.gcode")
                if p.is_file() and not safe_fs.is_symlink_or_reparse(p)
            )
            if not candidates:
                raise CadError(422, "slicer_failed", f"{backend} completed without writing a G-code file.")
            out_gcode = candidates[0]
        data = out_gcode.read_bytes()
        if not data:
            raise CadError(422, "slicer_failed", f"{backend} produced an empty G-code file.")
        return data
