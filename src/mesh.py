"""Parametric solids in millimeters and indexed, outward-wound triangle meshes."""

from collections import Counter
from itertools import product
import math


TEMPLATES = {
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
        if name not in defaults or name in seen:
            raise ValueError("Unknown or duplicate parameter for this template.")
        minimum = 0 if name == "fillet_radius" else 0.01
        if type(value) not in (int, float) or not minimum <= value <= 10_000:
            raise ValueError(f"{name} must be a number from {minimum} to 10000 mm.")
        values[name] = round(float(value), 6)
        seen.add(name)

    t = values.get("wall_thickness", values.get("thickness", 0))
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


def tessellate(template, params):
    if template == "spacer_ring":
        return ring(params)
    if template == "mounting_plate":
        return plate(params)
    return box_csg(features(template, params))


def cadquery_mesh(template, params):
    import cadquery as cq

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
    points, faces = solid.clean().tessellate(0.05, 0.15)
    mesh = Mesh()
    for face in faces:
        mesh.triangle(*(points[i].toTuple() for i in face))
    return mesh


def manifold_mesh(template, params):
    import manifold3d as md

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


def stats(mesh):
    low = tuple(min(axis) for axis in zip(*mesh.vertices))
    high = tuple(max(axis) for axis in zip(*mesh.vertices))
    size = tuple(round(b-a, 8) for a, b in zip(low, high))
    edges = Counter()
    oriented = Counter()
    volumes = []
    overhangs = 0
    for i, j, k in mesh.faces:
        for a, b in ((i, j), (j, k), (k, i)):
            edges[min(a, b), max(a, b)] += 1
            oriented[a, b] += 1
        a, b, c = [mesh.vertices[idx] for idx in (i, j, k)]
        volumes.append(sum(x*y for x, y in zip(a, cross(b, c))) / 6)
        normal = face_normal(a, b, c)
        if normal[2] < -math.hypot(*normal) / math.sqrt(2) and max(a[2], b[2], c[2]) > low[2] + 1e-7:
            overhangs += 1

    bbox = dict(min=low, max=high, size=size, width=size[0], depth=size[1], height=size[2])
    volume = abs(math.fsum(volumes))
    return dict(
        vertex_count=len(mesh.vertices), face_count=len(mesh.faces), triangle_count=len(mesh.faces),
        bounding_box_mm=bbox, bounds_mm=bbox, volume_mm3=round(volume, 8),
        volume_cm3=round(volume / 1000, 9),
        watertight=bool(edges) and all(count == 2 and oriented[a, b] == oriented[b, a]
                                      for (a, b), count in edges.items()),
        overhang_face_count=overhangs,
    )


def min_wall(template, p):
    if template == "enclosure":
        return p["wall_thickness"]
    if template == "spacer_ring":
        return (p["outer_diameter"] - p["inner_diameter"]) / 2
    if template == "mounting_plate":
        return min(p["thickness"], min(p["width"], p["depth"]) / 4 - p["hole_diameter"] / 2)
    return p["thickness"]
