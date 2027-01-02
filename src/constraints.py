"""Pure-Python 2D geometric & dimensional constraint solver (Levenberg-Marquardt).

Supports: fixed, horizontal, vertical, coincident, parallel, perpendicular,
distance, radius, diameter, equal, concentric, and symmetric constraints.
Detects under-constrained, fully-constrained, redundant, and over-constrained
conflicting systems with exact per-constraint residual diagnostics.
"""
from __future__ import annotations

import copy
import math
import re
from typing import Any
from uuid import uuid4

import sketch as sketch_mod
from storage import CadError

VALID_CONSTRAINT_TYPES = frozenset({
    "fixed",
    "horizontal",
    "vertical",
    "coincident",
    "parallel",
    "perpendicular",
    "distance",
    "radius",
    "diameter",
    "equal",
    "concentric",
    "symmetric",
})

_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}\Z")


def _clean_cid(value: Any, index: int) -> str:
    if value is None or value == "":
        return f"c{index + 1}_{uuid4().hex[:6]}"
    text = str(value).strip()
    if not _ID_RE.fullmatch(text):
        raise CadError(400, "invalid_constraint", f"Invalid constraint ID '{text}'.")
    return text


def normalize_constraint(raw: dict[str, Any], index: int = 0) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise CadError(400, "invalid_constraint", "Each constraint must be an object.")
    ctype = str(raw.get("type") or "").strip().lower()
    if ctype not in VALID_CONSTRAINT_TYPES:
        raise CadError(
            400,
            "invalid_constraint",
            f"Unsupported constraint type '{ctype}'. Supported: {sorted(VALID_CONSTRAINT_TYPES)}.",
        )
    cid = _clean_cid(raw.get("id"), index)
    entities = raw.get("entities")
    if entities is None and "entity" in raw:
        entities = [raw["entity"]]
    if not isinstance(entities, list) or not entities or len(entities) > 4:
        raise CadError(400, "invalid_constraint", f"Constraint '{cid}' requires 1..4 entity references.")
    refs = [str(ref).strip() for ref in entities]
    if any(not ref for ref in refs):
        raise CadError(400, "invalid_constraint", f"Constraint '{cid}' contains an empty entity reference.")

    out: dict[str, Any] = {"id": cid, "type": ctype, "entities": refs}
    if "value" in raw and raw["value"] is not None:
        v = raw["value"]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
            raise CadError(400, "invalid_constraint", f"Constraint '{cid}' value must be finite.")
        out["value"] = float(v)
    for opt in ("axis", "dimension", "mirror_entity"):
        if opt in raw and raw[opt] is not None:
            out[opt] = str(raw[opt]).strip().lower() if opt != "mirror_entity" else str(raw[opt]).strip()
    for num_opt in ("x", "y", "axis_value"):
        if num_opt in raw and raw[num_opt] is not None:
            nv = raw[num_opt]
            if isinstance(nv, bool) or not isinstance(nv, (int, float)) or not math.isfinite(float(nv)):
                raise CadError(400, "invalid_constraint", f"Constraint '{cid}.{num_opt}' must be finite.")
            out[num_opt] = float(nv)
    return out


def normalize_constraints(raw_constraints: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    if raw_constraints is None:
        return []
    if not isinstance(raw_constraints, list) or len(raw_constraints) > 512:
        raise CadError(400, "invalid_constraint", "constraints must be a list of at most 512 entries.")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for idx, item in enumerate(raw_constraints):
        c = normalize_constraint(item, idx)
        if c["id"] in seen:
            raise CadError(400, "duplicate_constraint", f"Duplicate constraint ID '{c['id']}'.")
        seen.add(c["id"])
        out.append(c)
    return out


def _split_ref(ref: str) -> tuple[str, str | None]:
    if "." in ref:
        base, sub = ref.split(".", 1)
        return base, sub.lower()
    return ref, None


def _build_variable_layout(entities: list[dict[str, Any]]):
    """Map free entity scalar parameters to a flat optimization vector q."""
    by_id: dict[str, dict[str, Any]] = {}
    slots: dict[str, dict[str, int]] = {}
    q0: list[float] = []

    for ent in entities:
        eid = ent["id"]
        by_id[eid] = copy.deepcopy(ent)
        slots[eid] = {}
        if ent.get("fixed"):
            continue
        etype = ent["type"]
        if etype == "point":
            fields = ("x", "y")
        elif etype == "line":
            fields = ("x1", "y1", "x2", "y2")
        elif etype == "rectangle":
            fields = ("x", "y", "width", "height")
        elif etype == "circle":
            fields = ("cx", "cy", "radius")
        elif etype == "arc":
            fields = ("cx", "cy", "radius", "start_angle_deg", "end_angle_deg")
        else:  # slot
            fields = ("x1", "y1", "x2", "y2", "width")
        for f in fields:
            slots[eid][f] = len(q0)
            q0.append(float(ent[f]))

    return by_id, slots, q0


def _read_field(q: list[float], by_id: dict[str, dict[str, Any]], slots: dict[str, dict[str, int]], eid: str, field: str) -> float:
    idx = slots[eid].get(field)
    if idx is not None:
        return q[idx]
    return float(by_id[eid][field])


def _resolve_point(ref: str, q: list[float], by_id: dict[str, dict[str, Any]], slots: dict[str, dict[str, int]]) -> tuple[float, float]:
    eid, sub = _split_ref(ref)
    if eid not in by_id:
        raise CadError(400, "unknown_entity", f"Constraint references unknown entity '{eid}'.")
    ent = by_id[eid]
    etype = ent["type"]

    if etype == "point":
        return _read_field(q, by_id, slots, eid, "x"), _read_field(q, by_id, slots, eid, "y")
    if etype == "line":
        x1 = _read_field(q, by_id, slots, eid, "x1")
        y1 = _read_field(q, by_id, slots, eid, "y1")
        x2 = _read_field(q, by_id, slots, eid, "x2")
        y2 = _read_field(q, by_id, slots, eid, "y2")
        if sub in (None, "start", "p1", "p0"):
            return x1, y1
        if sub in ("end", "p2"):
            return x2, y2
        if sub in ("mid", "center"):
            return 0.5 * (x1 + x2), 0.5 * (y1 + y2)
        raise CadError(400, "invalid_constraint", f"Unsupported line sub-reference '{ref}'.")
    if etype == "rectangle":
        x = _read_field(q, by_id, slots, eid, "x")
        y = _read_field(q, by_id, slots, eid, "y")
        w = _read_field(q, by_id, slots, eid, "width")
        h = _read_field(q, by_id, slots, eid, "height")
        if sub in (None, "p0", "origin", "bl"):
            return x, y
        if sub in ("p1", "br"):
            return x + w, y
        if sub in ("p2", "tr"):
            return x + w, y + h
        if sub in ("p3", "tl"):
            return x, y + h
        if sub == "center":
            return x + 0.5 * w, y + 0.5 * h
        raise CadError(400, "invalid_constraint", f"Unsupported rectangle sub-reference '{ref}'.")
    if etype in ("circle", "arc"):
        cx = _read_field(q, by_id, slots, eid, "cx")
        cy = _read_field(q, by_id, slots, eid, "cy")
        if sub in (None, "center"):
            return cx, cy
        raise CadError(400, "invalid_constraint", f"Unsupported {etype} sub-reference '{ref}'.")
    # slot
    x1 = _read_field(q, by_id, slots, eid, "x1")
    y1 = _read_field(q, by_id, slots, eid, "y1")
    x2 = _read_field(q, by_id, slots, eid, "x2")
    y2 = _read_field(q, by_id, slots, eid, "y2")
    if sub in (None, "p1", "start"):
        return x1, y1
    if sub in ("p2", "end"):
        return x2, y2
    if sub in ("center", "mid"):
        return 0.5 * (x1 + x2), 0.5 * (y1 + y2)
    raise CadError(400, "invalid_constraint", f"Unsupported slot sub-reference '{ref}'.")


def _resolve_line_vec(ref: str, q: list[float], by_id: dict[str, dict[str, Any]], slots: dict[str, dict[str, int]]) -> tuple[float, float, float, float]:
    eid, sub = _split_ref(ref)
    if eid not in by_id:
        raise CadError(400, "unknown_entity", f"Constraint references unknown entity '{eid}'.")
    ent = by_id[eid]
    etype = ent["type"]
    if etype in ("line", "slot"):
        return (
            _read_field(q, by_id, slots, eid, "x1"),
            _read_field(q, by_id, slots, eid, "y1"),
            _read_field(q, by_id, slots, eid, "x2"),
            _read_field(q, by_id, slots, eid, "y2"),
        )
    if etype == "rectangle":
        x = _read_field(q, by_id, slots, eid, "x")
        y = _read_field(q, by_id, slots, eid, "y")
        w = _read_field(q, by_id, slots, eid, "width")
        h = _read_field(q, by_id, slots, eid, "height")
        if sub in (None, "bottom", "e0"):
            return x, y, x + w, y
        if sub in ("right", "e1"):
            return x + w, y, x + w, y + h
        if sub in ("top", "e2"):
            return x + w, y + h, x, y + h
        if sub in ("left", "e3"):
            return x, y + h, x, y
    raise CadError(400, "invalid_constraint", f"Entity '{ref}' is not a line segment.")


def _evaluate_residuals(
    q: list[float],
    q0: list[float],
    by_id: dict[str, dict[str, Any]],
    slots: dict[str, dict[str, int]],
    constraints: list[dict[str, Any]],
) -> tuple[list[float], list[str]]:
    residuals: list[float] = []
    owners: list[str] = []

    def add(cid: str, val: float) -> None:
        residuals.append(val)
        owners.append(cid)

    for c in constraints:
        cid = c["id"]
        ctype = c["type"]
        refs = c["entities"]

        if ctype == "fixed":
            px, py = _resolve_point(refs[0], q, by_id, slots)
            ix, iy = _resolve_point(refs[0], q0, by_id, slots)
            has_x = "x" in c
            has_y = "y" in c
            if has_x or not has_y:
                add(cid, px - float(c.get("x", ix)))
            if has_y or not has_x:
                add(cid, py - float(c.get("y", iy)))

        elif ctype == "horizontal":
            if len(refs) == 1:
                x1, y1, x2, y2 = _resolve_line_vec(refs[0], q, by_id, slots)
                add(cid, y2 - y1)
            else:
                _, y1 = _resolve_point(refs[0], q, by_id, slots)
                _, y2 = _resolve_point(refs[1], q, by_id, slots)
                add(cid, y2 - y1)

        elif ctype == "vertical":
            if len(refs) == 1:
                x1, y1, x2, y2 = _resolve_line_vec(refs[0], q, by_id, slots)
                add(cid, x2 - x1)
            else:
                x1, _ = _resolve_point(refs[0], q, by_id, slots)
                x2, _ = _resolve_point(refs[1], q, by_id, slots)
                add(cid, x2 - x1)

        elif ctype == "coincident":
            if len(refs) < 2:
                raise CadError(400, "invalid_constraint", f"Coincident constraint '{cid}' needs 2 references.")
            ax, ay = _resolve_point(refs[0], q, by_id, slots)
            bx, by = _resolve_point(refs[1], q, by_id, slots)
            add(cid, ax - bx)
            add(cid, ay - by)

        elif ctype == "concentric":
            if len(refs) < 2:
                raise CadError(400, "invalid_constraint", f"Concentric constraint '{cid}' needs 2 references.")
            ax, ay = _resolve_point(refs[0], q, by_id, slots)
            bx, by = _resolve_point(refs[1], q, by_id, slots)
            add(cid, ax - bx)
            add(cid, ay - by)

        elif ctype == "parallel":
            if len(refs) < 2:
                raise CadError(400, "invalid_constraint", f"Parallel constraint '{cid}' needs 2 line references.")
            ax1, ay1, ax2, ay2 = _resolve_line_vec(refs[0], q, by_id, slots)
            bx1, by1, bx2, by2 = _resolve_line_vec(refs[1], q, by_id, slots)
            adx, ady = ax2 - ax1, ay2 - ay1
            bdx, bdy = bx2 - bx1, by2 - by1
            alen, blen = math.hypot(adx, ady), math.hypot(bdx, bdy)
            if alen < 1e-5 or blen < 1e-5:
                add(cid, 100.0)
            else:
                add(cid, 10.0 * (adx * bdy - ady * bdx) / (alen * blen))

        elif ctype == "perpendicular":
            if len(refs) < 2:
                raise CadError(400, "invalid_constraint", f"Perpendicular constraint '{cid}' needs 2 line references.")
            ax1, ay1, ax2, ay2 = _resolve_line_vec(refs[0], q, by_id, slots)
            bx1, by1, bx2, by2 = _resolve_line_vec(refs[1], q, by_id, slots)
            adx, ady = ax2 - ax1, ay2 - ay1
            bdx, bdy = bx2 - bx1, by2 - by1
            alen, blen = math.hypot(adx, ady), math.hypot(bdx, bdy)
            if alen < 1e-5 or blen < 1e-5:
                add(cid, 100.0)
            else:
                add(cid, 10.0 * (adx * bdx + ady * bdy) / (alen * blen))

        elif ctype == "distance":
            if "value" not in c:
                raise CadError(400, "invalid_constraint", f"Distance constraint '{cid}' requires a numeric 'value'.")
            target = float(c["value"])
            if target < 0.0:
                raise CadError(400, "invalid_constraint", f"Distance constraint '{cid}' value must be non-negative.")
            axis = c.get("axis", "xy")
            dim = c.get("dimension")
            if len(refs) == 1:
                eid, sub = _split_ref(refs[0])
                if eid not in by_id:
                    raise CadError(400, "unknown_entity", f"Constraint references unknown entity '{eid}'.")
                ent = by_id[eid]
                if ent["type"] == "rectangle":
                    chosen = dim or sub or ("width" if axis != "y" else "height")
                    if chosen in ("width", "w", "x"):
                        add(cid, _read_field(q, by_id, slots, eid, "width") - target)
                    elif chosen in ("height", "h", "y"):
                        add(cid, _read_field(q, by_id, slots, eid, "height") - target)
                    else:
                        raise CadError(400, "invalid_constraint", f"Unknown rectangle dimension '{chosen}'.")
                elif ent["type"] == "slot" and (dim == "width" or sub == "width"):
                    add(cid, _read_field(q, by_id, slots, eid, "width") - target)
                else:
                    x1, y1, x2, y2 = _resolve_line_vec(refs[0], q, by_id, slots)
                    if axis == "x":
                        add(cid, (x2 - x1) - target)
                    elif axis == "y":
                        add(cid, (y2 - y1) - target)
                    else:
                        add(cid, math.hypot(x2 - x1, y2 - y1) - target)
            else:
                ax, ay = _resolve_point(refs[0], q, by_id, slots)
                bx, by = _resolve_point(refs[1], q, by_id, slots)
                if axis == "x":
                    add(cid, (bx - ax) - target)
                elif axis == "y":
                    add(cid, (by - ay) - target)
                else:
                    add(cid, math.hypot(bx - ax, by - ay) - target)

        elif ctype in ("radius", "diameter"):
            if "value" not in c:
                raise CadError(400, "invalid_constraint", f"{ctype} constraint '{cid}' requires 'value'.")
            target = float(c["value"])
            if target <= 0.0:
                raise CadError(400, "invalid_constraint", f"{ctype} constraint '{cid}' value must be positive.")
            eid, _ = _split_ref(refs[0])
            if eid not in by_id or by_id[eid]["type"] not in ("circle", "arc"):
                raise CadError(400, "invalid_constraint", f"{ctype} constraint '{cid}' requires a circle or arc.")
            rad = _read_field(q, by_id, slots, eid, "radius")
            add(cid, (2.0 * rad - target) if ctype == "diameter" else (rad - target))

        elif ctype == "equal":
            if len(refs) == 1:
                eid, _ = _split_ref(refs[0])
                if eid in by_id and by_id[eid]["type"] == "rectangle":
                    add(cid, _read_field(q, by_id, slots, eid, "width") - _read_field(q, by_id, slots, eid, "height"))
                else:
                    raise CadError(400, "invalid_constraint", f"Equal constraint '{cid}' needs 2 entities (or 1 rectangle).")
            else:
                e1, _ = _split_ref(refs[0])
                e2, _ = _split_ref(refs[1])
                if e1 not in by_id or e2 not in by_id:
                    raise CadError(400, "unknown_entity", f"Equal constraint '{cid}' references unknown entity.")
                t1, t2 = by_id[e1]["type"], by_id[e2]["type"]
                if t1 in ("circle", "arc") and t2 in ("circle", "arc"):
                    add(cid, _read_field(q, by_id, slots, e1, "radius") - _read_field(q, by_id, slots, e2, "radius"))
                elif t1 == "rectangle" and t2 == "rectangle":
                    add(cid, _read_field(q, by_id, slots, e1, "width") - _read_field(q, by_id, slots, e2, "width"))
                    add(cid, _read_field(q, by_id, slots, e1, "height") - _read_field(q, by_id, slots, e2, "height"))
                else:
                    ax1, ay1, ax2, ay2 = _resolve_line_vec(refs[0], q, by_id, slots)
                    bx1, by1, bx2, by2 = _resolve_line_vec(refs[1], q, by_id, slots)
                    add(cid, math.hypot(ax2 - ax1, ay2 - ay1) - math.hypot(bx2 - bx1, by2 - by1))

        elif ctype == "symmetric":
            if len(refs) < 2:
                raise CadError(400, "invalid_constraint", f"Symmetric constraint '{cid}' needs 2 point references.")
            ax, ay = _resolve_point(refs[0], q, by_id, slots)
            bx, by = _resolve_point(refs[1], q, by_id, slots)
            mirror_ref = c.get("mirror_entity") or (refs[2] if len(refs) >= 3 else None)
            if mirror_ref:
                lx1, ly1, lx2, ly2 = _resolve_line_vec(mirror_ref, q, by_id, slots)
                ldx, ldy = lx2 - lx1, ly2 - ly1
                llen = max(math.hypot(ldx, ldy), 1e-6)
                ux, uy = ldx / llen, ldy / llen
                mx, my = 0.5 * (ax + bx), 0.5 * (ay + by)
                # Midpoint lies on mirror line & segment AB perpendicular to mirror line
                add(cid, (mx - lx1) * (-uy) + (my - ly1) * ux)
                add(cid, (bx - ax) * ux + (by - ay) * uy)
            else:
                axis = c.get("axis", "y")
                axis_val = float(c.get("axis_value", 0.0))
                if axis == "x":
                    # Symmetric across horizontal line y = axis_val
                    add(cid, 0.5 * (ay + by) - axis_val)
                    add(cid, ax - bx)
                else:
                    # Symmetric across vertical line x = axis_val
                    add(cid, 0.5 * (ax + bx) - axis_val)
                    add(cid, ay - by)

    return residuals, owners


def _solve_linear_system(a_mat: list[list[float]], b_vec: list[float]) -> list[float] | None:
    """Gaussian elimination with partial pivoting for small dense systems."""
    n = len(b_vec)
    if n == 0:
        return []
    aug = [row[:] + [b_vec[i]] for i, row in enumerate(a_mat)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(aug[r][col]))
        if abs(aug[pivot][col]) < 1e-12:
            return None
        if pivot != col:
            aug[col], aug[pivot] = aug[pivot], aug[col]
        diag = aug[col][col]
        for j in range(col, n + 1):
            aug[col][j] /= diag
        for r in range(n):
            if r == col:
                continue
            factor = aug[r][col]
            if factor == 0.0:
                continue
            for j in range(col, n + 1):
                aug[r][j] -= factor * aug[col][j]
    return [aug[i][n] for i in range(n)]


def _jacobian(
    q: list[float],
    q0: list[float],
    by_id: dict[str, dict[str, Any]],
    slots: dict[str, dict[str, int]],
    constraints: list[dict[str, Any]],
    eps: float = 1e-6,
) -> list[list[float]]:
    n = len(q)
    base, _ = _evaluate_residuals(q, q0, by_id, slots, constraints)
    m = len(base)
    jac = [[0.0] * n for _ in range(m)]
    if m == 0 or n == 0:
        return jac
    q_work = q[:]
    for j in range(n):
        orig = q_work[j]
        step = eps * max(1.0, abs(orig))
        q_work[j] = orig + step
        r_plus, _ = _evaluate_residuals(q_work, q0, by_id, slots, constraints)
        q_work[j] = orig - step
        r_minus, _ = _evaluate_residuals(q_work, q0, by_id, slots, constraints)
        q_work[j] = orig
        inv = 0.5 / step
        for i in range(m):
            jac[i][j] = (r_plus[i] - r_minus[i]) * inv
    return jac


def _analyze_jacobian_rank(jac: list[list[float]], owners: list[str]) -> tuple[int, list[str]]:
    """Compute numerical row rank and identify linearly dependent (redundant) row owners."""
    m = len(jac)
    if m == 0 or not jac[0]:
        return 0, []
    n = len(jac[0])
    max_entry = max((abs(val) for row in jac for val in row), default=0.0)
    tol = 1e-5 * max(1.0, max_entry)

    basis: list[list[float]] = []
    redundant_owners: list[str] = []
    for row_idx, raw_row in enumerate(jac):
        v = raw_row[:]
        # Modified Gram-Schmidt orthogonalization against existing basis
        for b in basis:
            dot = sum(v[k] * b[k] for k in range(n))
            for k in range(n):
                v[k] -= dot * b[k]
        norm = math.sqrt(sum(x * x for x in v))
        if norm > tol:
            inv = 1.0 / norm
            basis.append([x * inv for x in v])
        else:
            cid = owners[row_idx]
            if cid not in redundant_owners:
                redundant_owners.append(cid)
    return len(basis), redundant_owners


def solve_sketch(
    entities: list[dict[str, Any]],
    constraints: list[dict[str, Any]],
    *,
    tolerance_mm: float = 1e-4,
    max_iterations: int = 100,
) -> dict[str, Any]:
    """Solve 2D sketch constraints and return solved entities, DOF, status, and residuals."""
    norm_entities = sketch_mod.normalize_entities(entities)
    norm_constraints = normalize_constraints(constraints)
    by_id, slots, q0 = _build_variable_layout(norm_entities)
    q = q0[:]
    n = len(q)

    # Deterministic symmetry breaking for initially coincident free points under positive distance
    for c_idx, c in enumerate(norm_constraints):
        if c["type"] == "distance" and float(c.get("value", 0.0)) > 1e-6 and c.get("axis", "xy") == "xy":
            refs = c["entities"]
            if len(refs) == 2:
                ax, ay = _resolve_point(refs[0], q, by_id, slots)
                bx, by = _resolve_point(refs[1], q, by_id, slots)
                if math.hypot(bx - ax, by - ay) < 1e-6:
                    for cand_ref in (refs[1], refs[0]):
                        eid, sub = _split_ref(cand_ref)
                        if eid in slots and slots[eid]:
                            f_x = "x2" if sub in ("end", "p2") else ("cx" if "cx" in slots[eid] else ("x1" if "x1" in slots[eid] else "x"))
                            if f_x in slots[eid]:
                                q[slots[eid][f_x]] += 1e-2 * (c_idx + 1)
                                break
            elif len(refs) == 1:
                eid, _ = _split_ref(refs[0])
                if eid in by_id and by_id[eid]["type"] in ("line", "slot") and eid in slots and "x2" in slots[eid]:
                    x1, y1, x2, y2 = _resolve_line_vec(refs[0], q, by_id, slots)
                    if math.hypot(x2 - x1, y2 - y1) < 1e-6:
                        q[slots[eid]["x2"]] += 1e-2 * (c_idx + 1)

    # Validate constraints once upfront before iterating
    residuals, owners = _evaluate_residuals(q, q0, by_id, slots, norm_constraints)
    m = len(residuals)
    cost = 0.5 * sum(r * r for r in residuals)
    lam = 1e-3
    iterations = 0

    if m > 0 and n > 0:
        for it in range(1, max_iterations + 1):
            iterations = it
            max_abs = max((abs(r) for r in residuals), default=0.0)
            if max_abs <= min(tolerance_mm * 0.01, 1e-7):
                break
            jac = _jacobian(q, q0, by_id, slots, norm_constraints)
            jtj = [[0.0] * n for _ in range(n)]
            jtr = [0.0] * n
            for i in range(m):
                row_i = jac[i]
                ri = residuals[i]
                for a in range(n):
                    va = row_i[a]
                    if va == 0.0:
                        continue
                    jtr[a] += va * ri
                    for b in range(a, n):
                        jtj[a][b] += va * row_i[b]
            for a in range(n):
                for b in range(a):
                    jtj[a][b] = jtj[b][a]

            accepted = False
            for _ in range(10):
                damped = [row[:] for row in jtj]
                for a in range(n):
                    damped[a][a] += lam * max(1.0, damped[a][a])
                step = _solve_linear_system(damped, [-v for v in jtr])
                if step is None:
                    lam = min(lam * 10.0, 1e9)
                    continue
                q_cand = [q[k] + step[k] for k in range(n)]
                r_cand, _ = _evaluate_residuals(q_cand, q0, by_id, slots, norm_constraints)
                c_cand = 0.5 * sum(r * r for r in r_cand)
                if math.isfinite(c_cand) and c_cand < cost - 1e-18:
                    q = q_cand
                    residuals = r_cand
                    cost = c_cand
                    lam = max(lam * 0.3, 1e-9)
                    accepted = True
                    break
                lam = min(lam * 5.0, 1e9)
            if not accepted:
                break

    # Reconstruct solved entities with precision matching tolerance and enforce exact entity bounds
    round_digits = 9 if tolerance_mm < 1e-5 else 6
    solved_entities: list[dict[str, Any]] = []
    invalid_dimensions: list[str] = []
    q_rounded = q[:]
    for ent in norm_entities:
        eid = ent["id"]
        updated = copy.deepcopy(ent)
        for f, idx in slots[eid].items():
            val = round(float(q[idx]), round_digits)
            q_rounded[idx] = val
            updated[f] = val
            if not math.isfinite(val) or not (-100_000.0 <= val <= 100_000.0):
                if eid not in invalid_dimensions:
                    invalid_dimensions.append(eid)
        if updated["type"] == "rectangle" and not (0.01 <= updated["width"] <= 10_000.0 and 0.01 <= updated["height"] <= 10_000.0):
            if eid not in invalid_dimensions:
                invalid_dimensions.append(eid)
        elif updated["type"] in ("circle", "arc") and not (0.005 <= updated["radius"] <= 5_000.0):
            if eid not in invalid_dimensions:
                invalid_dimensions.append(eid)
        elif updated["type"] == "slot" and not (0.01 <= updated["width"] <= 10_000.0):
            if eid not in invalid_dimensions:
                invalid_dimensions.append(eid)
        solved_entities.append(updated)

    # Recompute final residuals & Jacobian on the actual returned coordinates (honest residuals)
    residuals, owners = _evaluate_residuals(q_rounded, q0, by_id, slots, norm_constraints)
    final_jac = _jacobian(q_rounded, q0, by_id, slots, norm_constraints)
    rank, redundant_ids = _analyze_jacobian_rank(final_jac, owners)

    per_constraint_err: dict[str, float] = {c["id"]: 0.0 for c in norm_constraints}
    for val, cid in zip(residuals, owners):
        per_constraint_err[cid] = max(per_constraint_err[cid], abs(val))

    max_residual = max(per_constraint_err.values(), default=0.0)
    rms_residual = math.sqrt(sum(r * r for r in residuals) / m) if m else 0.0

    # Check degenerate directional lines (zero-length line under parallel/perpendicular)
    degenerate_constraints: list[str] = []
    for c in norm_constraints:
        if c["type"] in ("parallel", "perpendicular"):
            for ref in c["entities"][:2]:
                x1, y1, x2, y2 = _resolve_line_vec(ref, q_rounded, by_id, slots)
                if math.hypot(x2 - x1, y2 - y1) < 1e-5:
                    degenerate_constraints.append(c["id"])
                    break

    conflicting_ids = [
        cid for cid, err in per_constraint_err.items() if err > tolerance_mm
    ]
    for dcid in degenerate_constraints:
        if dcid not in conflicting_ids:
            conflicting_ids.append(dcid)
    total_dof = n
    remaining_dof = max(0, total_dof - rank)
    redundant_count = max(0, m - rank)

    if conflicting_ids or invalid_dimensions:
        status = "over_constrained_conflicting"
        converged = False
    elif redundant_count > 0:
        status = "over_constrained_redundant"
        converged = True
    elif remaining_dof == 0 and total_dof > 0:
        status = "fully_constrained"
        converged = True
    elif total_dof == 0 and m == 0:
        status = "fully_constrained"
        converged = True
    else:
        status = "under_constrained"
        converged = True

    max_inline_diag = 32
    all_diagnostics = [
        {
            "id": c["id"],
            "type": c["type"],
            "entities": c["entities"],
            "residual_mm": round(per_constraint_err[c["id"]], 7),
            "satisfied": per_constraint_err[c["id"]] <= tolerance_mm,
            "redundant": c["id"] in redundant_ids,
        }
        for c in norm_constraints
    ]
    constraint_diagnostics = all_diagnostics[:max_inline_diag]

    summary_msg = {
        "fully_constrained": "Sketch is fully constrained (0 DOF remaining) within tolerance.",
        "under_constrained": f"Sketch solved within tolerance with {remaining_dof} unconstrained DOF remaining.",
        "over_constrained_redundant": f"Sketch solved within tolerance, but {redundant_count} redundant constraint equation(s) detected.",
        "over_constrained_conflicting": (
            f"Over-constrained / conflicting constraints detected: {', '.join((conflicting_ids or invalid_dimensions)[:12])} "
            f"(max residual {max_residual:.4f} mm > {tolerance_mm} mm)."
        ),
    }[status]

    return {
        "constraint_status": status,
        "solver_status": status,
        "converged": converged,
        "iterations": iterations,
        "tolerance_mm": tolerance_mm,
        "total_dof": total_dof,
        "equation_count": m,
        "independent_constraints": rank,
        "remaining_dof": remaining_dof,
        "redundant_count": redundant_count,
        "max_residual_mm": round(max_residual, 7),
        "rms_residual_mm": round(rms_residual, 7),
        "conflicting_constraints": conflicting_ids[:64],
        "redundant_constraints": redundant_ids[:64],
        "invalid_dimensions": invalid_dimensions[:64],
        "constraint_diagnostics": constraint_diagnostics,
        "constraint_diagnostics_total": len(all_diagnostics),
        "constraint_diagnostics_truncated": len(all_diagnostics) > max_inline_diag,
        "entities": solved_entities,
        "profile_summary": sketch_mod.summarize_profile(solved_entities),
        "message": summary_msg,
    }
