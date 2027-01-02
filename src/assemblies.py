"""Multi-part CAD assemblies: rigid 3D transforms, mates, interference check, and exploded view."""
from __future__ import annotations

import copy
import math
import re
from typing import Any
from uuid import uuid4

import mesh as mesh_mod
from storage import CadError

_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}\Z")
VALID_MATE_TYPES = frozenset({"coincident", "concentric", "distance", "offset", "parallel", "flush"})


def _clean_id(val: Any, prefix: str) -> str:
    if val is None or val == "":
        return f"{prefix}_{uuid4().hex[:8]}"
    text = str(val).strip()
    if not _ID_RE.fullmatch(text):
        raise CadError(400, "invalid_assembly", f"Invalid identifier '{text}'.")
    return text


def _vec3(raw: Any, default=(0.0, 0.0, 0.0), name="vector") -> list[float]:
    if raw is None:
        return [float(v) for v in default]
    if not isinstance(raw, list) or len(raw) != 3:
        raise CadError(400, "invalid_assembly", f"{name} must be a 3-element numeric list.")
    out: list[float] = []
    for v in raw:
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
            raise CadError(400, "invalid_assembly", f"{name} elements must be finite numbers.")
        if not (-100_000.0 <= float(v) <= 100_000.0):
            raise CadError(400, "invalid_assembly", f"{name} element out of range.")
        out.append(round(float(v), 6))
    return out


def normalize_component(raw: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise CadError(400, "invalid_assembly", "Assembly component must be an object.")
    part_id = str(raw.get("part_id") or "").strip()
    if not _ID_RE.fullmatch(part_id):
        raise CadError(400, "invalid_assembly", "Component requires a valid part_id.")
    iid = _clean_id(raw.get("instance_id") or raw.get("id"), "inst")
    tf = raw.get("transform") if isinstance(raw.get("transform"), dict) else {}
    pos = _vec3(tf.get("position_mm", raw.get("position_mm")), (0.0, 0.0, 0.0), "position_mm")
    rot = _vec3(tf.get("rotation_deg", raw.get("rotation_deg")), (0.0, 0.0, 0.0), "rotation_deg")
    return {
        "instance_id": iid,
        "part_id": part_id,
        "name": str(raw.get("name") or iid).strip()[:80],
        "transform": {"position_mm": pos, "rotation_deg": rot},
        "fixed": bool(raw.get("fixed", False)),
        "suppressed": bool(raw.get("suppressed", False)),
    }


def normalize_mate(raw: dict[str, Any], instance_ids: set[str]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise CadError(400, "invalid_assembly", "Mate must be an object.")
    mtype = str(raw.get("type") or "").strip().lower()
    if mtype not in VALID_MATE_TYPES:
        raise CadError(400, "invalid_assembly", f"Unsupported mate type '{mtype}'.")
    src = str(raw.get("source_instance") or "").strip()
    dst = str(raw.get("target_instance") or "").strip()
    if src not in instance_ids or dst not in instance_ids or src == dst:
        raise CadError(400, "invalid_assembly", "Mate requires two distinct existing component instance_ids.")
    axis = str(raw.get("axis") or "z").strip().lower()
    if axis not in ("x", "y", "z"):
        raise CadError(400, "invalid_assembly", "Mate axis must be 'x', 'y', or 'z'.")
    offset = raw.get("offset_mm", 0.0)
    if isinstance(offset, bool) or not isinstance(offset, (int, float)) or not math.isfinite(float(offset)):
        raise CadError(400, "invalid_assembly", "Mate offset_mm must be finite.")
    return {
        "mate_id": _clean_id(raw.get("mate_id") or raw.get("id"), "mate"),
        "type": mtype,
        "source_instance": src,
        "target_instance": dst,
        "axis": axis,
        "offset_mm": round(float(offset), 6),
    }


def _rotation_matrix_xyz(rx_deg: float, ry_deg: float, rz_deg: float):
    rx, ry, rz = math.radians(rx_deg), math.radians(ry_deg), math.radians(rz_deg)
    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)
    # R = Rz * Ry * Rx
    return (
        (cz * cy, cz * sy * sx - sz * cx, cz * sy * cx + sz * sx),
        (sz * cy, sz * sy * sx + cz * cx, sz * sy * cx - cz * sx),
        (-sy, cy * sx, cy * cx),
    )


def transform_mesh(src: mesh_mod.Mesh, position_mm: list[float], rotation_deg: list[float]) -> mesh_mod.Mesh:
    r = _rotation_matrix_xyz(*rotation_deg)
    tx, ty, tz = position_mm
    out = mesh_mod.Mesh()
    transformed_verts = []
    for vx, vy, vz in src.vertices:
        nx = r[0][0] * vx + r[0][1] * vy + r[0][2] * vz + tx
        ny = r[1][0] * vx + r[1][1] * vy + r[1][2] * vz + ty
        nz = r[2][0] * vx + r[2][1] * vy + r[2][2] * vz + tz
        transformed_verts.append((round(nx, 8), round(ny, 8), round(nz, 8)))
    out.vertices = transformed_verts
    out.faces = list(src.faces)
    return out


def _mesh_aabb(m: mesh_mod.Mesh) -> dict[str, Any]:
    if not m.vertices:
        return {"min": [0.0, 0.0, 0.0], "max": [0.0, 0.0, 0.0], "size": [0.0, 0.0, 0.0], "center": [0.0, 0.0, 0.0]}
    xs = [v[0] for v in m.vertices]
    ys = [v[1] for v in m.vertices]
    zs = [v[2] for v in m.vertices]
    lo = [round(min(xs), 6), round(min(ys), 6), round(min(zs), 6)]
    hi = [round(max(xs), 6), round(max(ys), 6), round(max(zs), 6)]
    size = [round(hi[i] - lo[i], 6) for i in range(3)]
    center = [round(0.5 * (lo[i] + hi[i]), 6) for i in range(3)]
    return {"min": lo, "max": hi, "size": size, "center": center}


def apply_mates(
    components: list[dict[str, Any]],
    mates: list[dict[str, Any]],
    part_meshes: dict[str, mesh_mod.Mesh],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Order-independently resolve active assembly mates via topological + iterative relaxation."""
    comps = copy.deepcopy(components)
    by_iid = {c["instance_id"]: c for c in comps}
    axis_map = {"x": 0, "y": 1, "z": 2}

    # Filter mates to active (non-suppressed) component pairs only
    active_mates = [
        m for m in mates
        if (m["source_instance"] in by_iid and not by_iid[m["source_instance"]].get("suppressed"))
        and (m["target_instance"] in by_iid and not by_iid[m["target_instance"]].get("suppressed"))
    ]

    # Topologically order mates from roots (fixed or non-target sources) outward
    targets = {m["target_instance"] for m in active_mates}
    ordered: list[dict[str, Any]] = []
    remaining = list(active_mates)
    resolved_nodes = {c["instance_id"] for c in comps if not c.get("suppressed") and (c.get("fixed") or c["instance_id"] not in targets)}
    while remaining:
        progressed = False
        nxt_rem = []
        for m in remaining:
            if m["source_instance"] in resolved_nodes:
                ordered.append(m)
                resolved_nodes.add(m["target_instance"])
                progressed = True
            else:
                nxt_rem.append(m)
        if not progressed:
            ordered.extend(nxt_rem)
            break
        remaining = nxt_rem

    # Iterative relaxation ensures order-independence even across mate chains
    max_passes = max(1, min(16, len(ordered) + 2))
    for _ in range(max_passes):
        max_delta = 0.0
        for mate in ordered:
            src = by_iid[mate["source_instance"]]
            dst = by_iid[mate["target_instance"]]
            if dst.get("fixed"):
                continue
            sm = part_meshes.get(src["part_id"])
            dm = part_meshes.get(dst["part_id"])
            if sm is None or dm is None or not sm.faces or not dm.faces:
                continue
            src_tf = transform_mesh(sm, src["transform"]["position_mm"], src["transform"]["rotation_deg"])
            dst_tf = transform_mesh(dm, dst["transform"]["position_mm"], dst["transform"]["rotation_deg"])
            sa = _mesh_aabb(src_tf)
            da = _mesh_aabb(dst_tf)
            ai = axis_map[mate["axis"]]
            mtype = mate["type"]
            off = float(mate.get("offset_mm", 0.0))

            if mtype == "parallel":
                if dst["transform"]["rotation_deg"] != list(src["transform"]["rotation_deg"]):
                    dst["transform"]["rotation_deg"] = list(src["transform"]["rotation_deg"])
                    max_delta = max(max_delta, 1.0)
            elif mtype in ("coincident", "distance", "offset"):
                delta = (sa["max"][ai] + off) - da["min"][ai]
                if abs(delta) > 1e-6:
                    dst["transform"]["position_mm"][ai] = round(dst["transform"]["position_mm"][ai] + delta, 6)
                    max_delta = max(max_delta, abs(delta))
            elif mtype == "flush":
                delta = (sa["min"][ai] + off) - da["min"][ai]
                if abs(delta) > 1e-6:
                    dst["transform"]["position_mm"][ai] = round(dst["transform"]["position_mm"][ai] + delta, 6)
                    max_delta = max(max_delta, abs(delta))
            elif mtype == "concentric":
                for idx in range(3):
                    if idx == ai:
                        continue
                    delta = sa["center"][idx] - da["center"][idx]
                    if abs(delta) > 1e-6:
                        dst["transform"]["position_mm"][idx] = round(dst["transform"]["position_mm"][idx] + delta, 6)
                        max_delta = max(max_delta, abs(delta))
        if max_delta <= 1e-5:
            break

    # Compute final mate residuals
    mate_status: list[dict[str, Any]] = []
    for mate in active_mates:
        src = by_iid[mate["source_instance"]]
        dst = by_iid[mate["target_instance"]]
        sm = part_meshes.get(src["part_id"])
        dm = part_meshes.get(dst["part_id"])
        err = 0.0
        if sm and dm and sm.faces and dm.faces:
            sa = _mesh_aabb(transform_mesh(sm, src["transform"]["position_mm"], src["transform"]["rotation_deg"]))
            da = _mesh_aabb(transform_mesh(dm, dst["transform"]["position_mm"], dst["transform"]["rotation_deg"]))
            ai = axis_map[mate["axis"]]
            off = float(mate.get("offset_mm", 0.0))
            mtype = mate["type"]
            if mtype in ("coincident", "distance", "offset"):
                err = abs((sa["max"][ai] + off) - da["min"][ai])
            elif mtype == "flush":
                err = abs((sa["min"][ai] + off) - da["min"][ai])
            elif mtype == "concentric":
                err = math.hypot(*(sa["center"][i] - da["center"][i] for i in range(3) if i != ai))
            elif mtype == "parallel":
                err = max(abs(a - b) for a, b in zip(src["transform"]["rotation_deg"], dst["transform"]["rotation_deg"]))
        mate_status.append({
            "mate_id": mate["mate_id"],
            "type": mate["type"],
            "residual_mm": round(err, 6),
            "satisfied": err <= 1e-3,
        })

    return comps, mate_status


def evaluate_assembly(
    assembly: dict[str, Any],
    part_meshes: dict[str, mesh_mod.Mesh],
    *,
    clearance_mm: float = 0.0,
    explode_factor: float | None = None,
) -> dict[str, Any]:
    """Compute world transforms, bounding-box interference/collision checks, and exploded offsets."""
    resolved_comps, mate_residuals = apply_mates(assembly.get("components", []), assembly.get("mates", []), part_meshes)
    active_entries = []
    for comp in resolved_comps:
        if comp.get("suppressed"):
            continue
        base_m = part_meshes.get(comp["part_id"])
        if base_m is None or not base_m.faces:
            continue
        world_m = transform_mesh(base_m, comp["transform"]["position_mm"], comp["transform"]["rotation_deg"])
        aabb = _mesh_aabb(world_m)
        active_entries.append((comp, world_m, aabb))

    # Assembly overall AABB & centroid
    if active_entries:
        glo = [round(min(e[2]["min"][i] for e in active_entries), 6) for i in range(3)]
        ghi = [round(max(e[2]["max"][i] for e in active_entries), 6) for i in range(3)]
        gsize = [round(ghi[i] - glo[i], 6) for i in range(3)]
        gcenter = [round(0.5 * (glo[i] + ghi[i]), 6) for i in range(3)]
    else:
        glo = ghi = gsize = gcenter = [0.0, 0.0, 0.0]

    # Exploded view offsets
    ef = float(assembly.get("explode_factor", 0.0) if explode_factor is None else explode_factor)
    exploded_components = []
    for idx, (comp, _wm, aabb) in enumerate(active_entries):
        vec = [aabb["center"][i] - gcenter[i] for i in range(3)]
        mag = math.hypot(*vec)
        if mag < 1e-4:
            dir_v = [0.0, 0.0, float(idx + 1)]
        else:
            dir_v = [v / mag for v in vec]
        scale = ef * max(15.0, max(gsize) * 0.35)
        offset = [round(dir_v[i] * scale, 4) for i in range(3)]
        pos = comp["transform"]["position_mm"]
        exploded_pos = [round(pos[i] + offset[i], 4) for i in range(3)]
        exploded_components.append({
            "instance_id": comp["instance_id"],
            "part_id": comp["part_id"],
            "name": comp["name"],
            "fixed": comp["fixed"],
            "position_mm": pos,
            "rotation_deg": comp["transform"]["rotation_deg"],
            "exploded_offset_mm": offset,
            "exploded_position_mm": exploded_pos,
            "world_bbox_mm": aabb,
        })

    # Pairwise interference / collision analysis (exact Euclidean distance predicate)
    tol = 1e-5
    collisions = []
    min_clearance = None
    for i in range(len(active_entries)):
        comp_a, _ma, ba = active_entries[i]
        for j in range(i + 1, len(active_entries)):
            comp_b, _mb, bb = active_entries[j]
            overlaps = []
            gaps = []
            for axis in range(3):
                ov = min(ba["max"][axis], bb["max"][axis]) - max(ba["min"][axis], bb["min"][axis])
                overlaps.append(ov)
                gaps.append(max(0.0, -ov))
            dist = math.hypot(*gaps)
            if min_clearance is None or dist < min_clearance:
                min_clearance = dist
            is_interfering = all(ov > tol for ov in overlaps)
            is_clearance_viol = (clearance_mm > tol) and (dist < clearance_mm - tol)
            if is_interfering or is_clearance_viol:
                pen_box = [round(max(0.0, ov), 6) for ov in overlaps]
                ov_vol = round(pen_box[0] * pen_box[1] * pen_box[2], 6)
                pen_depth = round(min(pen_box), 6)
                collisions.append({
                    "instance_a": comp_a["instance_id"],
                    "instance_b": comp_b["instance_id"],
                    "part_a": comp_a["part_id"],
                    "part_b": comp_b["part_id"],
                    "interfering": is_interfering,
                    "clearance_violation": is_clearance_viol,
                    "overlap_mm": pen_box,
                    "penetration_depth_mm": pen_depth,
                    "overlap_volume_mm3": ov_vol,
                    "distance_mm": round(dist, 6),
                })

    has_interference = any(c["interfering"] for c in collisions)
    collisions_truncated = len(collisions) > 32
    return {
        "assembly_id": assembly["assembly_id"],
        "name": assembly["name"],
        "revision": assembly["revision"],
        "explode_factor": round(ef, 4),
        "component_count": len(active_entries),
        "mate_count": len(assembly.get("mates", [])),
        "mates_satisfied": all(m["satisfied"] for m in mate_residuals),
        "mate_residuals": mate_residuals,
        "components": exploded_components[:64],
        "mates": list(assembly.get("mates", [])),
        "assembly_bbox_mm": {"min": glo, "max": ghi, "size": gsize, "center": gcenter},
        "interference": {
            "checked_pairs": len(active_entries) * max(0, len(active_entries) - 1) // 2,
            "has_interference": has_interference,
            "collision_count": sum(1 for c in collisions if c["interfering"]),
            "clearance_mm": round(float(clearance_mm), 6),
            "min_clearance_mm": round(min_clearance, 6) if min_clearance is not None else None,
            "collisions": collisions[:32],
            "collisions_truncated": collisions_truncated,
        },
    }


def merge_assembly_mesh(assembly: dict[str, Any], part_meshes: dict[str, mesh_mod.Mesh]) -> mesh_mod.Mesh:
    resolved, _ = apply_mates(assembly.get("components", []), assembly.get("mates", []), part_meshes)
    merged = mesh_mod.Mesh()
    for comp in resolved:
        if comp.get("suppressed"):
            continue
        base_m = part_meshes.get(comp["part_id"])
        if base_m is None or not base_m.faces:
            continue
        wm = transform_mesh(base_m, comp["transform"]["position_mm"], comp["transform"]["rotation_deg"])
        for i, j, k in wm.faces:
            merged.triangle(wm.vertices[i], wm.vertices[j], wm.vertices[k])
    return merged
