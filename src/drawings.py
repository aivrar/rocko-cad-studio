"""2D dimensioned orthographic engineering drawings (Front/Top/Right/Isometric) as SVG and R12 DXF."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import html
import math
from typing import Any

import mesh as mesh_mod

_VIEW_DIRECTIONS: dict[str, tuple[float, float, float]] = {
    "front": (0.0, -1.0, 0.0),
    "top": (0.0, 0.0, 1.0),
    "right": (1.0, 0.0, 0.0),
    "iso": (0.577350269, -0.577350269, 0.577350269),
}


def _build_edge_normals(geometry: mesh_mod.Mesh) -> dict[tuple[int, int], list[tuple[float, float, float]]]:
    edge_normals: dict[tuple[int, int], list[tuple[float, float, float]]] = defaultdict(list)
    for i, j, k in geometry.faces:
        a, b, c = geometry.vertices[i], geometry.vertices[j], geometry.vertices[k]
        nx, ny, nz = mesh_mod.face_normal(a, b, c)
        mag = math.hypot(nx, ny, nz)
        if mag < 1e-12:
            continue
        unit = (nx / mag, ny / mag, nz / mag)
        for u, v in ((i, j), (j, k), (k, i)):
            key = (u, v) if u < v else (v, u)
            edge_normals[key].append(unit)
    return edge_normals


def _extract_view_edges(
    geometry: mesh_mod.Mesh,
    edge_normals: dict[tuple[int, int], list[tuple[float, float, float]]],
    view: str,
    crease_deg: float = 18.0,
) -> list[tuple[tuple[float, float, float], tuple[float, float, float]]]:
    """Return boundary, sharp-crease, AND view-dependent silhouette edges for curved surfaces (M12)."""
    cos_thresh = math.cos(math.radians(crease_deg))
    vx, vy, vz = _VIEW_DIRECTIONS.get(view, _VIEW_DIRECTIONS["iso"])

    edges = []
    for (u, v), norms in edge_normals.items():
        keep = len(norms) != 2
        if not keep:
            n0, n1 = norms[0], norms[1]
            dot_n = n0[0] * n1[0] + n0[1] * n1[1] + n0[2] * n1[2]
            if dot_n < cos_thresh:
                keep = True
            else:
                # Silhouette test: one adjacent triangle faces camera, the other faces away
                d0 = n0[0] * vx + n0[1] * vy + n0[2] * vz
                d1 = n1[0] * vx + n1[1] * vy + n1[2] * vz
                if (d0 > 1e-6 and d1 <= 1e-6) or (d1 > 1e-6 and d0 <= 1e-6):
                    keep = True
        if keep:
            edges.append((geometry.vertices[u], geometry.vertices[v]))

    if len(edges) > 4000:
        stride = max(1, len(edges) // 4000)
        edges = edges[::stride]
    return edges


def _project_point(pt: tuple[float, float, float], view: str) -> tuple[float, float]:
    x, y, z = pt
    if view == "front":
        return x, z
    if view == "top":
        return x, y
    if view == "right":
        return y, z
    c30 = 0.8660254037844386
    s30 = 0.5
    return (x - y) * c30, z + (x + y) * s30 * 0.72


def _dedupe_2d_segments(
    segments: list[tuple[tuple[float, float], tuple[float, float]]]
) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    seen: set[tuple[int, int, int, int]] = set()
    out = []
    for (ax, ay), (bx, by) in segments:
        if math.hypot(bx - ax, by - ay) < 1e-4:
            continue
        p0 = (round(ax * 100), round(ay * 100))
        p1 = (round(bx * 100), round(by * 100))
        key = (p0[0], p0[1], p1[0], p1[1]) if p0 <= p1 else (p1[0], p1[1], p0[0], p0[1])
        if key in seen:
            continue
        seen.add(key)
        out.append(((ax, ay), (bx, by)))
    return out


def _project_view(
    geometry: mesh_mod.Mesh,
    edge_normals: dict[tuple[int, int], list[tuple[float, float, float]]],
    view: str,
) -> dict[str, Any]:
    edges_3d = _extract_view_edges(geometry, edge_normals, view)
    raw = [(_project_point(a, view), _project_point(b, view)) for a, b in edges_3d]
    segs = _dedupe_2d_segments(raw)
    if not segs:
        return {
            "view": view,
            "segments": [],
            "min_x": 0.0,
            "min_y": 0.0,
            "max_x": 0.0,
            "max_y": 0.0,
            "width": 0.0,
            "height": 0.0,
        }
    xs = [p[0] for seg in segs for p in seg]
    ys = [p[1] for seg in segs for p in seg]
    lo_x, hi_x = min(xs), max(xs)
    lo_y, hi_y = min(ys), max(ys)
    return {
        "view": view,
        "segments": segs,
        "min_x": lo_x,
        "min_y": lo_y,
        "max_x": hi_x,
        "max_y": hi_y,
        "width": max(1e-3, hi_x - lo_x),
        "height": max(1e-3, hi_y - lo_y),
    }


def _choose_standard_scale(fit_scale: float) -> tuple[float, str]:
    standards = (
        (5.0, "5:1"),
        (2.0, "2:1"),
        (1.0, "1:1"),
        (0.5, "1:2"),
        (0.25, "1:4"),
        (0.2, "1:5"),
        (0.1, "1:10"),
        (0.05, "1:20"),
        (0.02, "1:50"),
        (0.01, "1:100"),
    )
    for factor, label in standards:
        if factor <= fit_scale:
            return factor, label
    return max(0.002, round(fit_scale, 4)), f"1:{max(1, int(round(1.0 / max(fit_scale, 1e-4))))}"


def _build_sheet_layout(
    geometry: mesh_mod.Mesh,
    *,
    title: str,
    part_id: str,
    revision: int,
    params: dict[str, Any] | None = None,
    tolerance_class: str = "ISO 2768-m (±0.10 mm)",
    projection: str = "third_angle",
) -> dict[str, Any]:
    """Compute exact 4-view orthographic sheet coordinates on an A3 (420 x 297 mm) frame."""
    st = mesh_mod.stats(geometry)
    bbox = st["bounding_box_mm"]
    sx, sy, sz = bbox["size"]
    edge_normals = _build_edge_normals(geometry)

    views = {
        "front": _project_view(geometry, edge_normals, "front"),
        "top": _project_view(geometry, edge_normals, "top"),
        "right": _project_view(geometry, edge_normals, "right"),
        "iso": _project_view(geometry, edge_normals, "iso"),
    }

    sheet_w, sheet_h = 420.0, 297.0
    margin = 14.0
    usable_w = sheet_w - 2 * margin - 34.0
    usable_h = sheet_h - 2 * margin - 52.0

    need_w = max(views["front"]["width"], views["top"]["width"]) + max(views["right"]["width"], views["iso"]["width"])
    need_h = max(views["top"]["height"], views["iso"]["height"]) + max(views["front"]["height"], views["right"]["height"])
    raw_scale = min(usable_w / max(need_w, 1.0), usable_h / max(need_h, 1.0)) * 0.80
    scale, scale_label = _choose_standard_scale(raw_scale)

    gap_x = 42.0
    gap_y = 38.0
    base_x = margin + 26.0
    base_y = margin + 44.0

    # M12: True ISO 128-30 projection view placement:
    # - third_angle: Top ABOVE Front, Right to the RIGHT of Front, Iso above Right.
    # - first_angle: Top BELOW Front, Right to the LEFT of Front, Iso below Right.
    if projection == "first_angle":
        left_col_w = max(views["right"]["width"], views["iso"]["width"]) * scale
        bot_row_h = max(views["top"]["height"], views["iso"]["height"]) * scale
        anchors = {
            "right": (base_x, base_y + bot_row_h + gap_y),
            "front": (base_x + left_col_w + gap_x, base_y + bot_row_h + gap_y),
            "top": (base_x + left_col_w + gap_x, base_y),
            "iso": (base_x, base_y),
        }
    else:
        left_col_w = max(views["front"]["width"], views["top"]["width"]) * scale
        bot_row_h = max(views["front"]["height"], views["right"]["height"]) * scale
        anchors = {
            "front": (base_x, base_y),
            "top": (base_x, base_y + bot_row_h + gap_y),
            "right": (base_x + left_col_w + gap_x, base_y),
            "iso": (base_x + left_col_w + gap_x, base_y + bot_row_h + gap_y),
        }

    placed_views: dict[str, Any] = {}
    for vname, vdata in views.items():
        ax, ay = anchors[vname]
        placed_segs = []
        for (x0, y0), (x1, y1) in vdata["segments"]:
            px0 = ax + (x0 - vdata["min_x"]) * scale
            py0 = ay + (y0 - vdata["min_y"]) * scale
            px1 = ax + (x1 - vdata["min_x"]) * scale
            py1 = ay + (y1 - vdata["min_y"]) * scale
            placed_segs.append(((round(px0, 3), round(py0, 3)), (round(px1, 3), round(py1, 3))))
        placed_views[vname] = {
            "view": vname,
            "label": {
                "front": "FRONT VIEW (X-Z)",
                "top": "TOP VIEW (X-Y)",
                "right": "RIGHT VIEW (Y-Z)",
                "iso": "ISOMETRIC VIEW",
            }[vname],
            "x": round(ax, 3),
            "y": round(ay, 3),
            "width": round(vdata["width"] * scale, 3),
            "height": round(vdata["height"] * scale, 3),
            "segments": placed_segs,
        }

    f = placed_views["front"]
    t = placed_views["top"]
    r = placed_views["right"]
    dimensions = [
        {
            "id": "dim_width",
            "orientation": "horizontal",
            "x1": f["x"],
            "y1": f["y"],
            "x2": round(f["x"] + f["width"], 3),
            "y2": f["y"],
            "offset": -11.0,
            "value_mm": round(sx, 3),
            "label": f"{sx:.2f} mm",
        },
        {
            "id": "dim_height",
            "orientation": "vertical",
            "x1": f["x"],
            "y1": f["y"],
            "x2": f["x"],
            "y2": round(f["y"] + f["height"], 3),
            "offset": -12.0,
            "value_mm": round(sz, 3),
            "label": f"{sz:.2f} mm",
        },
        {
            "id": "dim_depth_top",
            "orientation": "vertical",
            "x1": t["x"],
            "y1": t["y"],
            "x2": t["x"],
            "y2": round(t["y"] + t["height"], 3),
            "offset": -12.0,
            "value_mm": round(sy, 3),
            "label": f"{sy:.2f} mm",
        },
        {
            "id": "dim_depth_right",
            "orientation": "horizontal",
            "x1": r["x"],
            "y1": r["y"],
            "x2": round(r["x"] + r["width"], 3),
            "y2": r["y"],
            "offset": -11.0,
            "value_mm": round(sy, 3),
            "label": f"{sy:.2f} mm",
        },
    ]

    callouts = []
    if isinstance(params, dict):
        for key, prefix in (
            ("flange_diameter", "FLANGE Ø"),
            ("outer_diameter", "OD Ø"),
            ("inner_diameter", "ID Ø"),
            ("bore_diameter", "BORE Ø"),
            ("hole_diameter", "4x THRU Ø"),
            ("wall_thickness", "WALL "),
            ("fillet_radius", "R"),
        ):
            if key in params and isinstance(params[key], (int, float)) and params[key] > 0:
                callouts.append(f"{prefix}{float(params[key]):.2f} mm")

    bar_mm = 50.0 if scale >= 0.4 else (100.0 if scale >= 0.15 else 200.0)
    bar_sheet_len = round(bar_mm * scale, 3)

    return {
        "sheet_mm": [sheet_w, sheet_h],
        "margin_mm": margin,
        "title": str(title)[:64],
        "part_id": str(part_id)[:64],
        "revision": int(revision),
        "units": "mm",
        "projection": projection,
        "scale": scale,
        "scale_label": scale_label,
        "tolerance_class": tolerance_class,
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "bbox_size_mm": [round(sx, 3), round(sy, 3), round(sz, 3)],
        "volume_cm3": round(st["volume_cm3"], 4),
        "views": placed_views,
        "dimensions": dimensions,
        "callouts": callouts,
        "scale_bar": {"real_mm": bar_mm, "sheet_len_mm": bar_sheet_len},
    }


def _render_svg(layout: dict[str, Any]) -> bytes:
    """Emit a crisp, strictly offline ISO-style dimensioned engineering drawing SVG."""
    w, h = layout["sheet_mm"]
    m = layout["margin_mm"]

    def sy(y_cad: float) -> float:
        return round(h - y_cad, 3)

    def esc(text: Any) -> str:
        return html.escape(str(text), quote=True)

    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w:.0f} {h:.0f}" width="{w:.0f}mm" height="{h:.0f}mm">',
        f'  <title>{esc(layout["title"])} — Engineering Drawing</title>',
        "  <defs>",
        "    <style>",
        "      .sheet-bg { fill: #fbfcfe; }",
        "      .frame { fill: none; stroke: #0f172a; stroke-width: 0.65; }",
        "      .frame-thin { fill: none; stroke: #334155; stroke-width: 0.3; }",
        "      .geom { fill: none; stroke: #0f172a; stroke-width: 0.45; stroke-linecap: round; stroke-linejoin: round; }",
        "      .iso-geom { fill: none; stroke: #1e3a5f; stroke-width: 0.38; stroke-linecap: round; }",
        "      .dim-line { fill: none; stroke: #0284c7; stroke-width: 0.28; }",
        "      .dim-ext { fill: none; stroke: #64748b; stroke-width: 0.2; stroke-dasharray: 1.5,1; }",
        "      .dim-text { fill: #0369a1; font-family: monospace; font-size: 3.4px; font-weight: 700; }",
        "      .view-label { fill: #334155; font-family: sans-serif; font-size: 3.3px; font-weight: 700; letter-spacing: 0.2px; }",
        "      .tb-label { fill: #64748b; font-family: sans-serif; font-size: 2.5px; font-weight: 600; }",
        "      .tb-val { fill: #0f172a; font-family: monospace; font-size: 3.4px; font-weight: 700; }",
        "    </style>",
        "  </defs>",
        f'  <rect class="sheet-bg" x="0" y="0" width="{w:.0f}" height="{h:.0f}"/>',
        f'  <rect class="frame" x="{m:.1f}" y="{m:.1f}" width="{w - 2*m:.1f}" height="{h - 2*m:.1f}"/>',
        f'  <rect class="frame-thin" x="{m + 2:.1f}" y="{m + 2:.1f}" width="{w - 2*m - 4:.1f}" height="{h - 2*m - 4:.1f}"/>',
    ]

    for vname in ("front", "top", "right", "iso"):
        v = layout["views"][vname]
        cls = "iso-geom" if vname == "iso" else "geom"
        lines.append(f'  <g id="view-{vname}">')
        for (x0, y0), (x1, y1) in v["segments"]:
            lines.append(
                f'    <line class="{cls}" x1="{x0:.2f}" y1="{sy(y0):.2f}" x2="{x1:.2f}" y2="{sy(y1):.2f}"/>'
            )
        lbl_x = v["x"]
        lbl_y = sy(v["y"] + v["height"] + 3.5)
        lines.append(f'    <text class="view-label" x="{lbl_x:.2f}" y="{lbl_y:.2f}">{esc(v["label"])}</text>')
        lines.append("  </g>")

    lines.append('  <g id="dimensions">')
    for dim in layout["dimensions"]:
        off = dim["offset"]
        if dim["orientation"] == "horizontal":
            x1, x2 = dim["x1"], dim["x2"]
            y_base = dim["y1"]
            y_dim = y_base + off
            lines.append(f'    <line class="dim-ext" x1="{x1:.2f}" y1="{sy(y_base):.2f}" x2="{x1:.2f}" y2="{sy(y_dim - 1.5):.2f}"/>')
            lines.append(f'    <line class="dim-ext" x1="{x2:.2f}" y1="{sy(y_base):.2f}" x2="{x2:.2f}" y2="{sy(y_dim - 1.5):.2f}"/>')
            lines.append(f'    <line class="dim-line" x1="{x1:.2f}" y1="{sy(y_dim):.2f}" x2="{x2:.2f}" y2="{sy(y_dim):.2f}"/>')
            lines.append(
                f'    <text class="dim-text" text-anchor="middle" x="{0.5*(x1+x2):.2f}" y="{sy(y_dim + 1.4):.2f}">{esc(dim["label"])}</text>'
            )
        else:
            y1, y2 = dim["y1"], dim["y2"]
            x_base = dim["x1"]
            x_dim = x_base + off
            lines.append(f'    <line class="dim-ext" x1="{x_base:.2f}" y1="{sy(y1):.2f}" x2="{x_dim - 1.5:.2f}" y2="{sy(y1):.2f}"/>')
            lines.append(f'    <line class="dim-ext" x1="{x_base:.2f}" y1="{sy(y2):.2f}" x2="{x_dim - 1.5:.2f}" y2="{sy(y2):.2f}"/>')
            lines.append(f'    <line class="dim-line" x1="{x_dim:.2f}" y1="{sy(y1):.2f}" x2="{x_dim:.2f}" y2="{sy(y2):.2f}"/>')
            tx, ty = x_dim - 1.8, sy(0.5 * (y1 + y2))
            lines.append(
                f'    <text class="dim-text" text-anchor="middle" transform="rotate(-90 {tx:.2f} {ty:.2f})" x="{tx:.2f}" y="{ty:.2f}">{esc(dim["label"])}</text>'
            )
    if layout["callouts"]:
        cy = m + 12.0
        for idx, note in enumerate(layout["callouts"][:5]):
            lines.append(f'    <text class="dim-text" x="{m + 6:.2f}" y="{sy(cy + idx * 4.5):.2f}">{esc(note)}</text>')
    lines.append("  </g>")

    sb = layout["scale_bar"]
    sb_x = m + 6.0
    sb_y = m + 5.0
    lines.append('  <g id="scale-bar">')
    lines.append(f'    <rect class="frame-thin" x="{sb_x:.2f}" y="{sy(sb_y + 2.4):.2f}" width="{sb["sheet_len_mm"]:.2f}" height="2.4"/>')
    lines.append(f'    <rect fill="#0f172a" x="{sb_x:.2f}" y="{sy(sb_y + 2.4):.2f}" width="{sb["sheet_len_mm"] * 0.5:.2f}" height="2.4"/>')
    lines.append(f'    <text class="tb-label" x="{sb_x:.2f}" y="{sy(sb_y + 3.6):.2f}">SCALE BAR: 0 .. {sb["real_mm"]:.0f} mm ({esc(layout["scale_label"])})</text>')
    lines.append("  </g>")

    tb_w, tb_h = 148.0, 34.0
    tb_x = w - m - 2.0 - tb_w
    tb_y_bot = m + 2.0
    tb_y_top = tb_y_bot + tb_h
    lines.append('  <g id="title-block">')
    lines.append(f'    <rect class="frame" x="{tb_x:.2f}" y="{sy(tb_y_top):.2f}" width="{tb_w:.2f}" height="{tb_h:.2f}"/>')
    lines.append(f'    <line class="frame-thin" x1="{tb_x:.2f}" y1="{sy(tb_y_bot + 21):.2f}" x2="{tb_x + tb_w:.2f}" y2="{sy(tb_y_bot + 21):.2f}"/>')
    lines.append(f'    <line class="frame-thin" x1="{tb_x:.2f}" y1="{sy(tb_y_bot + 10.5):.2f}" x2="{tb_x + tb_w:.2f}" y2="{sy(tb_y_bot + 10.5):.2f}"/>')
    lines.append(f'    <line class="frame-thin" x1="{tb_x + 74:.2f}" y1="{sy(tb_y_bot + 21):.2f}" x2="{tb_x + 74:.2f}" y2="{sy(tb_y_bot):.2f}"/>')
    lines.append(f'    <text class="tb-label" x="{tb_x + 3:.2f}" y="{sy(tb_y_top - 3.5):.2f}">PART TITLE / ROCKO CAD STUDIO</text>')
    lines.append(f'    <text class="tb-val" x="{tb_x + 3:.2f}" y="{sy(tb_y_top - 9.0):.2f}">{esc(layout["title"])}</text>')
    lines.append(f'    <text class="tb-label" x="{tb_x + 3:.2f}" y="{sy(tb_y_bot + 17.5):.2f}">PART ID / REV</text>')
    lines.append(f'    <text class="tb-val" x="{tb_x + 3:.2f}" y="{sy(tb_y_bot + 13.0):.2f}">{esc(layout["part_id"][:18])} · REV {layout["revision"]}</text>')
    lines.append(f'    <text class="tb-label" x="{tb_x + 77:.2f}" y="{sy(tb_y_bot + 17.5):.2f}">SCALE / UNITS / PROJ</text>')
    lines.append(f'    <text class="tb-val" x="{tb_x + 77:.2f}" y="{sy(tb_y_bot + 13.0):.2f}">{esc(layout["scale_label"])} · mm · {esc(layout["projection"].upper())}</text>')
    lines.append(f'    <text class="tb-label" x="{tb_x + 3:.2f}" y="{sy(tb_y_bot + 7.2):.2f}">GENERAL TOLERANCES</text>')
    lines.append(f'    <text class="tb-val" x="{tb_x + 3:.2f}" y="{sy(tb_y_bot + 2.8):.2f}">{esc(layout["tolerance_class"])}</text>')
    lines.append(f'    <text class="tb-label" x="{tb_x + 77:.2f}" y="{sy(tb_y_bot + 7.2):.2f}">ENVELOPE / VOL / DATE</text>')
    sx, sy_v, sz = layout["bbox_size_mm"]
    lines.append(
        f'    <text class="tb-val" x="{tb_x + 77:.2f}" y="{sy(tb_y_bot + 2.8):.2f}">{sx:.1f}x{sy_v:.1f}x{sz:.1f}mm · {layout["volume_cm3"]:.2f}cm3 · {esc(layout["timestamp"])}</text>'
    )
    lines.append("  </g>")
    lines.append("</svg>")
    return ("\n".join(lines) + "\n").encode("utf-8")


def _dxf_ascii_text(text: Any) -> str:
    """Transliterate common engineering symbols into ASCII-safe R12 DXF strings (M13)."""
    s = str(text)
    for src, dst in (
        ("\u00b1", "+-"),
        ("\u00d8", "DIA "),
        ("\u2300", "DIA "),
        ("\u00b0", " deg"),
        ("\u00b7", " | "),
        ("\u2014", "--"),
        ("\u2013", "-"),
    ):
        s = s.replace(src, dst)
    return "".join(ch if 32 <= ord(ch) < 127 else " " for ch in s)


def _render_dxf_r12(layout: dict[str, Any]) -> bytes:
    """Emit a valid ASCII R12 DXF (AC1009) with HEADER, TABLES/LAYER, ENTITIES, scale bar, and EOF."""
    w, h = layout["sheet_mm"]
    m = layout["margin_mm"]
    out: list[str] = []

    def pair(code: int, value: Any) -> None:
        out.append(str(code))
        out.append(str(value))

    def dxf_line(layer: str, x0: float, y0: float, x1: float, y1: float) -> None:
        pair(0, "LINE")
        pair(8, layer)
        pair(10, f"{x0:.4f}")
        pair(20, f"{y0:.4f}")
        pair(30, "0.0")
        pair(11, f"{x1:.4f}")
        pair(21, f"{y1:.4f}")
        pair(31, "0.0")

    def dxf_text(layer: str, x: float, y: float, height: float, text: str, rotation: float = 0.0) -> None:
        clean = _dxf_ascii_text(text)
        pair(0, "TEXT")
        pair(8, layer)
        pair(10, f"{x:.4f}")
        pair(20, f"{y:.4f}")
        pair(30, "0.0")
        pair(40, f"{height:.3f}")
        pair(1, clean)
        if rotation:
            pair(50, f"{rotation:.2f}")

    # HEADER
    pair(0, "SECTION")
    pair(2, "HEADER")
    pair(9, "$ACADVER")
    pair(1, "AC1009")
    pair(9, "$INSUNITS")
    pair(70, 4)
    pair(9, "$EXTMIN")
    pair(10, "0.0")
    pair(20, "0.0")
    pair(30, "0.0")
    pair(9, "$EXTMAX")
    pair(10, f"{w:.4f}")
    pair(20, f"{h:.4f}")
    pair(30, "0.0")
    pair(0, "ENDSEC")

    # TABLES / LAYER
    pair(0, "SECTION")
    pair(2, "TABLES")
    pair(0, "TABLE")
    pair(2, "LAYER")
    pair(70, 5)
    for lname, color in (("VISIBLE", 7), ("ISOMETRIC", 4), ("DIMENSIONS", 5), ("TITLEBLOCK", 8), ("CENTERLINE", 1)):
        pair(0, "LAYER")
        pair(2, lname)
        pair(70, 0)
        pair(62, color)
        pair(6, "CONTINUOUS")
    pair(0, "ENDTAB")
    pair(0, "ENDSEC")

    # ENTITIES
    pair(0, "SECTION")
    pair(2, "ENTITIES")

    # Border frame
    dxf_line("TITLEBLOCK", m, m, w - m, m)
    dxf_line("TITLEBLOCK", w - m, m, w - m, h - m)
    dxf_line("TITLEBLOCK", w - m, h - m, m, h - m)
    dxf_line("TITLEBLOCK", m, h - m, m, m)

    # Projected views
    for vname in ("front", "top", "right", "iso"):
        v = layout["views"][vname]
        layer = "ISOMETRIC" if vname == "iso" else "VISIBLE"
        for (x0, y0), (x1, y1) in v["segments"]:
            dxf_line(layer, x0, y0, x1, y1)
        dxf_text("TITLEBLOCK", v["x"], v["y"] + v["height"] + 3.0, 3.2, v["label"])

    # Dimension lines & text
    for dim in layout["dimensions"]:
        off = dim["offset"]
        if dim["orientation"] == "horizontal":
            x1, x2, yb = dim["x1"], dim["x2"], dim["y1"]
            yd = yb + off
            dxf_line("DIMENSIONS", x1, yb, x1, yd - 1.5)
            dxf_line("DIMENSIONS", x2, yb, x2, yd - 1.5)
            dxf_line("DIMENSIONS", x1, yd, x2, yd)
            dxf_text("DIMENSIONS", 0.5 * (x1 + x2) - 8.0, yd + 1.4, 3.2, dim["label"])
        else:
            y1, y2, xb = dim["y1"], dim["y2"], dim["x1"]
            xd = xb + off
            dxf_line("DIMENSIONS", xb, y1, xd - 1.5, y1)
            dxf_line("DIMENSIONS", xb, y2, xd - 1.5, y2)
            dxf_line("DIMENSIONS", xd, y1, xd, y2)
            dxf_text("DIMENSIONS", xd - 2.0, 0.5 * (y1 + y2) - 8.0, 3.2, dim["label"], rotation=90.0)

    # Callout notes matching SVG
    if layout["callouts"]:
        cy = m + 12.0
        for idx, note in enumerate(layout["callouts"][:5]):
            dxf_text("DIMENSIONS", m + 6.0, cy + idx * 4.5, 2.8, note)

    # M13: Graphical scale bar matching SVG
    sb = layout["scale_bar"]
    sb_x = m + 6.0
    sb_y = m + 5.0
    sb_w = float(sb["sheet_len_mm"])
    sb_h = 2.4
    dxf_line("TITLEBLOCK", sb_x, sb_y, sb_x + sb_w, sb_y)
    dxf_line("TITLEBLOCK", sb_x + sb_w, sb_y, sb_x + sb_w, sb_y + sb_h)
    dxf_line("TITLEBLOCK", sb_x + sb_w, sb_y + sb_h, sb_x, sb_y + sb_h)
    dxf_line("TITLEBLOCK", sb_x, sb_y + sb_h, sb_x, sb_y)
    dxf_line("TITLEBLOCK", sb_x + 0.5 * sb_w, sb_y, sb_x + 0.5 * sb_w, sb_y + sb_h)
    dxf_line("TITLEBLOCK", sb_x, sb_y + 0.5 * sb_h, sb_x + 0.5 * sb_w, sb_y + 0.5 * sb_h)
    dxf_text("TITLEBLOCK", sb_x, sb_y + 3.6, 2.6, f"SCALE BAR: 0 .. {sb['real_mm']:.0f} mm ({layout['scale_label']})")

    # Title block lines & text
    tb_w, tb_h = 148.0, 34.0
    tb_x = w - m - 2.0 - tb_w
    tb_y = m + 2.0
    dxf_line("TITLEBLOCK", tb_x, tb_y, tb_x + tb_w, tb_y)
    dxf_line("TITLEBLOCK", tb_x + tb_w, tb_y, tb_x + tb_w, tb_y + tb_h)
    dxf_line("TITLEBLOCK", tb_x + tb_w, tb_y + tb_h, tb_x, tb_y + tb_h)
    dxf_line("TITLEBLOCK", tb_x, tb_y + tb_h, tb_x, tb_y)
    dxf_text("TITLEBLOCK", tb_x + 3.0, tb_y + 24.0, 3.6, f"{layout['title']} (REV {layout['revision']})")
    dxf_text("TITLEBLOCK", tb_x + 3.0, tb_y + 14.0, 3.0, f"SCALE {layout['scale_label']} | UNITS: mm | {layout['projection'].upper()}")
    dxf_text("TITLEBLOCK", tb_x + 3.0, tb_y + 4.0, 2.8, f"TOL: {layout['tolerance_class']}")

    pair(0, "ENDSEC")
    pair(0, "EOF")
    return ("\n".join(out) + "\n").encode("ascii")


def generate_engineering_drawing(
    geometry: mesh_mod.Mesh,
    *,
    title: str,
    part_id: str,
    revision: int,
    params: dict[str, Any] | None = None,
    tolerance_class: str = "ISO 2768-m (±0.10 mm)",
    projection: str = "third_angle",
    fmt: str = "svg",
) -> tuple[dict[str, bytes], dict[str, Any]]:
    """Generate SVG and/or R12 DXF drawing bytes plus structured layout metadata."""
    layout = _build_sheet_layout(
        geometry,
        title=title,
        part_id=part_id,
        revision=revision,
        params=params,
        tolerance_class=tolerance_class,
        projection=projection,
    )
    outputs: dict[str, bytes] = {}
    if fmt in ("svg", "both"):
        outputs["svg"] = _render_svg(layout)
    if fmt in ("dxf", "both"):
        outputs["dxf"] = _render_dxf_r12(layout)
    summary = {
        "title": layout["title"],
        "part_id": layout["part_id"],
        "revision": layout["revision"],
        "units": "mm",
        "sheet_mm": layout["sheet_mm"],
        "projection": layout["projection"],
        "scale": layout["scale"],
        "scale_label": layout["scale_label"],
        "tolerance_class": layout["tolerance_class"],
        "bbox_size_mm": layout["bbox_size_mm"],
        "volume_cm3": layout["volume_cm3"],
        "views": {
            name: {
                "label": v["label"],
                "segment_count": len(v["segments"]),
                "x": v["x"],
                "y": v["y"],
                "width": v["width"],
                "height": v["height"],
            }
            for name, v in layout["views"].items()
        },
        "dimensions": [
            {"id": d["id"], "value_mm": d["value_mm"], "label": d["label"]}
            for d in layout["dimensions"]
        ],
        "callouts": layout["callouts"],
    }
    return outputs, summary
