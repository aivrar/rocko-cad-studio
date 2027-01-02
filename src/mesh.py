"""Parametric solids in millimeters and indexed, outward-wound triangle meshes."""

from collections import Counter
from itertools import product
import math


TEMPLATES = {
    "planetary_flange": {
        "outer_diameter": 66, "flange_diameter": 96, "height": 54,
        "bore_diameter": 28, "fin_count": 14, "bolt_holes": 6,
    },
    "enclosure": {"width": 80, "depth": 55, "height": 30, "wall_thickness": 2.4},
    "l_bracket": {"width": 35, "depth": 45, "height": 40, "thickness": 4},
    "mounting_plate": {"width": 80, "depth": 60, "thickness": 4, "hole_diameter": 5,
                       "fillet_radius": 0},
    "spacer_ring": {"outer_diameter": 24, "inner_diameter": 10, "height": 6},
}

ALIASES = {
    "length": "depth", "wall": "wall_thickness", "leg_thickness": "thickness",
    "outer_dia": "outer_diameter", "inner_dia": "inner_diameter",
    "hole_dia": "hole_diameter", "fillet": "fillet_radius",
    "flange_dia": "flange_diameter", "bore_dia": "bore_diameter",
    "fins": "fin_count", "bolt_count": "bolt_holes", "bolts": "bolt_holes",
}


def parameters(template, changes, previous=None):
    defaults = TEMPLATES[template]
    values = dict(defaults if previous is None else previous)
    seen = set()
    for key, value in changes.items():
        if not isinstance(key, str):
            raise ValueError("Parameter keys must be strings.")
        name = key.removesuffix("_mm")
        name = ALIASES.get(name, name)
        if name == "thickness" and template == "spacer_ring":
            name = "height"
        if name == "thickness" and template == "enclosure":
            name = "wall_thickness"
        if name == "height" and template == "mounting_plate":
            name = "thickness"
        if name == "inner_diameter" and template == "planetary_flange":
            name = "bore_diameter"
        if name not in defaults or name in seen:
            raise ValueError("Unknown or duplicate parameter for this template.")
        if name == "fin_count":
            if type(value) not in (int, float) or abs(value - round(value)) > 1e-6 or not 6 <= round(value) <= 24:
                raise ValueError("fin_count must be an integer from 6 to 24.")
            values[name] = int(round(value))
            seen.add(name)
            continue
        if name == "bolt_holes":
            if type(value) not in (int, float) or abs(value - round(value)) > 1e-6 or not 3 <= round(value) <= 12:
                raise ValueError("bolt_holes must be an integer from 3 to 12.")
            values[name] = int(round(value))
            seen.add(name)
            continue
        minimum = 0 if name == "fillet_radius" else 0.01
        if type(value) not in (int, float) or not minimum <= value <= 10_000:
            raise ValueError(f"{name} must be a number from {minimum} to 10000 mm.")
        values[name] = round(float(value), 6)
        seen.add(name)

    t = values.get("wall_thickness", values.get("thickness", 0))
    if template == "planetary_flange":
        if values["height"] < 16.0:
            raise ValueError("Gearbox housing height must be at least 16 mm.")
        if round(values["outer_diameter"] - values["bore_diameter"], 6) < 10.0:
            raise ValueError("Outer diameter must exceed bore diameter by at least 10 mm.")
        if round(values["flange_diameter"] - values["outer_diameter"], 6) < 12.0:
            raise ValueError("Flange diameter must exceed outer diameter by at least 12 mm.")
    if template == "enclosure":
        cavity = min(values["width"] - 2*t, values["depth"] - 2*t, values["height"] - t)
        if round(cavity, 6) < 0.01:
            raise ValueError("Wall thickness leaves too little space inside the enclosure.")
    if template == "l_bracket" and round(min(values["depth"] - t, values["height"] - t), 6) < 0.01:
        raise ValueError("Bracket thickness must leave space between the legs.")
    if template == "mounting_plate":
        clearance = min(values["width"], values["depth"]) / 4 - values["hole_diameter"] / 2
        if round(clearance, 7) < 0.01:
            raise ValueError("Mounting holes must fit within the plate with positive clearance.")
        radius = values.get("fillet_radius", 0)
        if radius and not 0.01 <= radius <= min(values["width"], values["depth"]) / 4:
            raise ValueError("A plate corner fillet must be zero or 0.01 mm to a quarter of the smaller side.")
    if template == "spacer_ring" and round(values["outer_diameter"] - values["inner_diameter"], 6) < 0.02:
        raise ValueError("The ring requires at least 0.01 mm of radial wall thickness.")
    return values


def features(template, p):
    """Return the ordered union and cut operations used to construct the solid."""
    def box(name, size, origin=(0, 0, 0), operation="union"):
        return dict(name=name, type="box", operation=operation, size_mm=size, origin_mm=origin)

    def cylinder(name, diameter, height, origin=(0, 0, 0), operation="union"):
        return dict(name=name, type="cylinder", operation=operation, diameter_mm=diameter,
                    height_mm=height, origin_mm=origin)

    if template == "planetary_flange":
        d = _planetary_flange_dims(p)
        return [
            cylinder("Mounting flange", d["flange_d"], round(d["h_flange"], 3), (0, 0, 0), "union"),
            cylinder("Stepped gearbox barrel", round(d["r_root"] * 2, 3),
                     round(d["z_step_top"] - d["h_flange"], 3), (0, 0, round(d["h_flange"], 3)), "union"),
            cylinder(f"Radial CNC cooling fins ({d['fin_count']}x)", d["outer_d"],
                     round(d["z_fin_top"] - d["z_fin_bot"], 3), (0, 0, round(d["z_fin_bot"], 3)), "union"),
            cylinder("Upper pilot & alignment boss", round(d["r_pilot"] * 2, 3),
                     round(d["height"] - d["z_step_top"], 3), (0, 0, round(d["z_step_top"], 3)), "union"),
            cylinder("Stepped bearing bore & keyway", d["bore_d"], d["height"], (0, 0, 0), "cut"),
            cylinder(f"Countersunk bolt circle ({d['bolt_holes']}x)", round(d["r_bolt_hole"] * 2, 3),
                     round(d["h_flange"], 3), (round(d["r_bolt"], 3), 0, 0), "cut"),
        ]
    if template == "spacer_ring":
        return [
            cylinder("Outer cylinder", p["outer_diameter"], p["height"]),
            cylinder("Through bore", p["inner_diameter"], p["height"], operation="cut"),
        ]
    w, d = p["width"], p["depth"]
    if template == "enclosure":
        h, t = p["height"], p["wall_thickness"]
        return [box("Outer enclosure", (w, d, h)),
                box("Open cavity", (w-2*t, d-2*t, h-t), (t, t, t), "cut")]
    t = p["thickness"]
    if template == "l_bracket":
        return [box("Base leg", (w, d, t)), box("Upright leg", (w, t, p["height"]))]
    base = box("Plate", (w, d, t))
    if p.get("fillet_radius"):
        base["fillet_radius_mm"] = p["fillet_radius"]
    return [base] + [
        cylinder(f"Mounting hole {index}", p["hole_diameter"], t, (w*x, d*y, 0), "cut")
        for index, (x, y) in enumerate(product((0.25, 0.75), repeat=2), 1)
    ]


def starter_script(template, params):
    if template == "planetary_flange":
        d = _planetary_flange_dims(params)

        def r(v):
            return round(float(v), 3)
        return "\n".join([
            "import cadquery as cq",
            "import math",
            "",
            "# CNC Flanged Servo Gearbox Housing — Dimensions are in millimeters.",
            f"flange_diameter = {r(d['flange_d'])}",
            f"outer_diameter = {r(d['outer_d'])}",
            f"height = {r(d['height'])}",
            f"bore_diameter = {r(d['bore_d'])}",
            f"fin_count = {d['fin_count']}",
            f"bolt_holes = {d['bolt_holes']}",
            "",
            f"flange_h = {r(d['h_flange'])}",
            f"barrel_r = {r(d['r_root'])}",
            f"pilot_r = {r(d['r_pilot'])}",
            f"bolt_circle_r = {r(d['r_bolt'])}",
            f"bolt_dia = {r(d['r_bolt_hole'] * 2)}",
            f"csk_dia = {r(d['r_csk'] * 2)}",
            "",
            "# 1. Precision circular mounting flange with chamfered rim",
            "body = (",
            '    cq.Workplane("XY")',
            "    .circle(flange_diameter / 2)",
            "    .extrude(flange_h)",
            "    .edges()",
            f"    .chamfer({r(d['c_flange'])})",
            ")",
            "",
            "# 2. Stepped cylindrical outer housing & upper pilot register",
            "body = (",
            '    body.faces(">Z")',
            "    .workplane()",
            "    .circle(barrel_r)",
            f"    .extrude({r(d['z_fin_top'] - d['h_flange'])})",
            '    .faces(">Z")',
            "    .workplane()",
            f"    .circle({r(d['r_upper_step'])})",
            f"    .extrude({r(d['z_step_top'] - d['z_fin_top'])})",
            '    .faces(">Z")',
            "    .workplane()",
            "    .circle(pilot_r)",
            f"    .extrude({r(d['height'] - d['z_step_top'])})",
            ")",
            "",
            "# 3. Radial CNC cooling fins around barrel",
            f"fin_len = {r(d['fin_depth'] + 1.4)}",
            "fins = (",
            '    cq.Workplane("XY")',
            f"    .workplane(offset={r(d['z_fin_bot'])})",
            "    .polarArray(barrel_r + fin_len * 0.35, 0, 360, fin_count)",
            "    .rect(fin_len, 3.4)",
            f"    .extrude({r(d['z_fin_top'] - d['z_fin_bot'])})",
            ")",
            "body = body.union(fins)",
            "",
            "# 4. Countersunk bolt circle on mounting flange",
            "body = (",
            '    body.faces("<Z")',
            "    .workplane(offset=-flange_h)",
            "    .polarArray(bolt_circle_r, 0, 360, bolt_holes)",
            "    .cskHole(bolt_dia, csk_dia, 90)",
            ")",
            "",
            "# 5. Stepped central precision bearing bore with keyway & chamfer",
            "body = (",
            '    body.faces(">Z")',
            "    .workplane()",
            "    .hole(bore_diameter)",
            "    .center(bore_diameter / 2, 0)",
            f"    .rect({r(d['kw_depth'] * 2)}, 4.2)",
            f"    .cutBlind(-{r(d['height'] - d['z_bore_taper_top'])})",
            ")",
            "",
            "result = body.val()",
            "",
        ])
    lines = ["import cadquery as cq", "", "# Dimensions are in millimeters."]
    for index, feature in enumerate(features(template, params)):
        origin = tuple(round(v, 6) for v in feature["origin_mm"])
        vector = f"cq.Vector{origin}"
        if feature["type"] == "box":
            dimensions = ", ".join(str(round(v, 6)) for v in feature["size_mm"])
            solid = f"cq.Solid.makeBox({dimensions}, {vector})"
            if "fillet_radius_mm" in feature:
                radius = feature["fillet_radius_mm"]
                solid = f"cq.Workplane(obj={solid}).edges('|Z').fillet({radius}).val()"
        else:
            solid = (f"cq.Solid.makeCylinder({feature['diameter_mm'] / 2}, "
                     f"{feature['height_mm']}, {vector})")
        if index:
            method = "cut" if feature["operation"] == "cut" else "fuse"
            lines.append(f"result = result.{method}({solid})")
        else:
            lines.append(f"result = {solid}")
    return "\n".join(lines) + "\n"


class Mesh:
    def __init__(self):
        self.vertices = []
        self.faces = []
        self._indices = {}

    def triangle(self, a, b, c):
        face = []
        for point in (a, b, c):
            point = tuple(round(float(v), 8) or 0.0 for v in point)
            idx = self._indices.get(point)
            if idx is None:
                idx = self._indices[point] = len(self.vertices)
                self.vertices.append(point)
            face.append(idx)
        if len(set(face)) == 3:
            self.faces.append(tuple(face))

    def quad(self, a, b, c, d):
        self.triangle(a, b, c)
        self.triangle(a, c, d)


def box_csg(operations):
    """Emit just the exposed faces of the occupied rectilinear cells."""
    boxes = [
        (f["origin_mm"], tuple(a + b for a, b in zip(f["origin_mm"], f["size_mm"])),
         f["operation"] == "union")
        for f in operations
    ]
    axes = [sorted({round(point[axis], 8) for lo, hi, _ in boxes for point in (lo, hi)})
            for axis in range(3)]
    occupied = set()
    for cell in product(*(range(len(axis) - 1) for axis in axes)):
        center = [(axis[i] + axis[i+1]) / 2 for axis, i in zip(axes, cell)]
        solid = False
        for lo, hi, is_union in boxes:
            if all(a < v < b for a, v, b in zip(lo, center, hi)):
                solid = is_union
        if solid:
            occupied.add(cell)

    mesh = Mesh()
    for cell in sorted(occupied):
        for axis in range(3):
            u, v = (axis + 1) % 3, (axis + 2) % 3
            for direction in (-1, 1):
                neighbor = list(cell)
                neighbor[axis] += direction
                if tuple(neighbor) in occupied:
                    continue
                corners = []
                for du, dv in ((0, 0), (1, 0), (1, 1), (0, 1)):
                    corner = list(cell)
                    corner[axis] += int(direction > 0)
                    corner[u] += du
                    corner[v] += dv
                    corners.append(tuple(coords[i] for coords, i in zip(axes, corner)))
                mesh.quad(*(corners if direction > 0 else reversed(corners)))
    return mesh


def annulus(mesh, outer, inner, height, outer_sides):
    """Join corresponding counterclockwise loops with top, bottom and wall faces."""
    for i, exposed in enumerate(outer_sides):
        j = (i + 1) % len(outer)
        a, b, c, d = (point + (0,) for point in (outer[i], outer[j], inner[j], inner[i]))
        A, B, C, D = (point + (height,) for point in (outer[i], outer[j], inner[j], inner[i]))
        mesh.quad(A, B, C, D)
        mesh.quad(d, c, b, a)
        mesh.quad(c, d, D, C)
        if exposed:
            mesh.quad(a, b, B, A)


def ring(p):
    mesh = Mesh()
    unit = [(math.cos(i * math.tau / 48), math.sin(i * math.tau / 48)) for i in range(48)]
    outer = [(x*p["outer_diameter"]/2, y*p["outer_diameter"]/2) for x, y in unit]
    inner = [(x*p["inner_diameter"]/2, y*p["inner_diameter"]/2) for x, y in unit]
    annulus(mesh, outer, inner, p["height"], [True]*48)
    return mesh


def plate_outline(corners, center, exposed_sides, fillet_corner, radius):
    """Sample a quadrant outline and mark the segments along the exterior wall."""
    cx, cy = center
    segments = 6
    for edge, exposed in enumerate(exposed_sides):
        end_index = (edge + 1) % 4
        ax, ay = corners[edge]
        bx, by = corners[end_index]
        length = math.hypot(bx-ax, by-ay)
        ux, uy = (bx-ax)/length, (by-ay)/length
        if radius and edge == fillet_corner:
            ax, ay = ax + radius*ux, ay + radius*uy
        round_end = radius and end_index == fillet_corner
        if round_end:
            bx, by = bx - radius*ux, by - radius*uy
        start, end = math.atan2(ay-cy, ax-cx), math.atan2(by-cy, bx-cx)
        for step in range(segments):
            angle = start + ((end - start) % math.tau) * step / segments
            dx, dy = math.cos(angle), math.sin(angle)
            if step == 0:
                point = ax, ay
            elif edge % 2:
                point = ax, cy + (ax-cx)*dy/dx
            else:
                point = cx + (ay-cy)*dx/dy, ay
            yield point, (dx, dy), exposed
        if round_end:
            center_x, center_y = bx - radius*uy, by + radius*ux
            angle = math.atan2(-ux, uy)
            for step in range(segments):
                theta = angle + math.pi * step / (2 * segments)
                x, y = center_x + radius*math.cos(theta), center_y + radius*math.sin(theta)
                distance = math.hypot(x-cx, y-cy)
                yield (x, y), ((x-cx)/distance, (y-cy)/distance), True


def plate(p):
    mesh = Mesh()
    w, d = p["width"]/2, p["depth"]/2
    radius = p["hole_diameter"]/2
    fillet = p.get("fillet_radius", 0)
    for ix, iy in product(range(2), repeat=2):
        corners = [(ix*w, iy*d), ((ix+1)*w, iy*d), ((ix+1)*w, (iy+1)*d), (ix*w, (iy+1)*d)]
        cx, cy = (ix+0.5)*w, (iy+0.5)*d
        fillet_corner = ((0, 3), (1, 2))[ix][iy]
        exposed_sides = (iy == 0, ix == 1, iy == 1, ix == 0)
        outer, inner, outer_sides = [], [], []
        for point, (dx, dy), exposed in plate_outline(corners, (cx, cy), exposed_sides,
                                                       fillet_corner, fillet):
            outer.append(point)
            inner.append((cx + radius*dx, cy + radius*dy))
            outer_sides.append(exposed)
        annulus(mesh, outer, inner, p["thickness"], outer_sides)
    return mesh


def _planetary_flange_dims(p):
    outer_d = float(p["outer_diameter"])
    flange_d = float(p["flange_diameter"])
    height = float(p["height"])
    bore_d = float(p["bore_diameter"])
    fin_count = int(round(p["fin_count"]))
    bolt_holes = int(round(p["bolt_holes"]))

    r_fin_tip = outer_d / 2.0
    r_flange = flange_d / 2.0
    r_bore = bore_d / 2.0

    radial_body = r_fin_tip - r_bore
    fin_depth = min(max(1.8, radial_body * 0.28), radial_body * 0.35, height * 0.14)
    r_root = r_fin_tip - fin_depth
    r_collar = min(r_fin_tip - 0.8, r_root + min(1.8, fin_depth * 0.34))

    h_flange = min(max(4.0, height * 0.19), height * 0.32, 16.0)
    c_flange = min(1.6, h_flange * 0.16, max(0.3, (r_flange - r_fin_tip) * 0.12))
    r_flange_flat = r_flange - c_flange

    if r_flange_flat - r_fin_tip >= 7.0:
        r_bolt = (r_fin_tip + r_flange_flat) * 0.5
        flange_band = r_flange_flat - r_fin_tip
    else:
        r_bolt = (r_collar + r_flange_flat) * 0.5
        flange_band = r_flange_flat - r_collar

    max_chord_r = r_bolt * math.sin(math.pi / bolt_holes) * 0.62
    r_csk_max = min(
        flange_band * 0.34,
        max_chord_r,
        (r_flange_flat - r_bolt) - 0.6,
        (r_bolt - r_collar) - 1.0,
    )
    r_csk_max = max(0.6, r_csk_max)
    r_bolt_hole = min(max(1.1, flange_band * 0.195), r_csk_max * 0.64, 4.0)
    csk_depth = min(r_bolt_hole * 0.62, h_flange * 0.26, max(0.25, r_csk_max - r_bolt_hole))
    r_csk = r_bolt_hole + csk_depth

    body_wall = r_root - r_bore
    r_upper_step = r_bore + body_wall * 0.80
    c_step = min(1.1, body_wall * 0.09, height * 0.025)
    r_pilot = r_bore + body_wall * 0.56
    r_boss = max(r_pilot + 1.0, r_upper_step - c_step - 0.15)
    c_top = min(1.0, (r_pilot - r_bore) * 0.15, height * 0.022)

    bore_step = min(max(0.7, (r_pilot - r_bore) * 0.30), 2.5)
    r_bearing_seat = r_bore + bore_step
    c_bot = min(1.3, h_flange * 0.15, bore_step * 0.75)
    c_bore_top = min(1.5, (r_pilot - r_bore) * 0.20, height * 0.03)
    kw_depth = min(2.2, (r_pilot - r_bore) * 0.28)

    r_inner_max = max(r_collar, r_bearing_seat + c_bot)
    r_seam = (r_inner_max + (r_bolt - r_csk)) * 0.5

    z_collar_chamfer = h_flange + max(1.0, height * 0.042)
    z_collar_top = z_collar_chamfer + max(0.6, (r_collar - r_root) * 0.85)
    z_fin_bot = z_collar_top + 0.3
    z_fin_ramp_top = z_fin_bot + fin_depth * 1.12
    z_fin_top = height * 0.75
    z_fin_crown_bot = max(z_fin_ramp_top + 1.2, z_fin_top - min(2.8, fin_depth * 0.55))
    if z_fin_crown_bot <= z_fin_ramp_top + 0.5:
        z_fin_ramp_top = z_fin_bot + max(0.5, (z_fin_top - z_fin_bot) * 0.28)
        z_fin_crown_bot = z_fin_top - max(0.5, (z_fin_top - z_fin_bot) * 0.14)
    z_step_top = height * 0.87
    z_step_chamfer = z_step_top - c_step
    z_pilot_chamfer = height - c_top

    z_seat_top = max(h_flange + 1.2, height * 0.32)
    z_bore_taper_top = z_seat_top + bore_step * 1.15
    z_kw_ramp_top = z_bore_taper_top + kw_depth * 1.15
    z_bore_chamfer_bot = height - c_bore_top
    if z_kw_ramp_top >= z_bore_chamfer_bot - 1.0:
        z_seat_top = h_flange * 0.85
        z_bore_taper_top = z_seat_top + min(bore_step * 1.15, (z_bore_chamfer_bot - z_seat_top) * 0.4)
        z_kw_ramp_top = z_bore_taper_top + min(kw_depth * 1.15, (z_bore_chamfer_bot - z_bore_taper_top) * 0.4)

    return dict(
        outer_d=outer_d, flange_d=flange_d, height=height, bore_d=bore_d,
        fin_count=fin_count, bolt_holes=bolt_holes,
        r_fin_tip=r_fin_tip, r_flange=r_flange, r_bore=r_bore,
        fin_depth=fin_depth, r_root=r_root, r_collar=r_collar,
        h_flange=h_flange, c_flange=c_flange, r_flange_flat=r_flange_flat,
        r_bolt=r_bolt, r_bolt_hole=r_bolt_hole, csk_depth=csk_depth, r_csk=r_csk,
        r_upper_step=r_upper_step, c_step=c_step, r_pilot=r_pilot, r_boss=r_boss, c_top=c_top,
        bore_step=bore_step, r_bearing_seat=r_bearing_seat, c_bot=c_bot,
        c_bore_top=c_bore_top, kw_depth=kw_depth, r_seam=r_seam,
        z_collar_chamfer=z_collar_chamfer, z_collar_top=z_collar_top,
        z_fin_bot=z_fin_bot, z_fin_ramp_top=z_fin_ramp_top,
        z_fin_crown_bot=z_fin_crown_bot, z_fin_top=z_fin_top,
        z_step_chamfer=z_step_chamfer, z_step_top=z_step_top,
        z_pilot_chamfer=z_pilot_chamfer,
        z_seat_top=z_seat_top, z_bore_taper_top=z_bore_taper_top,
        z_kw_ramp_top=z_kw_ramp_top, z_bore_chamfer_bot=z_bore_chamfer_bot,
    )


def _zip_concentric_annulus(mesh, outer_pts, outer_angs, inner_pts, inner_angs, z, flip=False):
    """Watertight two-pointer triangulation between two CCW concentric rings of arbitrary sizes."""
    na, nb = len(outer_pts), len(inner_pts)
    a0 = outer_angs[0]
    j0 = min(range(nb), key=lambda k: abs(((inner_angs[k] - a0 + math.pi) % math.tau) - math.pi))
    o_pts = [(p[0], p[1], z) for p in outer_pts]
    i_pts = [(inner_pts[(j0 + k) % nb][0], inner_pts[(j0 + k) % nb][1], z) for k in range(nb)]
    o_ang = [((outer_angs[k] - a0) % math.tau) for k in range(na)]
    i_ang = [((inner_angs[(j0 + k) % nb] - a0) % math.tau) for k in range(nb)]
    if i_ang[0] > math.pi:
        i_ang[0] -= math.tau
    for k in range(1, nb):
        while i_ang[k] <= i_ang[k - 1]:
            i_ang[k] += math.tau

    def emit(p, q, r):
        if flip:
            mesh.triangle(p, r, q)
        else:
            mesh.triangle(p, q, r)

    ia = ib = 0
    while ia < na or ib < nb:
        next_a = o_ang[ia + 1] if ia + 1 < na else o_ang[0] + math.tau
        next_b = i_ang[ib + 1] if ib + 1 < nb else i_ang[0] + math.tau
        if ib == nb or (ia < na and next_a <= next_b):
            emit(o_pts[ia % na], o_pts[(ia + 1) % na], i_pts[ib % nb])
            ia += 1
        else:
            emit(o_pts[ia % na], i_pts[(ib + 1) % nb], i_pts[ib % nb])
            ib += 1


def _quad_strip(mesh, ring0, ring1):
    n = len(ring0)
    for i in range(n):
        j = (i + 1) % n
        mesh.quad(ring0[i], ring0[j], ring1[j], ring1[i])


def planetary_flange(p):
    """Build a watertight 2-manifold CNC Flanged Servo Gearbox Housing in millimeters."""
    d = _planetary_flange_dims(p)
    mesh = Mesh()
    f_cnt = d["fin_count"]
    b_cnt = d["bolt_holes"]
    pitch = math.tau / f_cnt

    # 5 symmetric angular samples per cooling fin for sharp 2.1 deg flanks and smooth valleys
    barrel_angs = []
    fin_mask = []
    for k in range(f_cnt):
        base = k * pitch
        for frac, is_tip in ((0.0, False), (0.28, False), (0.37, True), (0.63, True), (0.72, False)):
            barrel_angs.append((base + frac * pitch) % math.tau)
            fin_mask.append(is_tip)
    n_bar = len(barrel_angs)

    # Pick front-facing alignment boss around -54 deg (facing default isometric camera)
    # and bore keyway on opposite far wall (+126 deg) so it is clearly visible down the bore.
    boss_ang = -math.radians(54.0)
    kw_ang = math.radians(126.0)
    k_boss = min(range(f_cnt), key=lambda k: abs((((k + 0.5) * pitch - boss_ang + math.pi) % math.tau) - math.pi))
    k_kw = min(range(f_cnt), key=lambda k: abs(((k * pitch - kw_ang + math.pi) % math.tau) - math.pi))
    boss_center_idx = k_boss * 5
    boss_indices = {(boss_center_idx + off) % n_bar for off in (2, 3)}
    kw_center_idx = k_kw * 5
    kw_indices = {(kw_center_idx + off) % n_bar for off in (-1, 0, 1)}
    kw_center_ang = barrel_angs[kw_center_idx]

    def ring_xy(radii):
        return [(radii[i] * math.cos(barrel_angs[i]), radii[i] * math.sin(barrel_angs[i]))
                for i in range(n_bar)]

    def ring_xyz(radii, z):
        return [(radii[i] * math.cos(barrel_angs[i]), radii[i] * math.sin(barrel_angs[i]), z)
                for i in range(n_bar)]

    r_collar_arr = [d["r_collar"]] * n_bar
    r_root_arr = [d["r_root"]] * n_bar
    r_finned_arr = [d["r_fin_tip"] if fin_mask[i] else d["r_root"] for i in range(n_bar)]
    r_step_arr = [d["r_upper_step"]] * n_bar
    r_step_ch_arr = [d["r_upper_step"] - d["c_step"]] * n_bar
    r_pilot_arr = [d["r_boss"] if i in boss_indices else d["r_pilot"] for i in range(n_bar)]
    r_pilot_top_arr = [r - d["c_top"] for r in r_pilot_arr]

    # Outer barrel + radial cooling fins + stepped shoulder + pilot + alignment boss
    outer_stations = [
        (r_collar_arr, d["h_flange"]),
        (r_collar_arr, d["z_collar_chamfer"]),
        (r_root_arr, d["z_collar_top"]),
        (r_root_arr, d["z_fin_bot"]),
        (r_finned_arr, d["z_fin_ramp_top"]),
        (r_finned_arr, d["z_fin_crown_bot"]),
        (r_root_arr, d["z_fin_top"]),
        (r_step_arr, d["z_fin_top"]),
        (r_step_arr, d["z_step_chamfer"]),
        (r_step_ch_arr, d["z_step_top"]),
        (r_pilot_arr, d["z_step_top"]),
        (r_pilot_arr, d["z_pilot_chamfer"]),
        (r_pilot_top_arr, d["height"]),
    ]
    outer_rings = [ring_xyz(rad, z) for rad, z in outer_stations]
    for s in range(len(outer_rings) - 1):
        _quad_strip(mesh, outer_rings[s], outer_rings[s + 1])

    # Inner stepped central precision bearing bore + keyway + lead-in chamfers
    r_bore_kw_arr = []
    for i in range(n_bar):
        if i in kw_indices:
            da = ((barrel_angs[i] - kw_center_ang + math.pi) % math.tau) - math.pi
            flat_r = (d["r_bore"] + d["kw_depth"]) / max(0.85, math.cos(da))
            r_bore_kw_arr.append(min(flat_r, d["r_bore"] + d["kw_depth"] * 1.08))
        else:
            r_bore_kw_arr.append(d["r_bore"])
    r_bore_top_arr = [r + d["c_bore_top"] for r in r_bore_kw_arr]
    r_bore_plain_arr = [d["r_bore"]] * n_bar
    r_seat_arr = [d["r_bearing_seat"]] * n_bar
    r_seat_bot_arr = [d["r_bearing_seat"] + d["c_bot"]] * n_bar

    bore_stations = [
        (r_bore_top_arr, d["height"]),
        (r_bore_kw_arr, d["z_bore_chamfer_bot"]),
        (r_bore_kw_arr, d["z_kw_ramp_top"]),
        (r_bore_plain_arr, d["z_bore_taper_top"]),
        (r_seat_arr, d["z_seat_top"]),
        (r_seat_arr, d["c_bot"]),
        (r_seat_bot_arr, 0.0),
    ]
    bore_rings = [ring_xyz(rad, z) for rad, z in bore_stations]

    # Top annular deck (z = height) joins outer top chamfer to inner bore lead-in 1-to-1
    _quad_strip(mesh, outer_rings[-1], bore_rings[0])
    for s in range(len(bore_rings) - 1):
        _quad_strip(mesh, bore_rings[s], bore_rings[s + 1])

    # Mounting flange outer rim & star-shaped countersunk bolt wedges (zero T-junctions)
    half_sector = math.pi / b_cnt
    alpha_hole = math.asin(min(0.95, d["r_csk"] / d["r_bolt"]))
    alpha_star = math.acos(min(0.98, d["r_seam"] / d["r_bolt"]))
    alpha = min(half_sector, max(alpha_hole * 1.18, (alpha_hole + alpha_star) * 0.5))
    alpha = min(half_sector, alpha_star * 0.90) if alpha >= alpha_star else alpha
    has_spacer = (half_sector - alpha) > 1e-4

    m_arc = 4
    s_gap = 4 if has_spacer else 0
    flange_angs = []
    r_out_flat = d["r_flange_flat"]
    r_seam = d["r_seam"]
    r_bolt = d["r_bolt"]
    h_fl = d["h_flange"]
    z_csk_bot = h_fl - d["csk_depth"]

    bolt_offset = half_sector
    for k in range(b_cnt):
        tc = bolt_offset + k * (math.tau / b_cnt)
        a_lo = tc - alpha
        a_hi = tc + alpha
        outer_arc = [
            (r_out_flat * math.cos(a_lo + (a_hi - a_lo) * t / m_arc),
             r_out_flat * math.sin(a_lo + (a_hi - a_lo) * t / m_arc))
            for t in range(m_arc + 1)
        ]
        inner_arc = [
            (r_seam * math.cos(a_lo + (a_hi - a_lo) * t / m_arc),
             r_seam * math.sin(a_lo + (a_hi - a_lo) * t / m_arc))
            for t in range(m_arc + 1)
        ]
        mr = (r_bolt * math.cos(a_hi), r_bolt * math.sin(a_hi))
        ml = (r_bolt * math.cos(a_lo), r_bolt * math.sin(a_lo))
        perim = outer_arc + [mr] + list(reversed(inner_arc)) + [ml]

        cx, cy = r_bolt * math.cos(tc), r_bolt * math.sin(tc)
        h_top, h_mid, h_bot = [], [], []
        for px, py in perim:
            dx, dy = px - cx, py - cy
            dist = math.hypot(dx, dy)
            ux, uy = dx / dist, dy / dist
            h_top.append((cx + d["r_csk"] * ux, cy + d["r_csk"] * uy, h_fl))
            h_mid.append((cx + d["r_bolt_hole"] * ux, cy + d["r_bolt_hole"] * uy, z_csk_bot))
            h_bot.append((cx + d["r_bolt_hole"] * ux, cy + d["r_bolt_hole"] * uy, 0.0))

        np_len = len(perim)
        for t in range(np_len):
            tn = (t + 1) % np_len
            p0t = (perim[t][0], perim[t][1], h_fl)
            p1t = (perim[tn][0], perim[tn][1], h_fl)
            p0b = (perim[t][0], perim[t][1], 0.0)
            p1b = (perim[tn][0], perim[tn][1], 0.0)
            mesh.quad(p0t, p1t, h_top[tn], h_top[t])
            mesh.quad(h_bot[t], h_bot[tn], p1b, p0b)
            mesh.quad(h_top[t], h_top[tn], h_mid[tn], h_mid[t])
            mesh.quad(h_mid[t], h_mid[tn], h_bot[tn], h_bot[t])

        for t in range(m_arc):
            flange_angs.append((a_lo + (a_hi - a_lo) * t / m_arc) % math.tau)

        if has_spacer:
            g_lo = a_hi
            g_hi = bolt_offset + (k + 1) * (math.tau / b_cnt) - alpha
            for t in range(s_gap):
                ang0 = g_lo + (g_hi - g_lo) * t / s_gap
                ang1 = g_lo + (g_hi - g_lo) * (t + 1) / s_gap
                flange_angs.append(ang0 % math.tau)
                c0, s0 = math.cos(ang0), math.sin(ang0)
                c1, s1 = math.cos(ang1), math.sin(ang1)
                for r0, r1 in ((r_seam, r_bolt), (r_bolt, r_out_flat)):
                    mesh.quad((r1 * c0, r1 * s0, h_fl), (r1 * c1, r1 * s1, h_fl),
                              (r0 * c1, r0 * s1, h_fl), (r0 * c0, r0 * s0, h_fl))
                    mesh.quad((r0 * c0, r0 * s0, 0.0), (r0 * c1, r0 * s1, 0.0),
                              (r1 * c1, r1 * s1, 0.0), (r1 * c0, r1 * s0, 0.0))

    fl_bot = [(r_out_flat * math.cos(a), r_out_flat * math.sin(a), 0.0) for a in flange_angs]
    fl_lo = [(d["r_flange"] * math.cos(a), d["r_flange"] * math.sin(a), d["c_flange"]) for a in flange_angs]
    fl_hi = [(d["r_flange"] * math.cos(a), d["r_flange"] * math.sin(a), h_fl - d["c_flange"]) for a in flange_angs]
    fl_top = [(r_out_flat * math.cos(a), r_out_flat * math.sin(a), h_fl) for a in flange_angs]
    _quad_strip(mesh, fl_bot, fl_lo)
    _quad_strip(mesh, fl_lo, fl_hi)
    _quad_strip(mesh, fl_hi, fl_top)

    seam_xy = [(r_seam * math.cos(a), r_seam * math.sin(a)) for a in flange_angs]
    collar_xy = ring_xy(r_collar_arr)
    bore_bot_xy = ring_xy(r_seat_bot_arr)
    _zip_concentric_annulus(mesh, seam_xy, flange_angs, collar_xy, barrel_angs, h_fl, flip=False)
    _zip_concentric_annulus(mesh, seam_xy, flange_angs, bore_bot_xy, barrel_angs, 0.0, flip=True)
    return mesh


def tessellate(template, params):
    if template == "planetary_flange":
        return planetary_flange(params)
    if template == "spacer_ring":
        return ring(params)
    if template == "mounting_plate":
        return plate(params)
    return box_csg(features(template, params))


def cadquery_shape(template, params):
    import cadquery as cq

    if template == "planetary_flange":
        d = _planetary_flange_dims(params)
        solid = cq.Solid.makeCylinder(d["r_flange"], d["h_flange"], cq.Vector(0, 0, 0))
        solid = solid.fuse(
            cq.Solid.makeCylinder(d["r_root"], d["z_fin_top"], cq.Vector(0, 0, 0))
        )
        solid = solid.fuse(
            cq.Solid.makeCylinder(
                d["r_upper_step"], d["z_step_top"] - d["z_fin_top"], cq.Vector(0, 0, d["z_fin_top"])
            )
        )
        solid = solid.fuse(
            cq.Solid.makeCylinder(
                d["r_pilot"], d["height"] - d["z_step_top"], cq.Vector(0, 0, d["z_step_top"])
            )
        )
        fin_len = d["fin_depth"] + 1.4
        fin_h = d["z_fin_top"] - d["z_fin_bot"]
        if hasattr(cq, "Workplane"):
            fins = (
                cq.Workplane("XY")
                .workplane(offset=d["z_fin_bot"])
                .polarArray(d["r_root"] + fin_len * 0.35, 0, 360, d["fin_count"])
                .rect(fin_len, 3.4)
                .extrude(fin_h)
                .val()
            )
            solid = solid.fuse(fins)
        else:
            for idx in range(d["fin_count"]):
                angle = idx * math.tau / d["fin_count"]
                cx = (d["r_root"] + fin_len * 0.35) * math.cos(angle)
                cy = (d["r_root"] + fin_len * 0.35) * math.sin(angle)
                fin = cq.Solid.makeBox(fin_len, 3.4, fin_h, cq.Vector(cx - fin_len / 2, cy - 1.7, d["z_fin_bot"]))
                solid = solid.fuse(fin)
        solid = solid.cut(
            cq.Solid.makeCylinder(d["r_bore"], d["height"] + 0.2, cq.Vector(0, 0, -0.1))
        )
        # H01 parity: stepped bearing seat, bore keyway, and countersunk bolt circle matching stdlib planetary_flange
        solid = solid.cut(
            cq.Solid.makeCylinder(d["r_bearing_seat"], d["z_seat_top"] + 0.1, cq.Vector(0, 0, -0.1))
        )
        kw_h = max(0.5, d["height"] - d["z_bore_taper_top"])
        kw_ang = math.radians(126.0)
        kw_box = cq.Solid.makeBox(
            d["kw_depth"] * 2.0,
            4.2,
            kw_h + 0.2,
            cq.Vector(d["r_bore"] - d["kw_depth"], -2.1, d["z_bore_taper_top"]),
        )
        if hasattr(kw_box, "rotate"):
            kw_box = kw_box.rotate(cq.Vector(0, 0, 0), cq.Vector(0, 0, 1), math.degrees(kw_ang))
        solid = solid.cut(kw_box)
        for idx in range(d["bolt_holes"]):
            angle = (idx + 0.5) * math.tau / d["bolt_holes"]
            bx = d["r_bolt"] * math.cos(angle)
            by = d["r_bolt"] * math.sin(angle)
            hole = cq.Solid.makeCylinder(d["r_bolt_hole"], d["h_flange"] + 0.2, cq.Vector(bx, by, -0.1))
            solid = solid.cut(hole)
            if hasattr(cq.Solid, "makeCone"):
                csk = cq.Solid.makeCone(
                    d["r_bolt_hole"],
                    d["r_csk"],
                    d["csk_depth"] + 0.05,
                    cq.Vector(bx, by, d["h_flange"] - d["csk_depth"]),
                )
                solid = solid.cut(csk)
    else:
        solid = None
        for feature in features(template, params):
            origin = cq.Vector(*feature["origin_mm"])
            if feature["type"] == "box":
                primitive = cq.Solid.makeBox(*feature["size_mm"], origin)
                if "fillet_radius_mm" in feature:
                    primitive = cq.Workplane(obj=primitive).edges("|Z").fillet(feature["fillet_radius_mm"]).val()
            else:
                primitive = cq.Solid.makeCylinder(feature["diameter_mm"] / 2,
                                                  feature["height_mm"], origin)
            if solid is None:
                solid = primitive
            elif feature["operation"] == "cut":
                solid = solid.cut(primitive)
            else:
                solid = solid.fuse(primitive)
    return solid.clean()


def cadquery_mesh(template, params):
    points, faces = cadquery_shape(template, params).tessellate(0.05, 0.15)
    mesh = Mesh()
    for face in faces:
        mesh.triangle(*(points[i].toTuple() for i in face))
    return mesh


def manifold_mesh(template, params):
    import manifold3d as md

    if template == "planetary_flange":
        d = _planetary_flange_dims(params)
        solid = md.Manifold.cylinder(d["h_flange"], d["r_flange"], circular_segments=64)
        solid += md.Manifold.cylinder(d["z_fin_top"], d["r_root"], circular_segments=64)
        solid += md.Manifold.cylinder(
            d["z_step_top"] - d["z_fin_top"], d["r_upper_step"], circular_segments=64
        ).translate((0, 0, d["z_fin_top"]))
        solid += md.Manifold.cylinder(
            d["height"] - d["z_step_top"], d["r_pilot"], circular_segments=64
        ).translate((0, 0, d["z_step_top"]))
        fin_len = d["fin_depth"] + 1.4
        fin_h = d["z_fin_top"] - d["z_fin_bot"]
        base_fin = md.Manifold.cube((fin_len, 3.4, fin_h)).translate(
            (d["r_root"] - 1.0, -1.7, d["z_fin_bot"])
        )
        for idx in range(d["fin_count"]):
            deg = idx * 360.0 / d["fin_count"]
            solid += base_fin.rotate((0.0, 0.0, deg))
        solid -= md.Manifold.cylinder(d["height"] + 0.2, d["r_bore"], circular_segments=64).translate(
            (0, 0, -0.1)
        )
        # H01 parity: stepped bearing seat, bore keyway, and countersunk bolt circle matching stdlib planetary_flange
        solid -= md.Manifold.cylinder(d["z_seat_top"] + 0.1, d["r_bearing_seat"], circular_segments=64).translate(
            (0, 0, -0.1)
        )
        kw_h = max(0.5, d["height"] - d["z_bore_taper_top"])
        kw_box = md.Manifold.cube((d["kw_depth"] * 2.0, 4.2, kw_h + 0.2)).translate(
            (d["r_bore"] - d["kw_depth"], -2.1, d["z_bore_taper_top"])
        ).rotate((0.0, 0.0, 126.0))
        solid -= kw_box
        for idx in range(d["bolt_holes"]):
            angle = (idx + 0.5) * math.tau / d["bolt_holes"]
            bx = d["r_bolt"] * math.cos(angle)
            by = d["r_bolt"] * math.sin(angle)
            solid -= md.Manifold.cylinder(
                d["h_flange"] + 0.2, d["r_bolt_hole"], circular_segments=32
            ).translate((bx, by, -0.1))
            solid -= md.Manifold.cylinder(
                d["csk_depth"] + 0.05, d["r_bolt_hole"], d["r_csk"], circular_segments=32
            ).translate((bx, by, d["h_flange"] - d["csk_depth"]))
    else:
        solid = None
        for feature in features(template, params):
            if "fillet_radius_mm" in feature:
                w, d, h = feature["size_mm"]
                r = feature["fillet_radius_mm"]
                primitive = md.Manifold.cube((w - 2*r, d, h)).translate((r, 0, 0))
                primitive += md.Manifold.cube((w, d - 2*r, h)).translate((0, r, 0))
                for x, y in product((r, w-r), (r, d-r)):
                    primitive += md.Manifold.cylinder(h, r, circular_segments=48).translate((x, y, 0))
            elif feature["type"] == "box":
                primitive = md.Manifold.cube(feature["size_mm"])
            else:
                primitive = md.Manifold.cylinder(feature["height_mm"], feature["diameter_mm"] / 2,
                                                circular_segments=48)
            primitive = primitive.translate(feature["origin_mm"])
            if solid is None:
                solid = primitive
            elif feature["operation"] == "cut":
                solid -= primitive
            else:
                solid += primitive
    result = solid.to_mesh()
    mesh = Mesh()
    for face in result.tri_verts:
        mesh.triangle(*(result.vert_properties[i][:3] for i in face))
    return mesh


def cross(u, v):
    return (u[1]*v[2] - u[2]*v[1], u[2]*v[0] - u[0]*v[2], u[0]*v[1] - u[1]*v[0])


def face_normal(a, b, c):
    return cross(tuple(y-x for x, y in zip(a, b)), tuple(y-x for x, y in zip(a, c)))


def stats(mesh, *, overhang_angle_deg=45.0):
    low = tuple(min(axis) for axis in zip(*mesh.vertices))
    high = tuple(max(axis) for axis in zip(*mesh.vertices))
    size = tuple(round(b-a, 8) for a, b in zip(low, high))
    edges = Counter()
    oriented = Counter()
    volumes = []
    overhangs = 0
    overhang_area_mm2 = 0.0
    max_overhang_angle = 0.0
    bed_contact_area_mm2 = 0.0
    surface_area_mm2 = 0.0
    overhang_limit_deg = float(overhang_angle_deg)
    for i, j, k in mesh.faces:
        for a, b in ((i, j), (j, k), (k, i)):
            edges[min(a, b), max(a, b)] += 1
            oriented[a, b] += 1
        a, b, c = [mesh.vertices[idx] for idx in (i, j, k)]
        volumes.append(sum(x*y for x, y in zip(a, cross(b, c))) / 6)
        normal = face_normal(a, b, c)
        mag = math.hypot(*normal)
        tri_area = 0.5 * mag
        surface_area_mm2 += tri_area
        if mag > 1e-12:
            nz_unit = normal[2] / mag
            # Bed contact: downward-facing triangles lying on Z == low[2]
            if nz_unit < -0.98 and max(abs(a[2] - low[2]), abs(b[2] - low[2]), abs(c[2] - low[2])) <= 1e-4:
                bed_contact_area_mm2 += tri_area
            elif nz_unit < -1e-6 and max(a[2], b[2], c[2]) > low[2] + 1e-7:
                # Angle from vertical (0 deg = vertical wall, 90 deg = horizontal ceiling)
                slope_from_vert = math.degrees(math.asin(min(1.0, max(0.0, -nz_unit))))
                if slope_from_vert > max_overhang_angle:
                    max_overhang_angle = slope_from_vert
                if slope_from_vert > overhang_limit_deg + 1e-4:
                    overhangs += 1
                    overhang_area_mm2 += tri_area

    open_edges = sum(1 for count in edges.values() if count < 2)
    non_manifold_edges = sum(
        1 for (a, b), count in edges.items()
        if count > 2 or (count == 2 and oriented[a, b] != oriented[b, a])
    )
    bbox = dict(min=low, max=high, size=size, width=size[0], depth=size[1], height=size[2])
    volume = abs(math.fsum(volumes))
    footprint_mm2 = max(1e-6, size[0] * size[1])
    return dict(
        vertex_count=len(mesh.vertices), face_count=len(mesh.faces), triangle_count=len(mesh.faces),
        bounding_box_mm=bbox, bounds_mm=bbox, volume_mm3=round(volume, 8),
        volume_cm3=round(volume / 1000, 9),
        surface_area_cm2=round(surface_area_mm2 / 100.0, 4),
        watertight=bool(edges) and open_edges == 0 and non_manifold_edges == 0,
        open_edge_count=open_edges,
        non_manifold_edge_count=non_manifold_edges,
        overhang_face_count=overhangs,
        overhang_area_mm2=round(overhang_area_mm2, 4),
        max_overhang_angle_deg=round(max_overhang_angle, 2),
        bed_contact_area_mm2=round(bed_contact_area_mm2, 4),
        bed_adhesion_ratio=round(min(1.0, bed_contact_area_mm2 / footprint_mm2), 4),
    )


def section_slice(mesh, z_mm):
    """Compute exact 2D cross-section segments at horizontal plane Z = z_mm."""
    z = float(z_mm)
    segs = []
    for i, j, k in mesh.faces:
        a, b, c = mesh.vertices[i], mesh.vertices[j], mesh.vertices[k]
        pts = []
        for p, q in ((a, b), (b, c), (c, a)):
            zp, zq = p[2], q[2]
            if (zp < z <= zq) or (zq < z <= zp):
                t = (z - zp) / (zq - zp)
                pts.append((round(p[0] + t * (q[0] - p[0]), 4), round(p[1] + t * (q[1] - p[1]), 4)))
        if len(pts) == 2 and math.hypot(pts[1][0] - pts[0][0], pts[1][1] - pts[0][1]) > 1e-5:
            segs.append([pts[0][0], pts[0][1], pts[1][0], pts[1][1]])
    return {
        "z_mm": round(z, 4),
        "segment_count": len(segs),
        "segments": segs[:320],
    }


def min_wall(template, p):
    if template == "planetary_flange":
        d = _planetary_flange_dims(p)
        radial_barrel_wall = d["r_pilot"] - (d["r_bore"] + d["kw_depth"])
        flange_outer_wall = d["r_flange_flat"] - (d["r_bolt"] + d["r_csk"])
        flange_inner_wall = (d["r_bolt"] - d["r_csk"]) - d["r_collar"]
        flange_axial_wall = d["h_flange"] - d["csk_depth"]
        fin_blade_width = 2.0 * d["r_fin_tip"] * math.sin(0.13 * math.tau / d["fin_count"])
        return min(radial_barrel_wall, flange_outer_wall, flange_inner_wall,
                   flange_axial_wall, fin_blade_width)
    if template == "enclosure":
        return p["wall_thickness"]
    if template == "spacer_ring":
        return (p["outer_diameter"] - p["inner_diameter"]) / 2
    if template == "mounting_plate":
        return min(p["thickness"], min(p["width"], p["depth"]) / 4 - p["hole_diameter"] / 2)
    return p["thickness"]
