"""Dependency-aware parametric feature tree, rollback/suppress, and exact 3D CSG regeneration."""
from __future__ import annotations

import copy
import math
import re
from typing import Any, Callable
from uuid import uuid4

import mesh as mesh_mod
import sketch as sketch_mod
from storage import CadError

VALID_FEATURE_TYPES = frozenset({
    "base_template",
    "extrude",
    "cut",
    "revolve",
    "fillet",
    "chamfer",
    "linear_pattern",
    "circular_pattern",
    "shell",
})

_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}\Z")
_CSG_EPS = 1e-5
_COPLANAR = 0
_FRONT = 1
_BACK = 2
_SPANNING = 3


def _clean_fid(value: Any, prefix: str = "feat") -> str:
    if value is None or value == "":
        return f"{prefix}_{uuid4().hex[:8]}"
    text = str(value).strip()
    if not _ID_RE.fullmatch(text):
        raise CadError(400, "invalid_feature", f"Invalid feature ID '{text}'.")
    return text


def _num(val: Any, name: str, lo: float = -10_000.0, hi: float = 10_000.0) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)):
        raise CadError(400, "invalid_feature", f"Feature parameter '{name}' must be a finite number.")
    fval = float(val)
    if not (lo <= fval <= hi):
        raise CadError(400, "invalid_feature", f"Feature parameter '{name}' must be between {lo} and {hi}.")
    return round(fval, 6)


def default_tree_for_part(part: dict[str, Any]) -> dict[str, Any]:
    """Initialize a dependency-aware feature tree anchored on the part's parametric template."""
    return {
        "part_id": part["part_id"],
        "features": [
            {
                "feature_id": "base_0",
                "name": f"Base ({part['template']})",
                "type": "base_template",
                "depends_on": [],
                "suppressed": False,
                "params": copy.deepcopy(part["params"]),
            }
        ],
        "rollback_index": None,
        "revision": 1,
    }


def has_custom_active_state(tree: dict[str, Any] | None) -> bool:
    """Return True if the tree evaluates differently from the unmodified base_template."""
    if tree is None:
        return False
    features = tree.get("features") or []
    rollback_index = tree.get("rollback_index")
    max_idx = (len(features) - 1) if rollback_index is None else max(-1, min(int(rollback_index), len(features) - 1))
    active_ids: set[str] = set()
    active_feats: list[dict[str, Any]] = []
    for idx, feat in enumerate(features):
        if idx > max_idx or feat.get("suppressed"):
            continue
        if any(dep not in active_ids for dep in feat.get("depends_on", [])):
            continue
        active_ids.add(feat["feature_id"])
        active_feats.append(feat)
    if len(active_feats) == 1 and active_feats[0]["type"] == "base_template":
        return False
    return True


def normalize_feature(raw: dict[str, Any], existing_ids: set[str], default_parent: str | None = None) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise CadError(400, "invalid_feature", "Feature definition must be an object.")
    ftype = str(raw.get("type") or "").strip().lower()
    if ftype not in VALID_FEATURE_TYPES:
        raise CadError(
            400,
            "invalid_feature",
            f"Unsupported feature type '{ftype}'. Expected one of: {sorted(VALID_FEATURE_TYPES)}.",
        )
    fid = _clean_fid(raw.get("feature_id") or raw.get("id"))
    name = str(raw.get("name") or f"{ftype.replace('_', ' ').title()} ({fid})").strip()[:80]
    suppressed = bool(raw.get("suppressed", False))
    params = dict(raw.get("params") or {})

    deps_raw = raw.get("depends_on")
    if deps_raw is None:
        target = params.get("target_feature_id")
        if target:
            deps = [str(target)]
        elif default_parent and ftype != "base_template":
            deps = [default_parent]
        else:
            deps = []
    else:
        if not isinstance(deps_raw, list):
            raise CadError(400, "invalid_feature", "depends_on must be an array of feature IDs.")
        deps = [str(d).strip() for d in deps_raw if str(d).strip()]

    for d in deps:
        if d == fid:
            raise CadError(400, "dependency_cycle", f"Feature '{fid}' cannot depend on itself.")
        if d not in existing_ids:
            raise CadError(400, "unknown_dependency", f"Dependency feature '{d}' does not exist.")

    if ftype in ("extrude", "cut"):
        sketch_id = params.get("sketch_id")
        params["depth_mm"] = _num(params.get("depth_mm", params.get("height_mm", 8.0)), "depth_mm", 0.05, 5000.0)
        if sketch_id is not None and str(sketch_id).strip():
            params["sketch_id"] = _clean_fid(sketch_id, prefix="sk")
            params["shape"] = "sketch"
        else:
            params.pop("sketch_id", None)
            params["shape"] = str(params.get("shape", "box")).lower()
            if params["shape"] not in ("box", "cylinder"):
                raise CadError(400, "invalid_feature", f"{ftype} shape must be 'box' or 'cylinder' (or supply sketch_id).")
            if params["shape"] == "box":
                params["width_mm"] = _num(params.get("width_mm", 16.0), "width_mm", 0.05, 5000.0)
                params["length_mm"] = _num(params.get("length_mm", 16.0), "length_mm", 0.05, 5000.0)
            else:
                params["diameter_mm"] = _num(params.get("diameter_mm", 10.0), "diameter_mm", 0.05, 5000.0)
        origin = params.get("origin_mm", [0.0, 0.0, 0.0])
        if not isinstance(origin, list) or len(origin) != 3:
            raise CadError(400, "invalid_feature", "origin_mm must be [x, y, z].")
        params["origin_mm"] = [_num(v, "origin_mm") for v in origin]
    elif ftype == "revolve":
        params["outer_radius_mm"] = _num(params.get("outer_radius_mm", 18.0), "outer_radius_mm", 0.2, 2000.0)
        params["inner_radius_mm"] = _num(params.get("inner_radius_mm", 6.0), "inner_radius_mm", 0.0, 1999.0)
        if params["inner_radius_mm"] >= params["outer_radius_mm"] - 0.05:
            raise CadError(400, "invalid_feature", "revolve outer_radius_mm must exceed inner_radius_mm.")
        params["height_mm"] = _num(params.get("height_mm", 12.0), "height_mm", 0.1, 5000.0)
        params["angle_deg"] = _num(params.get("angle_deg", 360.0), "angle_deg", 10.0, 360.0)
        origin = params.get("origin_mm", [0.0, 0.0, 0.0])
        if not isinstance(origin, list) or len(origin) != 3:
            raise CadError(400, "invalid_feature", "origin_mm must be [x, y, z].")
        params["origin_mm"] = [_num(v, "origin_mm") for v in origin]
    elif ftype == "fillet":
        params["radius_mm"] = _num(params.get("radius_mm", 1.5), "radius_mm", 0.05, 200.0)
        edges = str(params.get("edges", "vertical")).lower()
        if edges not in ("vertical", "top", "all"):
            raise CadError(400, "invalid_feature", "fillet edges must be 'vertical', 'top', or 'all'.")
        params["edges"] = edges
    elif ftype == "chamfer":
        params["distance_mm"] = _num(params.get("distance_mm", 1.0), "distance_mm", 0.05, 200.0)
        edges = str(params.get("edges", "vertical")).lower()
        if edges not in ("vertical", "top", "all"):
            raise CadError(400, "invalid_feature", "chamfer edges must be 'vertical', 'top', or 'all'.")
        params["edges"] = edges
    elif ftype == "shell":
        params["wall_thickness_mm"] = _num(params.get("wall_thickness_mm", 2.0), "wall_thickness_mm", 0.2, 200.0)
        open_face = str(params.get("open_face", "+Z")).upper()
        if open_face not in ("+Z", "-Z"):
            raise CadError(400, "invalid_feature", "shell open_face must be '+Z' or '-Z'.")
        params["open_face"] = open_face
    elif ftype == "linear_pattern":
        params["count_x"] = int(_num(params.get("count_x", 2), "count_x", 1, 16))
        params["count_y"] = int(_num(params.get("count_y", 1), "count_y", 1, 16))
        params["spacing_x_mm"] = _num(params.get("spacing_x_mm", 20.0), "spacing_x_mm", -2000.0, 2000.0)
        params["spacing_y_mm"] = _num(params.get("spacing_y_mm", 20.0), "spacing_y_mm", -2000.0, 2000.0)
        if params.get("target_feature_id") is not None:
            tid = _clean_fid(params["target_feature_id"])
            if tid not in existing_ids:
                raise CadError(400, "unknown_dependency", f"Pattern target_feature_id '{tid}' does not exist.")
            params["target_feature_id"] = tid
    elif ftype == "circular_pattern":
        params["count"] = int(_num(params.get("count", 4), "count", 2, 24))
        params["radius_mm"] = _num(params.get("radius_mm", 20.0), "radius_mm", 0.5, 2000.0)
        params["angle_deg"] = _num(params.get("angle_deg", 360.0), "angle_deg", 15.0, 360.0)
        center = params.get("center_mm", [0.0, 0.0])
        if not isinstance(center, list) or len(center) != 2:
            raise CadError(400, "invalid_feature", "circular_pattern center_mm must be [cx, cy].")
        params["center_mm"] = [_num(v, "center_mm") for v in center]
        if params.get("target_feature_id") is not None:
            tid = _clean_fid(params["target_feature_id"])
            if tid not in existing_ids:
                raise CadError(400, "unknown_dependency", f"Pattern target_feature_id '{tid}' does not exist.")
            params["target_feature_id"] = tid

    return {
        "feature_id": fid,
        "name": name,
        "type": ftype,
        "depends_on": deps,
        "suppressed": suppressed,
        "params": params,
    }


def validate_topological_order(features: list[dict[str, Any]]) -> list[str]:
    """Validate that features form an acyclic DAG ordered after all dependencies."""
    by_id = {f["feature_id"]: f for f in features}
    index_of = {f["feature_id"]: idx for idx, f in enumerate(features)}
    visiting: set[str] = set()
    visited: set[str] = set()
    topo: list[str] = []

    def dfs(fid: str) -> None:
        if fid in visited:
            return
        if fid in visiting:
            raise CadError(409, "dependency_cycle", f"Cycle detected involving feature '{fid}'.")
        visiting.add(fid)
        for dep in by_id[fid].get("depends_on", []):
            if dep not in by_id:
                raise CadError(400, "unknown_dependency", f"Missing dependency '{dep}' for '{fid}'.")
            if index_of[dep] >= index_of[fid]:
                raise CadError(
                    409,
                    "dependency_violation",
                    f"Feature '{fid}' cannot precede its dependency '{dep}'.",
                )
            dfs(dep)
        visiting.remove(fid)
        visited.add(fid)
        topo.append(fid)

    for f in features:
        dfs(f["feature_id"])
    return topo


# ---------------------------------------------------------------------------
# Exact 3D BSP-tree CSG Engine (union & subtract, pure Python)
# ---------------------------------------------------------------------------

class _Plane:
    __slots__ = ("nx", "ny", "nz", "w")

    def __init__(self, nx: float, ny: float, nz: float, w: float) -> None:
        self.nx = nx
        self.ny = ny
        self.nz = nz
        self.w = w

    @staticmethod
    def from_points(
        a: tuple[float, float, float],
        b: tuple[float, float, float],
        c: tuple[float, float, float],
    ) -> _Plane | None:
        abx, aby, abz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
        acx, acy, acz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
        nx = aby * acz - abz * acy
        ny = abz * acx - abx * acz
        nz = abx * acy - aby * acx
        mag = math.sqrt(nx * nx + ny * ny + nz * nz)
        if mag < 1e-12:
            return None
        inv = 1.0 / mag
        nx *= inv
        ny *= inv
        nz *= inv
        w = nx * a[0] + ny * a[1] + nz * a[2]
        return _Plane(nx, ny, nz, w)

    def flip(self) -> None:
        self.nx = -self.nx
        self.ny = -self.ny
        self.nz = -self.nz
        self.w = -self.w

    def clone(self) -> _Plane:
        return _Plane(self.nx, self.ny, self.nz, self.w)

    def split_polygon(
        self,
        poly: _Poly,
        coplanar_front: list[_Poly],
        coplanar_back: list[_Poly],
        front: list[_Poly],
        back: list[_Poly],
    ) -> None:
        nx, ny, nz, w = self.nx, self.ny, self.nz, self.w
        verts = poly.vertices
        n = len(verts)
        poly_type = 0
        types = [0] * n
        dists = [0.0] * n
        for i in range(n):
            v = verts[i]
            t = nx * v[0] + ny * v[1] + nz * v[2] - w
            dists[i] = t
            if t < -_CSG_EPS:
                vt = _BACK
            elif t > _CSG_EPS:
                vt = _FRONT
            else:
                vt = _COPLANAR
            poly_type |= vt
            types[i] = vt

        if poly_type == _COPLANAR:
            dot = nx * poly.plane.nx + ny * poly.plane.ny + nz * poly.plane.nz
            if dot > 0.0:
                coplanar_front.append(poly)
            else:
                coplanar_back.append(poly)
        elif poly_type == _FRONT:
            front.append(poly)
        elif poly_type == _BACK:
            back.append(poly)
        else:
            f_verts: list[tuple[float, float, float]] = []
            b_verts: list[tuple[float, float, float]] = []
            for i in range(n):
                j = (i + 1) % n
                ti, tj = types[i], types[j]
                vi, vj = verts[i], verts[j]
                if ti != _BACK:
                    f_verts.append(vi)
                if ti != _FRONT:
                    b_verts.append(vi)
                if (ti | tj) == _SPANNING:
                    denom = dists[i] - dists[j]
                    t = dists[i] / denom if abs(denom) > 1e-15 else 0.5
                    t = 0.0 if t < 0.0 else (1.0 if t > 1.0 else t)
                    mid = (
                        vi[0] + (vj[0] - vi[0]) * t,
                        vi[1] + (vj[1] - vi[1]) * t,
                        vi[2] + (vj[2] - vi[2]) * t,
                    )
                    f_verts.append(mid)
                    b_verts.append(mid)
            if len(f_verts) >= 3:
                front.append(_Poly(f_verts, poly.plane.clone()))
            if len(b_verts) >= 3:
                back.append(_Poly(b_verts, poly.plane.clone()))


class _Poly:
    __slots__ = ("vertices", "plane")

    def __init__(self, vertices: list[tuple[float, float, float]], plane: _Plane) -> None:
        self.vertices = vertices
        self.plane = plane

    def clone(self) -> _Poly:
        return _Poly(list(self.vertices), self.plane.clone())

    def flip(self) -> None:
        self.vertices.reverse()
        self.plane.flip()


def _choose_splitter(polygons: list[_Poly]) -> _Plane:
    """Pick a balanced low-split plane to keep BSP depth logarithmic."""
    n = len(polygons)
    if n <= 4:
        return polygons[0].plane.clone()
    sample_count = min(10, n)
    step = max(1, n // sample_count)
    best_plane = polygons[0].plane
    best_score = float("inf")
    seen_planes: set[tuple[int, int, int, int]] = set()
    # Evaluate against a bounded subsample when n is large
    eval_step = max(1, n // 48)
    eval_polys = polygons[::eval_step]
    for idx in range(0, n, step):
        pl = polygons[idx].plane
        pkey = (round(pl.nx * 100), round(pl.ny * 100), round(pl.nz * 100), round(pl.w * 10))
        if pkey in seen_planes:
            continue
        seen_planes.add(pkey)
        f_cnt = b_cnt = s_cnt = 0
        nx, ny, nz, w = pl.nx, pl.ny, pl.nz, pl.w
        for p in eval_polys:
            pt = 0
            for v in p.vertices:
                t = nx * v[0] + ny * v[1] + nz * v[2] - w
                if t < -_CSG_EPS:
                    pt |= _BACK
                elif t > _CSG_EPS:
                    pt |= _FRONT
            if pt == _FRONT:
                f_cnt += 1
            elif pt == _BACK:
                b_cnt += 1
            elif pt == _SPANNING:
                s_cnt += 1
        # Slightly prefer axis-aligned planes for cleaner box/plate splits
        axis_bonus = -0.5 if (abs(nx) > 0.999 or abs(ny) > 0.999 or abs(nz) > 0.999) else 0.0
        score = abs(f_cnt - b_cnt) + 3.0 * s_cnt + axis_bonus
        if score < best_score:
            best_score = score
            best_plane = pl
    return best_plane.clone()


class _BSPNode:
    __slots__ = ("plane", "front", "back", "polygons")

    def __init__(self, polygons: list[_Poly] | None = None) -> None:
        self.plane: _Plane | None = None
        self.front: _BSPNode | None = None
        self.back: _BSPNode | None = None
        self.polygons: list[_Poly] = []
        if polygons:
            self.build(polygons)

    def invert(self) -> None:
        stack = [self]
        while stack:
            node = stack.pop()
            for p in node.polygons:
                p.flip()
            if node.plane is not None:
                node.plane.flip()
            node.front, node.back = node.back, node.front
            if node.front is not None:
                stack.append(node.front)
            if node.back is not None:
                stack.append(node.back)

    def clip_polygons(self, polygons: list[_Poly]) -> list[_Poly]:
        if self.plane is None:
            return list(polygons)
        out: list[_Poly] = []
        stack: list[tuple[_BSPNode, list[_Poly]]] = [(self, polygons)]
        while stack:
            node, polys = stack.pop()
            if not polys:
                continue
            if node.plane is None:
                out.extend(polys)
                continue
            front: list[_Poly] = []
            back: list[_Poly] = []
            pl = node.plane
            for p in polys:
                pl.split_polygon(p, front, back, front, back)
            if front:
                if node.front is not None:
                    stack.append((node.front, front))
                else:
                    out.extend(front)
            if back and node.back is not None:
                stack.append((node.back, back))
        return out

    def clip_to(self, bsp: _BSPNode) -> None:
        stack = [self]
        while stack:
            node = stack.pop()
            if node.polygons:
                node.polygons = bsp.clip_polygons(node.polygons)
            if node.front is not None:
                stack.append(node.front)
            if node.back is not None:
                stack.append(node.back)

    def all_polygons(self) -> list[_Poly]:
        out: list[_Poly] = []
        stack = [self]
        while stack:
            node = stack.pop()
            if node.polygons:
                out.extend(node.polygons)
            if node.front is not None:
                stack.append(node.front)
            if node.back is not None:
                stack.append(node.back)
        return out

    def build(self, polygons: list[_Poly]) -> None:
        if not polygons:
            return
        stack: list[tuple[_BSPNode, list[_Poly]]] = [(self, polygons)]
        while stack:
            node, polys = stack.pop()
            if not polys:
                continue
            if node.plane is None:
                node.plane = _choose_splitter(polys)
            front: list[_Poly] = []
            back: list[_Poly] = []
            pl = node.plane
            for p in polys:
                pl.split_polygon(p, node.polygons, node.polygons, front, back)
            if front:
                if node.front is None:
                    node.front = _BSPNode()
                stack.append((node.front, front))
            if back:
                if node.back is None:
                    node.back = _BSPNode()
                stack.append((node.back, back))


def _mesh_bbox(m: mesh_mod.Mesh) -> tuple[float, float, float, float, float, float] | None:
    if not m.vertices:
        return None
    xs = [v[0] for v in m.vertices]
    ys = [v[1] for v in m.vertices]
    zs = [v[2] for v in m.vertices]
    return (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))


def _bbox_overlaps(
    a: tuple[float, float, float, float, float, float],
    b: tuple[float, float, float, float, float, float],
    eps: float = 1e-4,
) -> bool:
    return (
        a[0] <= b[3] + eps
        and a[3] >= b[0] - eps
        and a[1] <= b[4] + eps
        and a[4] >= b[1] - eps
        and a[2] <= b[5] + eps
        and a[5] >= b[2] - eps
    )


def _mesh_to_polys(m: mesh_mod.Mesh) -> list[_Poly]:
    polys: list[_Poly] = []
    verts = m.vertices
    for i, j, k in m.faces:
        a, b, c = verts[i], verts[j], verts[k]
        pl = _Plane.from_points(a, b, c)
        if pl is not None:
            polys.append(_Poly([a, b, c], pl))
    return polys


def _snap_pt(p: tuple[float, float, float], ndigits: int = 5) -> tuple[float, float, float]:
    return (
        round(float(p[0]), ndigits) or 0.0,
        round(float(p[1]), ndigits) or 0.0,
        round(float(p[2]), ndigits) or 0.0,
    )


def _weld_and_dedupe_triangles(
    raw_tris: list[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]],
    tol: float = 5e-5,
) -> tuple[list[tuple[float, float, float]], list[tuple[int, int, int]]]:
    """Weld near-coincident vertices within tol and cancel exact opposite-winding duplicate faces."""
    inv_cell = 1.0 / max(tol * 2.0, 1e-6)
    grid: dict[tuple[int, int, int], list[int]] = {}
    verts: list[tuple[float, float, float]] = []
    tol2 = tol * tol

    def get_vid(pt: tuple[float, float, float]) -> int:
        x, y, z = float(pt[0]), float(pt[1]), float(pt[2])
        cx, cy, cz = int(math.floor(x * inv_cell)), int(math.floor(y * inv_cell)), int(math.floor(z * inv_cell))
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for idx in grid.get((cx + dx, cy + dy, cz + dz), ()):
                        vx, vy, vz = verts[idx]
                        if (vx - x) ** 2 + (vy - y) ** 2 + (vz - z) ** 2 <= tol2:
                            return idx
        idx = len(verts)
        verts.append(_snap_pt((x, y, z), 6))
        grid.setdefault((cx, cy, cz), []).append(idx)
        return idx

    # Cancel exact opposite-winding duplicate pairs and identical duplicates
    tri_counts: dict[tuple[int, int, int], int] = {}
    for a, b, c in raw_tris:
        ia, ib, ic = get_vid(a), get_vid(b), get_vid(c)
        if ia == ib or ib == ic or ic == ia:
            continue
        # Canonical cyclic rotation starting with minimum vertex index
        if ia < ib and ia < ic:
            canon = (ia, ib, ic)
            rev = (ia, ic, ib)
        elif ib < ic:
            canon = (ib, ic, ia)
            rev = (ib, ia, ic)
        else:
            canon = (ic, ia, ib)
            rev = (ic, ib, ia)
        if tri_counts.get(rev, 0) > 0:
            tri_counts[rev] -= 1
            if tri_counts[rev] == 0:
                del tri_counts[rev]
        else:
            tri_counts[canon] = tri_counts.get(canon, 0) + 1

    faces: list[tuple[int, int, int]] = []
    for tri, cnt in tri_counts.items():
        # Emit each surviving unique oriented face once
        if cnt > 0:
            faces.append(tri)
    return verts, faces


def _stitch_t_junctions(
    verts: list[tuple[float, float, float]],
    faces: list[tuple[int, int, int]],
    tol: float = 2e-4,
) -> list[tuple[int, int, int]]:
    """Eliminate T-junctions on open edges by splitting straddling triangles into conforming fans (C01/C02)."""
    tol2 = tol * tol
    cur_faces = list(faces)

    for _pass in range(8):
        dir_counts: dict[tuple[int, int], int] = {}
        for ia, ib, ic in cur_faces:
            for u, v in ((ia, ib), (ib, ic), (ic, ia)):
                dir_counts[(u, v)] = dir_counts.get((u, v), 0) + 1

        open_directed: set[tuple[int, int]] = set()
        open_verts: set[int] = set()
        for (u, v), cnt in dir_counts.items():
            if cnt > dir_counts.get((v, u), 0):
                open_directed.add((u, v))
                open_verts.add(u)
                open_verts.add(v)
        if not open_directed:
            break

        open_vert_list = list(open_verts)
        # Precompute split vertices for every open directed edge (u, v)
        edge_splits: dict[tuple[int, int], list[int]] = {}
        for u, v in open_directed:
            ux, uy, uz = verts[u]
            vx, vy, vz = verts[v]
            dx, dy, dz = vx - ux, vy - uy, vz - uz
            len2 = dx * dx + dy * dy + dz * dz
            if len2 < 1e-12:
                continue
            min_x, max_x = (ux, vx) if ux <= vx else (vx, ux)
            min_y, max_y = (uy, vy) if uy <= vy else (vy, uy)
            min_z, max_z = (uz, vz) if uz <= vz else (vz, uz)
            hits: list[tuple[float, int]] = []
            for p in open_vert_list:
                if p == u or p == v:
                    continue
                px, py, pz = verts[p]
                if (
                    px < min_x - tol or px > max_x + tol
                    or py < min_y - tol or py > max_y + tol
                    or pz < min_z - tol or pz > max_z + tol
                ):
                    continue
                t = ((px - ux) * dx + (py - uy) * dy + (pz - uz) * dz) / len2
                if t <= 1e-5 or t >= 1.0 - 1e-5:
                    continue
                qx, qy, qz = ux + t * dx, uy + t * dy, uz + t * dz
                if (px - qx) ** 2 + (py - qy) ** 2 + (pz - qz) ** 2 <= tol2:
                    hits.append((t, p))
            if hits:
                hits.sort(key=lambda item: item[0])
                edge_splits[(u, v)] = [p for _t, p in hits]

        if not edge_splits:
            break

        next_faces: list[tuple[int, int, int]] = []
        changed = False
        for ia, ib, ic in cur_faces:
            # Split along the first edge of this triangle that has T-junction vertices
            s_ab = edge_splits.get((ia, ib))
            s_bc = edge_splits.get((ib, ic))
            s_ca = edge_splits.get((ic, ia))
            if s_ab:
                chain = [ia, *s_ab, ib]
                for idx in range(len(chain) - 1):
                    next_faces.append((chain[idx], chain[idx + 1], ic))
                changed = True
            elif s_bc:
                chain = [ib, *s_bc, ic]
                for idx in range(len(chain) - 1):
                    next_faces.append((chain[idx], chain[idx + 1], ia))
                changed = True
            elif s_ca:
                chain = [ic, *s_ca, ia]
                for idx in range(len(chain) - 1):
                    next_faces.append((chain[idx], chain[idx + 1], ib))
                changed = True
            else:
                next_faces.append((ia, ib, ic))

        cur_faces = next_faces
        if not changed:
            break

    return cur_faces


def _polys_to_mesh(polys: list[_Poly]) -> mesh_mod.Mesh:
    raw_tris: list[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]] = []
    for p in polys:
        vs = p.vertices
        if len(vs) < 3:
            continue
        v0 = vs[0]
        for idx in range(1, len(vs) - 1):
            a, b, c = v0, vs[idx], vs[idx + 1]
            abx, aby, abz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
            acx, acy, acz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
            cx = aby * acz - abz * acy
            cy = abz * acx - abx * acz
            cz = abx * acy - aby * acx
            if cx * cx + cy * cy + cz * cz > 1e-14:
                raw_tris.append((a, b, c))

    verts, faces = _weld_and_dedupe_triangles(raw_tris)
    faces = _stitch_t_junctions(verts, faces)
    out = mesh_mod.Mesh()
    for ia, ib, ic in faces:
        out.triangle(verts[ia], verts[ib], verts[ic])
    return out


def csg_union(mesh_a: mesh_mod.Mesh, mesh_b: mesh_mod.Mesh) -> mesh_mod.Mesh:
    """Exact 3D Boolean union (A U B) with AABB fast-path."""
    if not mesh_a.faces:
        return _clone_mesh(mesh_b)
    if not mesh_b.faces:
        return _clone_mesh(mesh_a)
    ba, bb = _mesh_bbox(mesh_a), _mesh_bbox(mesh_b)
    if ba is None or bb is None or not _bbox_overlaps(ba, bb):
        out = _clone_mesh(mesh_a)
        _merge_mesh(out, mesh_b)
        return out
    a = _BSPNode(_mesh_to_polys(mesh_a))
    b = _BSPNode(_mesh_to_polys(mesh_b))
    a.clip_to(b)
    b.clip_to(a)
    b.invert()
    b.clip_to(a)
    b.invert()
    a.build(b.all_polygons())
    return _polys_to_mesh(a.all_polygons())


def csg_subtract(mesh_a: mesh_mod.Mesh, mesh_b: mesh_mod.Mesh) -> mesh_mod.Mesh:
    """Exact 3D Boolean difference (A \\ B) with AABB fast-path."""
    if not mesh_a.faces or not mesh_b.faces:
        return _clone_mesh(mesh_a)
    ba, bb = _mesh_bbox(mesh_a), _mesh_bbox(mesh_b)
    if ba is None or bb is None or not _bbox_overlaps(ba, bb):
        return _clone_mesh(mesh_a)
    a = _BSPNode(_mesh_to_polys(mesh_a))
    b = _BSPNode(_mesh_to_polys(mesh_b))
    a.invert()
    a.clip_to(b)
    b.clip_to(a)
    b.invert()
    b.clip_to(a)
    b.invert()
    a.build(b.all_polygons())
    a.invert()
    return _polys_to_mesh(a.all_polygons())


# ---------------------------------------------------------------------------
# Solid Primitive & 2D Sketch Extrusion Builders
# ---------------------------------------------------------------------------

def _clone_mesh(src: mesh_mod.Mesh) -> mesh_mod.Mesh:
    out = mesh_mod.Mesh()
    _merge_mesh(out, src)
    return out


def _merge_mesh(dst: mesh_mod.Mesh, src: mesh_mod.Mesh, offset: tuple[float, float, float] = (0.0, 0.0, 0.0)) -> None:
    ox, oy, oz = offset
    for i, j, k in src.faces:
        a = src.vertices[i]
        b = src.vertices[j]
        c = src.vertices[k]
        dst.triangle(
            (a[0] + ox, a[1] + oy, a[2] + oz),
            (b[0] + ox, b[1] + oy, b[2] + oz),
            (c[0] + ox, c[1] + oy, c[2] + oz),
        )


def _transform_mesh_z_rotate(
    src: mesh_mod.Mesh,
    angle_rad: float,
    pivot_xy: tuple[float, float] = (0.0, 0.0),
    pre_translate: tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> mesh_mod.Mesh:
    """Translate (optional) and rotate a mesh around Z axis through pivot_xy."""
    ca, sa = math.cos(angle_rad), math.sin(angle_rad)
    px, py = pivot_xy
    tx, ty, tz = pre_translate
    out = mesh_mod.Mesh()

    def xform(pt: tuple[float, float, float]) -> tuple[float, float, float]:
        x = pt[0] + tx - px
        y = pt[1] + ty - py
        return (px + x * ca - y * sa, py + x * sa + y * ca, pt[2] + tz)

    for i, j, k in src.faces:
        out.triangle(xform(src.vertices[i]), xform(src.vertices[j]), xform(src.vertices[k]))
    return out


def _append_box(m: mesh_mod.Mesh, ox: float, oy: float, oz: float, w: float, d: float, h: float) -> None:
    x0, x1 = ox, ox + w
    y0, y1 = oy, oy + d
    z0, z1 = oz, oz + h
    m.quad((x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1))  # +Z
    m.quad((x0, y1, z0), (x1, y1, z0), (x1, y0, z0), (x0, y0, z0))  # -Z
    m.quad((x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1))  # -Y
    m.quad((x1, y1, z0), (x0, y1, z0), (x0, y1, z1), (x1, y1, z1))  # +Y
    m.quad((x0, y1, z0), (x0, y0, z0), (x0, y0, z1), (x0, y1, z1))  # -X
    m.quad((x1, y0, z0), (x1, y1, z0), (x1, y1, z1), (x1, y0, z1))  # +X


def _append_cylinder(
    m: mesh_mod.Mesh, cx: float, cy: float, z0: float, radius: float, height: float, segs: int = 24
) -> None:
    z1 = z0 + height
    ring_b = [(cx + radius * math.cos(i * math.tau / segs), cy + radius * math.sin(i * math.tau / segs), z0) for i in range(segs)]
    ring_t = [(p[0], p[1], z1) for p in ring_b]
    bot_c = (cx, cy, z0)
    top_c = (cx, cy, z1)
    for i in range(segs):
        j = (i + 1) % segs
        m.quad(ring_b[i], ring_b[j], ring_t[j], ring_t[i])
        m.triangle(top_c, ring_t[i], ring_t[j])
        m.triangle(bot_c, ring_b[j], ring_b[i])


def _append_revolve_annulus(
    m: mesh_mod.Mesh,
    cx: float,
    cy: float,
    z0: float,
    r_out: float,
    r_in: float,
    height: float,
    angle_deg: float = 360.0,
    segs: int = 24,
) -> None:
    if r_in <= 0.01 and angle_deg >= 359.9:
        _append_cylinder(m, cx, cy, z0, r_out, height, segs=segs)
        return
    if angle_deg >= 359.9:
        outer = [(cx + r_out * math.cos(i * math.tau / segs), cy + r_out * math.sin(i * math.tau / segs)) for i in range(segs)]
        inner = [(cx + r_in * math.cos(i * math.tau / segs), cy + r_in * math.sin(i * math.tau / segs)) for i in range(segs)]
        z1 = z0 + height
        for i in range(segs):
            j = (i + 1) % segs
            a, b, c, d = (p + (z0,) for p in (outer[i], outer[j], inner[j], inner[i]))
            A, B, C, D = (p + (z1,) for p in (outer[i], outer[j], inner[j], inner[i]))
            m.quad(A, B, C, D)
            m.quad(d, c, b, a)
            m.quad(c, d, D, C)
            m.quad(a, b, B, A)
        return
    steps = max(4, int(round(segs * angle_deg / 360.0)))
    r0 = max(0.05, r_in)
    z1 = z0 + height
    ang_rad = math.radians(angle_deg)
    outer = [(cx + r_out * math.cos(i * ang_rad / steps), cy + r_out * math.sin(i * ang_rad / steps)) for i in range(steps + 1)]
    inner = [(cx + r0 * math.cos(i * ang_rad / steps), cy + r0 * math.sin(i * ang_rad / steps)) for i in range(steps + 1)]
    for i in range(steps):
        a, b, c, d = (p + (z0,) for p in (outer[i], outer[i + 1], inner[i + 1], inner[i]))
        A, B, C, D = (p + (z1,) for p in (outer[i], outer[i + 1], inner[i + 1], inner[i]))
        m.quad(A, B, C, D)
        m.quad(d, c, b, a)
        m.quad(c, d, D, C)
        m.quad(a, b, B, A)
    m.quad(outer[0] + (z0,), outer[0] + (z1,), inner[0] + (z1,), inner[0] + (z0,))
    m.quad(inner[-1] + (z0,), inner[-1] + (z1,), outer[-1] + (z1,), outer[-1] + (z0,))


def _point_in_tri_2d(p: tuple[float, float], a: tuple[float, float], b: tuple[float, float], c: tuple[float, float]) -> bool:
    def sign(p1: tuple[float, float], p2: tuple[float, float], p3: tuple[float, float]) -> float:
        return (p1[0] - p3[0]) * (p2[1] - p3[1]) - (p2[0] - p3[0]) * (p1[1] - p3[1])

    d1 = sign(p, a, b)
    d2 = sign(p, b, c)
    d3 = sign(p, c, a)
    has_neg = (d1 < -1e-9) or (d2 < -1e-9) or (d3 < -1e-9)
    has_pos = (d1 > 1e-9) or (d2 > 1e-9) or (d3 > 1e-9)
    return not (has_neg and has_pos)


def _ear_clip_2d(loop: list[tuple[float, float]]) -> list[tuple[tuple[float, float], tuple[float, float], tuple[float, float]]]:
    """Ear-clip a simple 2D polygon (ensured CCW) into non-overlapping triangles."""
    pts = list(loop)
    # Deduplicate consecutive identical points
    cleaned: list[tuple[float, float]] = []
    for p in pts:
        if not cleaned or math.hypot(p[0] - cleaned[-1][0], p[1] - cleaned[-1][1]) > 1e-6:
            cleaned.append(p)
    if len(cleaned) >= 2 and math.hypot(cleaned[0][0] - cleaned[-1][0], cleaned[0][1] - cleaned[-1][1]) <= 1e-6:
        cleaned.pop()
    if len(cleaned) < 3:
        return []
    if sketch_mod.polygon_signed_area(cleaned) < 0.0:
        cleaned.reverse()

    tris: list[tuple[tuple[float, float], tuple[float, float], tuple[float, float]]] = []
    rem = list(cleaned)
    guard = len(rem) * len(rem) + 16
    while len(rem) > 3 and guard > 0:
        guard -= 1
        ear_found = False
        n = len(rem)
        for i in range(n):
            a = rem[(i - 1) % n]
            b = rem[i]
            c = rem[(i + 1) % n]
            cross = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
            if cross <= 1e-9:
                continue
            inside = False
            for j in range(n):
                if j in ((i - 1) % n, i, (i + 1) % n):
                    continue
                if _point_in_tri_2d(rem[j], a, b, c):
                    inside = True
                    break
            if not inside:
                tris.append((a, b, c))
                rem.pop(i)
                ear_found = True
                break
        if not ear_found:
            break
    if len(rem) == 3:
        tris.append((rem[0], rem[1], rem[2]))
    return tris


def _extrude_polygon_2d(
    loop: list[tuple[float, float]],
    z0: float,
    z1: float,
    offset_xy: tuple[float, float] = (0.0, 0.0),
    *,
    plane: str = "XY",
    origin_3d: tuple[float, float, float] | None = None,
) -> mesh_mod.Mesh:
    """Extrude a closed 2D polygon on XY, XZ, or YZ plane into a watertight outward-wound 3D prism (M10)."""
    ox, oy, oz = origin_3d if origin_3d is not None else (offset_xy[0], offset_xy[1], 0.0)
    shifted = list(loop)
    if sketch_mod.polygon_signed_area(shifted) < 0.0:
        shifted.reverse()
    tris = _ear_clip_2d(shifted)
    m = mesh_mod.Mesh()
    if not tris:
        return m

    pl = str(plane or "XY").upper()
    if pl == "XZ":
        # Map 2D (u, v) on XZ plane, extruded along +Y (w in [z0, z1]); det([ex, ez, ey]) = -1 -> flip winding!
        def to3d(u: float, v: float, w: float) -> tuple[float, float, float]:
            return (u + ox, w + oy, v + oz)

        flip = True
    elif pl == "YZ":
        # Map 2D (u, v) on YZ plane, extruded along +X (w in [z0, z1]); det([ey, ez, ex]) = +1
        def to3d(u: float, v: float, w: float) -> tuple[float, float, float]:
            return (w + ox, u + oy, v + oz)

        flip = False
    else:
        # XY plane extruded along +Z
        def to3d(u: float, v: float, w: float) -> tuple[float, float, float]:
            return (u + ox, v + oy, w + oz)

        flip = False

    w0, w1 = (z0, z1) if z1 >= z0 else (z1, z0)
    for a, b, c in tris:
        if not flip:
            m.triangle(to3d(a[0], a[1], w1), to3d(b[0], b[1], w1), to3d(c[0], c[1], w1))
            m.triangle(to3d(a[0], a[1], w0), to3d(c[0], c[1], w0), to3d(b[0], b[1], w0))
        else:
            m.triangle(to3d(a[0], a[1], w1), to3d(c[0], c[1], w1), to3d(b[0], b[1], w1))
            m.triangle(to3d(a[0], a[1], w0), to3d(b[0], b[1], w0), to3d(c[0], c[1], w0))
    n = len(shifted)
    for i in range(n):
        p0 = shifted[i]
        p1 = shifted[(i + 1) % n]
        q00 = to3d(p0[0], p0[1], w0)
        q10 = to3d(p1[0], p1[1], w0)
        q11 = to3d(p1[0], p1[1], w1)
        q01 = to3d(p0[0], p0[1], w1)
        if not flip:
            m.quad(q00, q10, q11, q01)
        else:
            m.quad(q01, q11, q10, q00)
    return m


def _point_in_polygon_2d(pt: tuple[float, float], poly: list[tuple[float, float]]) -> bool:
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


def _build_sketch_prism(
    sketch_doc: dict[str, Any],
    origin_mm: list[float],
    depth_mm: float,
) -> mesh_mod.Mesh:
    """Build a watertight 3D solid from a 2D sketch respecting sketch plane (XY/XZ/YZ) and offset_mm (M10)."""
    polys = sketch_mod.extract_profile_polygons(sketch_doc.get("entities") or [])
    polys = [lp for lp in polys if len(lp) >= 3 and abs(sketch_mod.polygon_signed_area(lp)) > 1e-4]
    if not polys:
        raise CadError(
            422,
            "empty_sketch_profile",
            f"Sketch '{sketch_doc.get('sketch_id')}' has no closed non-construction profile to extrude.",
        )
    ox, oy, oz = float(origin_mm[0]), float(origin_mm[1]), float(origin_mm[2])
    plane = str(sketch_doc.get("plane") or "XY").upper()
    plane_offset = float(sketch_doc.get("offset_mm", 0.0))
    w0, w1 = plane_offset, plane_offset + float(depth_mm)

    outers: list[list[tuple[float, float]]] = []
    holes: list[list[tuple[float, float]]] = []
    for idx, lp in enumerate(polys):
        sample = lp[0]
        depth = 0
        for jdx, other in enumerate(polys):
            if idx == jdx:
                continue
            if _point_in_polygon_2d(sample, other):
                depth += 1
        if depth % 2 == 0:
            outers.append(lp)
        else:
            holes.append(lp)

    solid = mesh_mod.Mesh()
    for lp in outers:
        prism = _extrude_polygon_2d(lp, w0, w1, plane=plane, origin_3d=(ox, oy, oz))
        solid = csg_union(solid, prism) if solid.faces else prism
    for lp in holes:
        cutter = _extrude_polygon_2d(lp, w0 - 0.1, w1 + 0.1, plane=plane, origin_3d=(ox, oy, oz))
        if solid.faces and cutter.faces:
            solid = csg_subtract(solid, cutter)
    return solid


def _has_near_xy_corners(m: mesh_mod.Mesh, lo_x: float, hi_x: float, lo_y: float, hi_y: float, tol: float) -> bool:
    corners = ((lo_x, lo_y), (hi_x, lo_y), (hi_x, hi_y), (lo_x, hi_y))
    hits = 0
    for cx, cy in corners:
        for vx, vy, _vz in m.vertices:
            if math.hypot(vx - cx, vy - cy) <= tol:
                hits += 1
                break
    return hits >= 2


def _build_corner_bevel_cutters(
    lo_x: float,
    hi_x: float,
    lo_y: float,
    hi_y: float,
    lo_z: float,
    hi_z: float,
    size: float,
    *,
    rounded: bool,
) -> list[mesh_mod.Mesh]:
    """Build 4 exact vertical-edge chamfer or concave-fillet cutter prisms at XY bounding corners."""
    eps = 0.25
    z0, z1 = lo_z - eps, hi_z + eps
    r = size
    cutters: list[mesh_mod.Mesh] = []
    # Corner specs: (corner_x, corner_y, inward_dx, inward_dy)
    corner_specs = (
        (lo_x, lo_y, +1.0, +1.0),
        (hi_x, lo_y, -1.0, +1.0),
        (hi_x, hi_y, -1.0, -1.0),
        (lo_x, hi_y, +1.0, -1.0),
    )
    for cx, cy, sx, sy in corner_specs:
        ox = cx - sx * eps
        oy = cy - sy * eps
        if not rounded:
            # 45-deg chamfer cutter wedge covering corner beyond line connecting (cx+sx*r, cy) and (cx, cy+sy*r)
            poly = [
                (ox, oy),
                (cx + sx * (r + eps), oy),
                (cx + sx * r, cy),
                (cx, cy + sy * r),
                (ox, cy + sy * (r + eps)),
            ]
        else:
            # Concave quarter-circle complement cutter: leaves a convex circular arc of radius r on the part
            arc_cx = cx + sx * r
            arc_cy = cy + sy * r
            # Start point on X-adjacent edge (cx + sx*r, cy), end point on Y-adjacent edge (cx, cy + sy*r)
            a_start = math.atan2(cy - arc_cy, (cx + sx * r) - arc_cx)
            a_end = math.atan2((cy + sy * r) - arc_cy, cx - arc_cx)
            # Shortest angular sweep (pi/2)
            diff = a_end - a_start
            while diff > math.pi:
                diff -= math.tau
            while diff < -math.pi:
                diff += math.tau
            segs = 8
            arc_pts = [
                (arc_cx + r * math.cos(a_start + diff * k / segs), arc_cy + r * math.sin(a_start + diff * k / segs))
                for k in range(segs + 1)
            ]
            poly = [(ox, oy), (cx + sx * (r + eps), oy)] + arc_pts + [(ox, cy + sy * (r + eps))]
        cutters.append(_extrude_polygon_2d(poly, z0, z1))
    return cutters


def _build_top_rim_bevel_cutter(
    lo_x: float,
    hi_x: float,
    lo_y: float,
    hi_y: float,
    hi_z: float,
    size: float,
    *,
    rounded: bool,
    cylindrical: bool,
) -> list[mesh_mod.Mesh]:
    """Build real geometric top-edge bevel/fillet cutter(s) for cylindrical or rectangular solids."""
    eps = 0.25
    if cylindrical:
        cx = 0.5 * (lo_x + hi_x)
        cy = 0.5 * (lo_y + hi_y)
        r_outer = 0.5 * max(hi_x - lo_x, hi_y - lo_y)
        r_cut_out = r_outer + eps + 1.0
        segs = 28
        # Build revolved bevel/fillet complement ring in RZ profile
        if not rounded:
            profile_rz = [
                (r_cut_out, hi_z - size),
                (r_cut_out, hi_z + eps),
                (r_outer - size, hi_z + eps),
                (r_outer - size, hi_z),
                (r_outer, hi_z - size),
            ]
        else:
            # Quarter-circle fillet centered at (r_outer - size, hi_z - size)
            rc = r_outer - size
            zc = hi_z - size
            arc_steps = 6
            arc = [
                (rc + size * math.cos(math.pi * 0.5 * (1.0 - k / arc_steps)), zc + size * math.sin(math.pi * 0.5 * (1.0 - k / arc_steps)))
                for k in range(arc_steps + 1)
            ]
            profile_rz = [(r_cut_out, hi_z - size), (r_cut_out, hi_z + eps), (rc, hi_z + eps)] + arc
        # Revolve closed 2D RZ polygon around (cx, cy)
        m = mesh_mod.Mesh()
        n_p = len(profile_rz)
        rings = []
        for i in range(segs):
            ang = i * math.tau / segs
            ca, sa = math.cos(ang), math.sin(ang)
            rings.append([(cx + rr * ca, cy + rr * sa, zz) for rr, zz in profile_rz])
        for i in range(segs):
            j = (i + 1) % segs
            for p in range(n_p):
                q = (p + 1) % n_p
                m.quad(rings[i][p], rings[j][p], rings[j][q], rings[i][q])
        # Ensure positive outward volume orientation
        if mesh_mod.stats(m)["volume_mm3"] < 0.0:
            m_fix = mesh_mod.Mesh()
            for ia, ib, ic in m.faces:
                m_fix.triangle(m.vertices[ia], m.vertices[ic], m.vertices[ib])
            m = m_fix
        return [m]

    # Rectangular top perimeter: 4 linear bevel prisms along top X/Y edges
    cutters: list[mesh_mod.Mesh] = []
    d = size
    # Extrude along X (front Y=lo_y and back Y=hi_y)
    for y_edge, sy in ((lo_y, +1.0), (hi_y, -1.0)):
        oy = y_edge - sy * eps
        pts_yz = [
            (oy, hi_z - d),
            (oy, hi_z + eps),
            (y_edge + sy * d, hi_z + eps),
            (y_edge + sy * d, hi_z),
            (y_edge, hi_z - d),
        ]
        # Build prism along X from lo_x - eps to hi_x + eps
        x0, x1 = lo_x - eps, hi_x + eps
        if sketch_mod.polygon_signed_area(pts_yz) < 0:
            pts_yz.reverse()
        tris = _ear_clip_2d(pts_yz)
        cm = mesh_mod.Mesh()
        for a, b, c in tris:
            cm.triangle((x1, a[0], a[1]), (x1, b[0], b[1]), (x1, c[0], c[1]))
            cm.triangle((x0, a[0], a[1]), (x0, c[0], c[1]), (x0, b[0], b[1]))
        for idx in range(len(pts_yz)):
            p0 = pts_yz[idx]
            p1 = pts_yz[(idx + 1) % len(pts_yz)]
            cm.quad((x0, p0[0], p0[1]), (x0, p1[0], p1[1]), (x1, p1[0], p1[1]), (x1, p0[0], p0[1]))
        cutters.append(cm)
    # Extrude along Y (left X=lo_x and right X=hi_x)
    for x_edge, sx in ((lo_x, +1.0), (hi_x, -1.0)):
        ox = x_edge - sx * eps
        pts_xz = [
            (ox, hi_z - d),
            (ox, hi_z + eps),
            (x_edge + sx * d, hi_z + eps),
            (x_edge + sx * d, hi_z),
            (x_edge, hi_z - d),
        ]
        y0, y1 = lo_y - eps, hi_y + eps
        if sketch_mod.polygon_signed_area(pts_xz) < 0:
            pts_xz.reverse()
        tris = _ear_clip_2d(pts_xz)
        cm = mesh_mod.Mesh()
        for a, b, c in tris:
            cm.triangle((a[0], y0, a[1]), (b[0], y0, b[1]), (c[0], y0, c[1]))
            cm.triangle((a[0], y1, a[1]), (c[0], y1, c[1]), (b[0], y1, b[1]))
        for idx in range(len(pts_xz)):
            p0 = pts_xz[idx]
            p1 = pts_xz[(idx + 1) % len(pts_xz)]
            cm.quad((p0[0], y1, p0[1]), (p1[0], y1, p1[1]), (p1[0], y0, p1[1]), (p0[0], y0, p0[1]))
        cutters.append(cm)
    return cutters


def _apply_edge_modification(
    solid: mesh_mod.Mesh,
    size_mm: float,
    *,
    rounded: bool,
    edges: str = "vertical",
) -> mesh_mod.Mesh:
    """Apply real CSG chamfer or fillet cutters along vertical corners and/or top rim."""
    bb = _mesh_bbox(solid)
    if bb is None:
        raise CadError(422, "empty_mesh", "Cannot apply edge modification to an empty solid.")
    lo_x, lo_y, lo_z, hi_x, hi_y, hi_z = bb
    sx, sy, sz = hi_x - lo_x, hi_y - lo_y, hi_z - lo_z
    max_edge = 0.45 * min(sx, sy)
    if size_mm >= max_edge:
        raise CadError(
            422,
            "invalid_feature",
            f"Edge modification size ({size_mm:.3f} mm) exceeds safe limit ({max_edge:.3f} mm) for solid footprint.",
        )

    has_corners = _has_near_xy_corners(solid, lo_x, hi_x, lo_y, hi_y, tol=max(size_mm * 0.9, 0.5))
    cutters: list[mesh_mod.Mesh] = []
    if edges in ("vertical", "all") and has_corners:
        cutters.extend(_build_corner_bevel_cutters(lo_x, hi_x, lo_y, hi_y, lo_z, hi_z, size_mm, rounded=rounded))
    if edges in ("top", "all") or not has_corners:
        if size_mm >= 0.48 * sz:
            raise CadError(
                422,
                "invalid_feature",
                f"Top-rim modification size ({size_mm:.3f} mm) exceeds safe limit ({0.48 * sz:.3f} mm) for solid height.",
            )
        cutters.extend(
            _build_top_rim_bevel_cutter(
                lo_x, hi_x, lo_y, hi_y, hi_z, size_mm, rounded=rounded, cylindrical=not has_corners
            )
        )

    out = solid
    for cutter in cutters:
        out = csg_subtract(out, cutter)
    return out


def _apply_shell(solid: mesh_mod.Mesh, wall_mm: float, open_face: str = "+Z") -> mesh_mod.Mesh:
    """Hollow a solid via exact CSG subtraction of an inset inner cavity."""
    bb = _mesh_bbox(solid)
    if bb is None:
        raise CadError(422, "empty_mesh", "Cannot shell an empty solid.")
    lo_x, lo_y, lo_z, hi_x, hi_y, hi_z = bb
    sx, sy, sz = hi_x - lo_x, hi_y - lo_y, hi_z - lo_z
    if sx <= 2.0 * wall_mm + 0.1 or sy <= 2.0 * wall_mm + 0.1 or sz <= wall_mm + 0.1:
        raise CadError(
            422,
            "invalid_shell",
            f"Shell wall_thickness_mm ({wall_mm} mm) leaves no internal cavity in {sx:.2f}x{sy:.2f}x{sz:.2f} mm solid.",
        )

    cavity = mesh_mod.Mesh()
    has_corners = _has_near_xy_corners(solid, lo_x, hi_x, lo_y, hi_y, tol=max(wall_mm, 0.5))
    if open_face == "+Z":
        z0 = lo_z + wall_mm
        h = (hi_z - z0) + 1.0
    else:
        z0 = lo_z - 1.0
        h = (hi_z - wall_mm) - z0

    if has_corners:
        _append_box(cavity, lo_x + wall_mm, lo_y + wall_mm, z0, sx - 2.0 * wall_mm, sy - 2.0 * wall_mm, h)
    else:
        cx, cy = 0.5 * (lo_x + hi_x), 0.5 * (lo_y + hi_y)
        r_cav = 0.5 * min(sx, sy) - wall_mm
        _append_cylinder(cavity, cx, cy, z0, r_cav, h, segs=24)

    return csg_subtract(solid, cavity)


def _estimate_mesh_min_slab_thickness(geometry: mesh_mod.Mesh | None) -> float | None:
    """Measure thinnest solid slab between overlapping opposite-facing axis-aligned faces (H10)."""
    if geometry is None or not geometry.faces:
        return None
    # Group axis-aligned triangles by axis (0=X,1=Y,2=Z) and normal sign (+1/-1)
    # Each entry: (plane_coord, u_min, u_max, v_min, v_max)
    pos_faces: list[list[tuple[float, float, float, float, float]]] = [[], [], []]
    neg_faces: list[list[tuple[float, float, float, float, float]]] = [[], [], []]
    verts = geometry.vertices
    for ia, ib, ic in geometry.faces:
        a, b, c = verts[ia], verts[ib], verts[ic]
        nx, ny, nz = mesh_mod.face_normal(a, b, c)
        mag = math.hypot(nx, ny, nz)
        if mag < 1e-10:
            continue
        ux, uy, uz = nx / mag, ny / mag, nz / mag
        for axis, ncomp in ((0, ux), (1, uy), (2, uz)):
            if abs(ncomp) > 0.995:
                u_ax = (axis + 1) % 3
                v_ax = (axis + 2) % 3
                coord = (a[axis] + b[axis] + c[axis]) / 3.0
                u0 = min(a[u_ax], b[u_ax], c[u_ax])
                u1 = max(a[u_ax], b[u_ax], c[u_ax])
                v0 = min(a[v_ax], b[v_ax], c[v_ax])
                v1 = max(a[v_ax], b[v_ax], c[v_ax])
                if (u1 - u0) > 1e-3 and (v1 - v0) > 1e-3:
                    bucket = pos_faces[axis] if ncomp > 0 else neg_faces[axis]
                    bucket.append((coord, u0, u1, v0, v1))
                break

    min_slab: float | None = None
    for axis in range(3):
        # Merge faces sharing the same plane coordinate into merged 2D rects or test directly (bounded)
        pf = pos_faces[axis]
        nf = neg_faces[axis]
        if not pf or not nf:
            continue
        # Deduplicate to unique plane levels with combined 2D overlap check
        if len(pf) * len(nf) > 40_000:
            continue
        for pc, pu0, pu1, pv0, pv1 in pf:
            for nc, nu0, nu1, nv0, nv1 in nf:
                # Positive solid thickness: outward +face at pc > outward -face at nc
                gap = pc - nc
                if gap <= 0.01:
                    continue
                if min_slab is not None and gap >= min_slab:
                    continue
                # Strict 2D projection overlap along both orthogonal axes
                if min(pu1, nu1) - max(pu0, nu0) > 0.05 and min(pv1, nv1) - max(pv0, nv0) > 0.05:
                    min_slab = gap
    return round(min_slab, 4) if min_slab is not None else None


def compute_feature_min_wall(
    part: dict[str, Any],
    tree: dict[str, Any] | None,
    sketch_lookup: Callable[[str], dict[str, Any] | None] | None = None,
    geometry: mesh_mod.Mesh | None = None,
) -> float | None:
    """Compute minimum nominal wall/feature thickness across active template, features, and remaining cut walls (H10)."""
    if tree is None:
        return mesh_mod.min_wall(part["template"], part["params"])
    features = tree.get("features") or []
    rollback_index = tree.get("rollback_index")
    max_idx = (len(features) - 1) if rollback_index is None else max(-1, min(int(rollback_index), len(features) - 1))

    active_ids: set[str] = set()
    active_feats: list[dict[str, Any]] = []
    for idx, feat in enumerate(features):
        if idx > max_idx or feat.get("suppressed"):
            continue
        if any(dep not in active_ids for dep in feat.get("depends_on", [])):
            continue
        active_ids.add(feat["feature_id"])
        active_feats.append(feat)

    if not active_feats:
        return None

    candidates: list[float] = []
    solid_bb: tuple[float, float, float, float, float, float] | None = None

    for feat in active_feats:
        ft = feat["type"]
        p = feat.get("params", {})
        if ft == "base_template":
            candidates.append(mesh_mod.min_wall(part["template"], part["params"]))
            base_m = mesh_mod.tessellate(part["template"], part["params"])
            solid_bb = _mesh_bbox(base_m)
        elif ft == "extrude":
            depth = float(p.get("depth_mm", 8.0))
            candidates.append(depth)
            if p.get("shape") == "cylinder":
                candidates.append(float(p.get("diameter_mm", 10.0)))
            elif p.get("shape") == "box":
                candidates.append(float(p.get("width_mm", 16.0)))
                candidates.append(float(p.get("length_mm", 16.0)))
            elif p.get("shape") == "sketch" and sketch_lookup is not None and p.get("sketch_id"):
                sk = sketch_lookup(str(p["sketch_id"]))
                if sk is not None:
                    summ = sketch_mod.summarize_profile(sk.get("entities") or [])
                    bw = float(summ["bounds_mm"]["width"])
                    bh = float(summ["bounds_mm"]["height"])
                    if bw > 0:
                        candidates.append(bw)
                    if bh > 0:
                        candidates.append(bh)
        elif ft == "cut" and solid_bb is not None:
            # H10: measure remaining wall/floor thickness left behind by a partial-depth or near-edge cut!
            ox, oy, oz = p.get("origin_mm", [0.0, 0.0, 0.0])
            depth = float(p.get("depth_mm", 5.0))
            if p.get("shape") == "cylinder":
                rad = float(p.get("diameter_mm", 6.0)) * 0.5
                cbb = (ox - rad, oy - rad, oz, ox + rad, oy + rad, oz + depth)
            elif p.get("shape") == "box":
                w = float(p.get("width_mm", 10.0))
                l_mm = float(p.get("length_mm", 10.0))
                cbb = (ox, oy, oz, ox + w, oy + l_mm, oz + depth)
            else:
                cbb = None
            if cbb is not None and _bbox_overlaps(solid_bb, cbb, eps=-1e-4):
                lo_x, lo_y, lo_z, hi_x, hi_y, hi_z = solid_bb
                cx0, cy0, cz0, cx1, cy1, cz1 = cbb
                for rem in (cx0 - lo_x, hi_x - cx1, cy0 - lo_y, hi_y - cy1, cz0 - lo_z, hi_z - cz1):
                    if rem > 1e-3:
                        candidates.append(rem)
        elif ft == "revolve":
            r_wall = float(p.get("outer_radius_mm", 18.0)) - float(p.get("inner_radius_mm", 6.0))
            if r_wall > 0:
                candidates.append(r_wall)
            candidates.append(float(p.get("height_mm", 12.0)))
        elif ft == "shell":
            candidates.append(float(p.get("wall_thickness_mm", 2.0)))

    if geometry is not None and has_custom_active_state(tree):
        slab = _estimate_mesh_min_slab_thickness(geometry)
        if slab is not None:
            candidates.append(slab)

    return round(min(candidates), 4) if candidates else None


def _empty_mesh_stats() -> dict[str, Any]:
    bbox = {
        "min": (0.0, 0.0, 0.0),
        "max": (0.0, 0.0, 0.0),
        "size": (0.0, 0.0, 0.0),
        "width": 0.0,
        "depth": 0.0,
        "height": 0.0,
    }
    return {
        "vertex_count": 0,
        "face_count": 0,
        "triangle_count": 0,
        "bounding_box_mm": bbox,
        "bounds_mm": dict(bbox),
        "volume_mm3": 0.0,
        "volume_cm3": 0.0,
        "watertight": False,
        "overhang_face_count": 0,
    }


def regenerate_part_geometry(
    part: dict[str, Any],
    tree: dict[str, Any],
    *,
    sketch_lookup: Callable[[str], dict[str, Any] | None] | None = None,
) -> tuple[mesh_mod.Mesh, dict[str, Any], str]:
    """Topologically regenerate active non-suppressed features up to rollback_index via exact CSG."""
    features = tree.get("features") or []
    topo = validate_topological_order(features)
    rollback_index = tree.get("rollback_index")
    max_idx = (len(features) - 1) if rollback_index is None else max(-1, min(int(rollback_index), len(features) - 1))

    active_ids: set[str] = set()
    rolled_back_ids: set[str] = set()
    feature_states: list[dict[str, Any]] = []

    for idx, feat in enumerate(features):
        fid = feat["feature_id"]
        if idx > max_idx:
            rolled_back_ids.add(fid)
            state_label = "rolled_back"
        elif feat.get("suppressed"):
            state_label = "suppressed"
        elif any(dep not in active_ids for dep in feat.get("depends_on", [])):
            state_label = "suppressed_by_dependency"
        else:
            active_ids.add(fid)
            state_label = "active"
        feature_states.append({
            "index": idx,
            "feature_id": fid,
            "name": feat["name"],
            "type": feat["type"],
            "depends_on": list(feat.get("depends_on", [])),
            "state": state_label,
            "params": feat.get("params", {}),
        })

    active_feats = [f for f in features if f["feature_id"] in active_ids]
    if len(active_feats) == 1 and active_feats[0]["type"] == "base_template":
        base_mesh = mesh_mod.tessellate(part["template"], part["params"])
        script = mesh_mod.starter_script(part["template"], part["params"])
        summary = {
            "topological_order": topo,
            "rollback_index": rollback_index,
            "total_features": len(features),
            "active_feature_count": 1,
            "suppressed_feature_count": sum(1 for s in feature_states if s["state"] in ("suppressed", "suppressed_by_dependency")),
            "rolled_back_feature_count": len(rolled_back_ids),
            "feature_states": feature_states,
            "mesh_stats": mesh_mod.stats(base_mesh),
        }
        return base_mesh, summary, script

    combined = mesh_mod.Mesh()
    by_id_meta: dict[str, dict[str, Any]] = {}
    script_lines = [
        "import cadquery as cq",
        "# Regenerated parametric feature tree (units: mm)",
    ]

    def build_extrude_or_cut_solid(p: dict[str, Any]) -> mesh_mod.Mesh:
        ox, oy, oz = p.get("origin_mm", [0.0, 0.0, 0.0])
        depth = float(p.get("depth_mm", 8.0))
        if p.get("shape") == "sketch" or p.get("sketch_id"):
            sk_id = str(p.get("sketch_id") or "")
            if sketch_lookup is None:
                raise CadError(400, "sketch_unavailable", f"Sketch lookup unavailable for sketch_id '{sk_id}'.")
            sk_doc = sketch_lookup(sk_id)
            if sk_doc is None:
                raise CadError(404, "not_found", f"Referenced sketch '{sk_id}' does not exist.")
            return _build_sketch_prism(sk_doc, [ox, oy, oz], depth)
        m_feat = mesh_mod.Mesh()
        if p.get("shape") == "cylinder":
            rad = float(p.get("diameter_mm", 10.0)) * 0.5
            _append_cylinder(m_feat, ox, oy, oz, rad, depth)
        else:
            w = float(p.get("width_mm", 16.0))
            l_mm = float(p.get("length_mm", 16.0))
            _append_box(m_feat, ox, oy, oz, w, l_mm, depth)
        return m_feat

    for feat in active_feats:
        fid = feat["feature_id"]
        ftype = feat["type"]
        p = feat.get("params", {})

        if ftype == "base_template":
            m_base = mesh_mod.tessellate(part["template"], part["params"])
            combined = csg_union(combined, m_base) if combined.faces else m_base
            script_lines.append(mesh_mod.starter_script(part["template"], part["params"]).strip())
        elif ftype == "extrude":
            m_feat = build_extrude_or_cut_solid(p)
            combined = csg_union(combined, m_feat) if combined.faces else m_feat
            by_id_meta[fid] = {"mesh": m_feat, "polarity": "add"}
            ox, oy, oz = p.get("origin_mm", [0.0, 0.0, 0.0])
            depth = float(p.get("depth_mm", 8.0))
            if p.get("shape") == "sketch":
                script_lines.append(f"# Extrude sketch {p.get('sketch_id')}: depth={depth} origin=({ox}, {oy}, {oz})")
            elif p.get("shape") == "cylinder":
                rad = float(p.get("diameter_mm", 10.0)) * 0.5
                script_lines.append(f"result = result.fuse(cq.Solid.makeCylinder({rad}, {depth}, cq.Vector({ox}, {oy}, {oz})))")
            else:
                w = float(p.get("width_mm", 16.0))
                l_mm = float(p.get("length_mm", 16.0))
                script_lines.append(f"result = result.fuse(cq.Solid.makeBox({w}, {l_mm}, {depth}, cq.Vector({ox}, {oy}, {oz})))")
        elif ftype == "revolve":
            ox, oy, oz = p.get("origin_mm", [0.0, 0.0, 0.0])
            r_out = float(p.get("outer_radius_mm", 18.0))
            r_in = float(p.get("inner_radius_mm", 6.0))
            h = float(p.get("height_mm", 12.0))
            ang = float(p.get("angle_deg", 360.0))
            m_rev = mesh_mod.Mesh()
            _append_revolve_annulus(m_rev, ox, oy, oz, r_out, r_in, h, ang)
            combined = csg_union(combined, m_rev) if combined.faces else m_rev
            by_id_meta[fid] = {"mesh": m_rev, "polarity": "add"}
            script_lines.append(f"# Revolve {fid}: r_out={r_out}, r_in={r_in}, h={h}, angle={ang}")
        elif ftype == "cut":
            m_cut = build_extrude_or_cut_solid(p)
            if combined.faces:
                combined = csg_subtract(combined, m_cut)
            by_id_meta[fid] = {"mesh": m_cut, "polarity": "cut"}
            ox, oy, oz = p.get("origin_mm", [0.0, 0.0, 0.0])
            depth = float(p.get("depth_mm", 5.0))
            if p.get("shape") == "sketch":
                script_lines.append(f"# Cut sketch {p.get('sketch_id')}: depth={depth} origin=({ox}, {oy}, {oz})")
            elif p.get("shape") == "cylinder":
                rad = float(p.get("diameter_mm", 6.0)) * 0.5
                script_lines.append(f"result = result.cut(cq.Solid.makeCylinder({rad}, {depth}, cq.Vector({ox}, {oy}, {oz})))")
            else:
                w = float(p.get("width_mm", 10.0))
                l_mm = float(p.get("length_mm", 10.0))
                script_lines.append(f"result = result.cut(cq.Solid.makeBox({w}, {l_mm}, {depth}, cq.Vector({ox}, {oy}, {oz})))")
        elif ftype == "fillet":
            rad = float(p.get("radius_mm", 1.5))
            edges = str(p.get("edges", "vertical"))
            combined = _apply_edge_modification(combined, rad, rounded=True, edges=edges)
            script_lines.append(f'result = cq.Workplane(obj=result).edges("|Z").fillet({rad}).val()')
        elif ftype == "chamfer":
            dist = float(p.get("distance_mm", 1.0))
            edges = str(p.get("edges", "vertical"))
            combined = _apply_edge_modification(combined, dist, rounded=False, edges=edges)
            script_lines.append(f'result = cq.Workplane(obj=result).edges("|Z").chamfer({dist}).val()')
        elif ftype == "shell":
            wall = float(p.get("wall_thickness_mm", 2.0))
            open_face = str(p.get("open_face", "+Z"))
            combined = _apply_shell(combined, wall, open_face=open_face)
            script_lines.append(f'result = cq.Workplane(obj=result).faces(">Z").shell(-{wall}).val()')
        elif ftype == "linear_pattern":
            cx_n = int(p.get("count_x", 2))
            cy_n = int(p.get("count_y", 1))
            dx = float(p.get("spacing_x_mm", 20.0))
            dy = float(p.get("spacing_y_mm", 20.0))
            src_id = p.get("target_feature_id") or (feat["depends_on"][0] if feat["depends_on"] else None)
            meta = by_id_meta.get(src_id) if src_id else None
            if meta is None:
                raise CadError(
                    400,
                    "invalid_feature",
                    f"linear_pattern '{fid}' requires an active extrude, cut, or revolve target feature (got '{src_id}').",
                )
            src_mesh = meta["mesh"]
            polarity = meta["polarity"]
            pat_copies = mesh_mod.Mesh()
            for ix in range(cx_n):
                for iy in range(cy_n):
                    if ix == 0 and iy == 0:
                        continue
                    copy_m = mesh_mod.Mesh()
                    _merge_mesh(copy_m, src_mesh, (ix * dx, iy * dy, 0.0))
                    _merge_mesh(pat_copies, copy_m)
                    if polarity == "cut":
                        if combined.faces:
                            combined = csg_subtract(combined, copy_m)
                    else:
                        combined = csg_union(combined, copy_m) if combined.faces else copy_m
            by_id_meta[fid] = {"mesh": pat_copies, "polarity": polarity}
            script_lines.append(f"# Linear pattern {fid} ({polarity}): {cx_n}x{cy_n} @ ({dx}, {dy}) mm")
        elif ftype == "circular_pattern":
            cnt = int(p.get("count", 4))
            rad = float(p.get("radius_mm", 20.0))
            span = float(p.get("angle_deg", 360.0))
            center_xy = p.get("center_mm", [0.0, 0.0])
            px, py = float(center_xy[0]), float(center_xy[1])
            src_id = p.get("target_feature_id") or (feat["depends_on"][0] if feat["depends_on"] else None)
            meta = by_id_meta.get(src_id) if src_id else None
            if meta is None:
                raise CadError(
                    400,
                    "invalid_feature",
                    f"circular_pattern '{fid}' requires an active extrude, cut, or revolve target feature (got '{src_id}').",
                )
            src_mesh = meta["mesh"]
            polarity = meta["polarity"]
            sb = _mesh_bbox(src_mesh)
            scx = 0.5 * (sb[0] + sb[3]) if sb else px
            scy = 0.5 * (sb[1] + sb[4]) if sb else py
            off_center = math.hypot(scx - px, scy - py) > 0.25
            step_ang = math.radians(span) / cnt if abs(span - 360.0) < 1e-3 else math.radians(span) / max(1, cnt - 1)
            pat_copies = mesh_mod.Mesh()
            start_k = 1 if off_center else 0
            pre_tx = 0.0 if off_center else rad
            for k in range(start_k, cnt):
                ang = k * step_ang
                copy_m = _transform_mesh_z_rotate(src_mesh, ang, pivot_xy=(px, py), pre_translate=(pre_tx, 0.0, 0.0))
                _merge_mesh(pat_copies, copy_m)
                if polarity == "cut":
                    if combined.faces:
                        combined = csg_subtract(combined, copy_m)
                else:
                    combined = csg_union(combined, copy_m) if combined.faces else copy_m
            by_id_meta[fid] = {"mesh": pat_copies, "polarity": polarity}
            script_lines.append(f"# Circular pattern {fid} ({polarity}): {cnt}x R={rad} mm")

    stats = mesh_mod.stats(combined) if combined.faces else _empty_mesh_stats()
    summary = {
        "topological_order": topo,
        "rollback_index": rollback_index,
        "total_features": len(features),
        "active_feature_count": len(active_feats),
        "suppressed_feature_count": sum(1 for s in feature_states if s["state"] in ("suppressed", "suppressed_by_dependency")),
        "rolled_back_feature_count": len(rolled_back_ids),
        "feature_states": feature_states,
        "mesh_stats": stats,
    }
    return combined, summary, "\n".join(script_lines) + "\n"
