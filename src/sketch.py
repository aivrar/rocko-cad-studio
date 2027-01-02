"""2D parametric sketch entity validation, geometry normalization, and profile analysis."""
from __future__ import annotations

import math
import re
from typing import Any
from uuid import uuid4

from storage import CadError

VALID_PLANES = frozenset({"XY", "XZ", "YZ"})
VALID_ENTITY_TYPES = frozenset({"point", "line", "rectangle", "circle", "arc", "slot"})
_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}\Z")


def _finite(value: Any, name: str, *, minimum: float = -100_000.0, maximum: float = 100_000.0) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CadError(400, "invalid_sketch", f"Field '{name}' must be a finite number.")
    fval = float(value)
    if not math.isfinite(fval) or not (minimum <= fval <= maximum):
        raise CadError(400, "invalid_sketch", f"Field '{name}' is out of range ({minimum}..{maximum}).")
    return round(fval, 6)


def _clean_id(value: Any, prefix: str) -> str:
    if value is None or value == "":
        return f"{prefix}_{uuid4().hex[:8]}"
    text = str(value).strip()
    if not _ID_RE.fullmatch(text):
        raise CadError(400, "invalid_sketch", f"Invalid identifier '{text}'.")
    return text


def normalize_entity(raw: dict[str, Any], index: int = 0) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise CadError(400, "invalid_sketch", "Each sketch entity must be an object.")
    etype = str(raw.get("type") or "").strip().lower()
    if etype not in VALID_ENTITY_TYPES:
        raise CadError(
            400,
            "invalid_sketch",
            f"Unsupported sketch entity type '{etype}'. Expected one of: {sorted(VALID_ENTITY_TYPES)}.",
        )
    eid = _clean_id(raw.get("id"), f"e{index + 1}")
    construction = bool(raw.get("construction", False))
    fixed = bool(raw.get("fixed", False))

    if etype == "point":
        return {
            "id": eid,
            "type": "point",
            "x": _finite(raw.get("x", 0.0), "x"),
            "y": _finite(raw.get("y", 0.0), "y"),
            "fixed": fixed,
            "construction": construction,
        }
    if etype == "line":
        return {
            "id": eid,
            "type": "line",
            "x1": _finite(raw.get("x1", 0.0), "x1"),
            "y1": _finite(raw.get("y1", 0.0), "y1"),
            "x2": _finite(raw.get("x2", 10.0), "x2"),
            "y2": _finite(raw.get("y2", 0.0), "y2"),
            "fixed": fixed,
            "construction": construction,
        }
    if etype == "rectangle":
        return {
            "id": eid,
            "type": "rectangle",
            "x": _finite(raw.get("x", 0.0), "x"),
            "y": _finite(raw.get("y", 0.0), "y"),
            "width": _finite(raw.get("width", 20.0), "width", minimum=0.01, maximum=10_000.0),
            "height": _finite(raw.get("height", 20.0), "height", minimum=0.01, maximum=10_000.0),
            "fixed": fixed,
            "construction": construction,
        }
    if etype == "circle":
        if "radius" in raw:
            radius = _finite(raw["radius"], "radius", minimum=0.005, maximum=5_000.0)
        elif "diameter" in raw:
            radius = round(_finite(raw["diameter"], "diameter", minimum=0.01, maximum=10_000.0) / 2.0, 6)
        else:
            radius = 5.0
        return {
            "id": eid,
            "type": "circle",
            "cx": _finite(raw.get("cx", raw.get("x", 0.0)), "cx"),
            "cy": _finite(raw.get("cy", raw.get("y", 0.0)), "cy"),
            "radius": radius,
            "fixed": fixed,
            "construction": construction,
        }
    if etype == "arc":
        if "radius" in raw:
            radius = _finite(raw["radius"], "radius", minimum=0.005, maximum=5_000.0)
        elif "diameter" in raw:
            radius = round(_finite(raw["diameter"], "diameter", minimum=0.01, maximum=10_000.0) / 2.0, 6)
        else:
            radius = 10.0
        return {
            "id": eid,
            "type": "arc",
            "cx": _finite(raw.get("cx", raw.get("x", 0.0)), "cx"),
            "cy": _finite(raw.get("cy", raw.get("y", 0.0)), "cy"),
            "radius": radius,
            "start_angle_deg": _finite(raw.get("start_angle_deg", 0.0), "start_angle_deg", minimum=-360.0, maximum=360.0),
            "end_angle_deg": _finite(raw.get("end_angle_deg", 90.0), "end_angle_deg", minimum=-360.0, maximum=720.0),
            "fixed": fixed,
            "construction": construction,
        }
    # slot
    return {
        "id": eid,
        "type": "slot",
        "x1": _finite(raw.get("x1", 0.0), "x1"),
        "y1": _finite(raw.get("y1", 0.0), "y1"),
        "x2": _finite(raw.get("x2", 20.0), "x2"),
        "y2": _finite(raw.get("y2", 0.0), "y2"),
        "width": _finite(raw.get("width", 6.0), "width", minimum=0.01, maximum=10_000.0),
        "fixed": fixed,
        "construction": construction,
    }


def normalize_entities(raw_entities: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    if raw_entities is None:
        return []
    if not isinstance(raw_entities, list) or len(raw_entities) > 256:
        raise CadError(400, "invalid_sketch", "entities must be a list of at most 256 entities.")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for idx, item in enumerate(raw_entities):
        ent = normalize_entity(item, idx)
        if ent["id"] in seen:
            raise CadError(400, "duplicate_entity", f"Duplicate sketch entity ID '{ent['id']}'.")
        seen.add(ent["id"])
        out.append(ent)
    return out


def _arc_bounds(cx: float, cy: float, r: float, start_deg: float, end_deg: float) -> tuple[float, float, float, float]:
    lo = min(start_deg, end_deg)
    hi = max(start_deg, end_deg)
    angles = [lo, hi]
    if hi - lo >= 360.0:
        return cx - r, cy - r, cx + r, cy + r
    # Check cardinal angles k*90 deg within [lo, hi]
    k_start = math.ceil(lo / 90.0)
    k_end = math.floor(hi / 90.0)
    for k in range(k_start, k_end + 1):
        angles.append(k * 90.0)
    xs = [cx + r * math.cos(math.radians(a)) for a in angles]
    ys = [cy + r * math.sin(math.radians(a)) for a in angles]
    return min(xs), min(ys), max(xs), max(ys)


def entity_bounds(ent: dict[str, Any]) -> tuple[float, float, float, float]:
    etype = ent["type"]
    if etype == "point":
        return ent["x"], ent["y"], ent["x"], ent["y"]
    if etype == "line":
        return min(ent["x1"], ent["x2"]), min(ent["y1"], ent["y2"]), max(ent["x1"], ent["x2"]), max(ent["y1"], ent["y2"])
    if etype == "rectangle":
        return ent["x"], ent["y"], ent["x"] + ent["width"], ent["y"] + ent["height"]
    if etype == "circle":
        r = ent["radius"]
        return ent["cx"] - r, ent["cy"] - r, ent["cx"] + r, ent["cy"] + r
    if etype == "arc":
        return _arc_bounds(ent["cx"], ent["cy"], ent["radius"], ent["start_angle_deg"], ent["end_angle_deg"])
    # slot
    r = ent["width"] * 0.5
    return (
        min(ent["x1"], ent["x2"]) - r,
        min(ent["y1"], ent["y2"]) - r,
        max(ent["x1"], ent["x2"]) + r,
        max(ent["y1"], ent["y2"]) + r,
    )


def extract_closed_line_loops(
    line_segments: list[tuple[tuple[float, float], tuple[float, float]]]
) -> list[list[tuple[float, float]]]:
    """Extract independent closed polygon loops from connected 2D line segments."""
    if len(line_segments) < 3:
        return []

    def qkey(pt: tuple[float, float]) -> tuple[int, int]:
        return (round(pt[0] * 1000), round(pt[1] * 1000))

    adj: dict[tuple[int, int], list[tuple[int, tuple[float, float]]]] = {}
    for idx, (p0, p1) in enumerate(line_segments):
        k0, k1 = qkey(p0), qkey(p1)
        if k0 == k1:
            continue
        adj.setdefault(k0, []).append((idx, p1))
        adj.setdefault(k1, []).append((idx, p0))

    used: set[int] = set()
    loops: list[list[tuple[float, float]]] = []
    for idx, (p0, p1) in enumerate(line_segments):
        if idx in used:
            continue
        k0, k1 = qkey(p0), qkey(p1)
        if k0 == k1:
            continue
        used.add(idx)
        chain = [p0, p1]
        curr = k1
        guard = len(line_segments) + 4
        while curr != k0 and guard > 0:
            guard -= 1
            nxt = None
            for eidx, dest in adj.get(curr, ()):
                if eidx not in used:
                    used.add(eidx)
                    nxt = dest
                    break
            if nxt is None:
                break
            chain.append(nxt)
            curr = qkey(nxt)
        if curr == k0 and len(chain) >= 4:
            chain.pop()
            loops.append(chain)
    return loops


def polygon_signed_area(loop: list[tuple[float, float]]) -> float:
    n = len(loop)
    if n < 3:
        return 0.0
    total = 0.0
    for i in range(n):
        x0, y0 = loop[i]
        x1, y1 = loop[(i + 1) % n]
        total += x0 * y1 - x1 * y0
    return 0.5 * total


def extract_profile_polygons(entities: list[dict[str, Any]], circle_segments: int = 24) -> list[list[tuple[float, float]]]:
    """Convert all closed non-construction sketch profiles into 2D polygon loops (mm)."""
    polys: list[list[tuple[float, float]]] = []
    lines: list[tuple[tuple[float, float], tuple[float, float]]] = []
    for ent in entities:
        if ent.get("construction"):
            continue
        et = ent["type"]
        if et == "rectangle":
            x, y, w, h = ent["x"], ent["y"], ent["width"], ent["height"]
            polys.append([(x, y), (x + w, y), (x + w, y + h), (x, y + h)])
        elif et == "circle":
            cx, cy, r = ent["cx"], ent["cy"], ent["radius"]
            polys.append([
                (cx + r * math.cos(i * math.tau / circle_segments), cy + r * math.sin(i * math.tau / circle_segments))
                for i in range(circle_segments)
            ])
        elif et == "slot":
            x1, y1, x2, y2, w = ent["x1"], ent["y1"], ent["x2"], ent["y2"], ent["width"]
            r = w * 0.5
            dx, dy = x2 - x1, y2 - y1
            base_ang = math.atan2(dy, dx) if math.hypot(dx, dy) > 1e-6 else 0.0
            half_segs = max(6, circle_segments // 2)
            pts = []
            for k in range(half_segs + 1):
                a = base_ang - math.pi * 0.5 + math.pi * k / half_segs
                pts.append((x2 + r * math.cos(a), y2 + r * math.sin(a)))
            for k in range(half_segs + 1):
                a = base_ang + math.pi * 0.5 + math.pi * k / half_segs
                pts.append((x1 + r * math.cos(a), y1 + r * math.sin(a)))
            polys.append(pts)
        elif et == "line":
            lines.append(((ent["x1"], ent["y1"]), (ent["x2"], ent["y2"])))
    polys.extend(extract_closed_line_loops(lines))
    return polys


def summarize_profile(entities: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute 2D sketch bounds, perimeter, closed-profile counts, and signed area estimate."""
    if not entities:
        return {
            "entity_count": 0,
            "construction_count": 0,
            "closed_profile_count": 0,
            "bounds_mm": {"min_x": 0.0, "min_y": 0.0, "max_x": 0.0, "max_y": 0.0, "width": 0.0, "height": 0.0},
            "perimeter_mm": 0.0,
            "area_mm2": 0.0,
        }

    min_x = min_y = float("inf")
    max_x = max_y = float("-inf")
    construction_count = 0
    closed_count = 0
    perimeter = 0.0
    area = 0.0
    line_segments: list[tuple[tuple[float, float], tuple[float, float]]] = []

    for ent in entities:
        x0, y0, x1, y1 = entity_bounds(ent)
        min_x = min(min_x, x0)
        min_y = min(min_y, y0)
        max_x = max(max_x, x1)
        max_y = max(max_y, y1)
        if ent.get("construction"):
            construction_count += 1
            continue
        etype = ent["type"]
        if etype == "rectangle":
            closed_count += 1
            perimeter += 2.0 * (ent["width"] + ent["height"])
            area += ent["width"] * ent["height"]
        elif etype == "circle":
            closed_count += 1
            perimeter += math.tau * ent["radius"]
            area += math.pi * ent["radius"] * ent["radius"]
        elif etype == "slot":
            closed_count += 1
            length = math.hypot(ent["x2"] - ent["x1"], ent["y2"] - ent["y1"])
            r = ent["width"] * 0.5
            perimeter += 2.0 * length + math.tau * r
            area += length * ent["width"] + math.pi * r * r
        elif etype == "line":
            length = math.hypot(ent["x2"] - ent["x1"], ent["y2"] - ent["y1"])
            perimeter += length
            line_segments.append(((ent["x1"], ent["y1"]), (ent["x2"], ent["y2"])))
        elif etype == "arc":
            span = abs(ent["end_angle_deg"] - ent["start_angle_deg"])
            perimeter += ent["radius"] * math.radians(span)

    # Detect ALL independent closed loops formed by connected line segments and add their areas.
    for loop in extract_closed_line_loops(line_segments):
        closed_count += 1
        area += abs(polygon_signed_area(loop))

    return {
        "entity_count": len(entities),
        "construction_count": construction_count,
        "closed_profile_count": closed_count,
        "bounds_mm": {
            "min_x": round(min_x, 6),
            "min_y": round(min_y, 6),
            "max_x": round(max_x, 6),
            "max_y": round(max_y, 6),
            "width": round(max_x - min_x, 6),
            "height": round(max_y - min_y, 6),
        },
        "perimeter_mm": round(perimeter, 6),
        "area_mm2": round(area, 6),
    }
