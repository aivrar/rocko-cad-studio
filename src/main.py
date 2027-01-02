"""Tier 2 tool entrypoint for Rocko CAD Studio."""

import ast
import builtins
import hashlib
from importlib.util import find_spec
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
from uuid import uuid4

# The host can load this entrypoint directly from its file.
SRC_ROOT = Path(__file__).resolve().parent
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

import backends  # noqa: E402
import bom  # noqa: E402
import exports  # noqa: E402
import mesh  # noqa: E402
import storage  # noqa: E402
from storage import CadError  # noqa: E402


VERSION = "0.3.6"
DB_PATH = SRC_ROOT.parent / "data" / storage.DB_NAME
RESPONSE_LIMIT = 35_800
SCRIPT_LIMIT = 8_192
WRITE_TOOLS = {
    "part_create", "param_update", "script_save", "export_mesh", "openscad_plan",
    "openscad_render", "cadquery_execute", "backend_install", "backend_remove",
}
OPTIONAL_ENGINES = ("cadquery", "manifold3d", "trimesh")
TEMPLATE_NAMES = {
    "planetary_flange": "CNC Flanged Servo Gearbox Housing",
    "enclosure": "Enclosure", "l_bracket": "L-Bracket",
    "mounting_plate": "Mounting Plate", "spacer_ring": "Spacer Ring",
}
MANIFEST_PATH = SRC_ROOT.parent / "rocko-app.json"
TOOL_INPUTS = {tool["name"]: tool["input_schema"]
               for tool in json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))["tools"]}


def encoded_size(value):
    return len(json.dumps(value, allow_nan=False).encode("utf-8"))


def sha256(script):
    return hashlib.sha256(script.encode("utf-8")).hexdigest()


def data_root(context):
    return backends.validate_data_dir(part_path(context).parent)


def _bump_host_state(context):
    """Best-effort host watermark bump so Agent Rocko dispatches host.state.changed."""
    try:
        fallback_dir = part_path(context).parent
        storage.bump_host_state(context, fallback_data_dir=fallback_dir)
    except (sqlite3.Error, OSError, CadError):
        pass


def backend_status(data_dir=None, engines=None):
    status = {"stdlib": True}
    for name in OPTIONAL_ENGINES:
        try:
            status[name] = find_spec(name) is not None
        except (ImportError, ValueError):
            status[name] = False
    if engines is None and data_dir is not None:
        engines = backends.detect_all_engines(data_dir)
    if engines is not None:
        cq = engines["cadquery"]
        cq_pkgs = set(cq.get("packages") or ())
        if cq["ready"] and cq.get("cadquery_available", True):
            status["cadquery"] = True
        if cq["ready"] and "manifold3d" in cq_pkgs:
            status["manifold3d"] = True
        if cq["ready"] and "trimesh" in cq_pkgs:
            status["trimesh"] = True
        status["freecad"] = bool(engines["freecad"]["ready"])
        status["freecadcmd"] = bool(engines["freecad"]["ready"])
        status["openscad"] = bool(engines["openscad"]["ready"])
    else:
        fc = bool(shutil.which("freecadcmd") or shutil.which("FreeCADCmd"))
        status["freecad"] = fc
        status["freecadcmd"] = fc
        status["openscad"] = bool(shutil.which("openscad"))
    return status


def part_path(context):
    if "data_dir" in context:
        return storage.absolute_path(context["data_dir"]) / storage.DB_NAME
    env_dir = os.environ.get("ROCKO_APP_DATA_DIR")
    if env_dir:
        return storage.absolute_path(env_dir) / storage.DB_NAME
    return DB_PATH


def part_id(args):
    value = args["part_id"]
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value):
        raise ValueError("Invalid part ID.")
    return value


def load_part(args, context):
    with storage.database(part_path(context)) as connection:
        return storage.get(connection, part_id(args))


def public_part(part):
    template, params = part["template"], part["params"]
    tree = mesh.features(template, params)
    stats = mesh.stats(mesh.tessellate(template, params))
    return dict(part, id=part["part_id"], parameters=params, feature_tree=tree,
                mesh_stats=stats, units="mm")


def part_result(part):
    return dict(part=public_part(part), part_id=part["part_id"], revision=part["revision"])


def param_arguments(args):
    if "params" in args and "parameters" in args:
        raise ValueError("Supply one parameter object.")
    return args.get("parameters", args.get("params", {}))


def check_revision(part, args):
    if "expected_revision" in args and args["expected_revision"] != part["revision"]:
        raise CadError(409, "revision_conflict", "Reload the part before updating it.",
                       current_revision=part["revision"])


def part_list(args, context):
    after, limit = args.get("after", ""), args.get("limit", 40)
    if after and not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", after):
        raise ValueError("Invalid list cursor.")
    with storage.database(part_path(context)) as connection:
        parts, more = storage.list_parts(connection, after, limit)
    templates = [dict(id=key, template=key, name=TEMPLATE_NAMES[key], params=params,
                      parameters=params) for key, params in mesh.TEMPLATES.items()]
    page = []
    remaining = RESPONSE_LIMIT - encoded_size(templates) - 512
    for part in parts:
        remaining -= encoded_size(part) + 2
        if remaining < 0:
            more = True
            break
        page.append(part)
    result = dict(parts=page, templates=templates, has_more=more)
    if more:
        result["next_after"] = page[-1]["part_id"]
    return result


def part_create(args, context):
    template = args["template"]
    name = args.get("name", TEMPLATE_NAMES[template]).strip()
    if not 1 <= len(name) <= 120 or any(ord(c) < 32 for c in name):
        raise ValueError("Enter a part name of 1 to 120 characters without control characters.")
    name.encode("utf-8")
    params = mesh.parameters(template, param_arguments(args))
    script = mesh.starter_script(template, params)
    part = dict(part_id=uuid4().hex, name=name, template=template, params=params, script=script,
                script_sha256=sha256(script), revision=1)
    result = part_result(part)
    with storage.database(part_path(context), write=True) as connection:
        storage.insert(connection, part)
    return result


def part_get(args, context):
    return part_result(load_part(args, context))


def param_update(args, context):
    changes = param_arguments(args)
    if not changes:
        raise ValueError("Supply at least one updated parameter.")
    with storage.database(part_path(context), write=True) as connection:
        part = storage.get(connection, part_id(args))
        check_revision(part, args)
        template, previous = part["template"], part["params"]
        part["params"] = mesh.parameters(template, changes, previous)
        if part["script"] == mesh.starter_script(template, previous):
            part["script"] = mesh.starter_script(template, part["params"])
            part["script_sha256"] = sha256(part["script"])
        part["revision"] += 1
        result = part_result(part)
        storage.update(connection, part)
    return result


# Recognize a modeling subset and store the source without executing it.
SAFE_MODULES = {"cadquery", "math"}
SAFE_NAMES = {
    "abs", "all", "any", "bool", "dict", "enumerate", "float", "int", "len", "list", "max",
    "min", "range", "round", "set", "sum", "tuple", "zip",
}
SAFE_CONSTANTS = {"True", "False", "None"}
FORBIDDEN_NAMES = (set(dir(builtins)) - SAFE_NAMES - SAFE_CONSTANTS) | {
    "exec", "eval", "compile", "__import__", "open", "getattr", "setattr", "delattr",
    "hasattr", "globals", "locals", "vars", "type", "object", "input", "breakpoint",
    "dir", "id", "super", "classmethod", "staticmethod", "property", "__build_class__",
    "__builtins__", "__loader__", "__spec__", "memoryview", "exit", "quit", "help",
    "print", "repr", "ascii", "chr", "ord", "format", "isinstance", "issubclass", "callable",
}
_ALLOWED_NODE_TYPES = frozenset({
    ast.Module,
    # Statements (strict modeling subset; excludes Match*, With, Try*, Raise, ClassDef, Async*, Delete, Global, Nonlocal, Assert, TypeAlias)
    ast.FunctionDef, ast.Return, ast.Assign, ast.AnnAssign, ast.AugAssign,
    ast.For, ast.While, ast.If, ast.Import, ast.ImportFrom, ast.alias,
    ast.Expr, ast.Pass, ast.Break, ast.Continue,
    # Function parameters
    ast.arguments, ast.arg,
    # Expressions (excludes Lambda, GeneratorExp, Await, Yield*, NamedExpr, JoinedStr, FormattedValue)
    ast.BoolOp, ast.BinOp, ast.UnaryOp, ast.IfExp, ast.Dict, ast.Set,
    ast.ListComp, ast.SetComp, ast.DictComp, ast.comprehension,
    ast.Compare, ast.Call, ast.keyword, ast.Constant, ast.Attribute,
    ast.Subscript, ast.Slice, ast.Starred, ast.Name, ast.List, ast.Tuple,
    # Contexts (Load and Store only; Del is excluded)
    ast.Load, ast.Store,
    # Operators
    ast.And, ast.Or,
    ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow,
    ast.LShift, ast.RShift, ast.BitOr, ast.BitXor, ast.BitAnd,
    ast.Invert, ast.Not, ast.UAdd, ast.USub,
    ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.Is, ast.IsNot, ast.In, ast.NotIn,
})
_DUNDER_STR_RE = re.compile(r"__[A-Za-z0-9_]*__")
SAFE_ATTRIBUTES = {
    "Assembly", "Color", "Compound", "Location", "Plane", "Sketch", "Solid", "Vector", "Workplane",
    "add", "arc", "box", "cboreHole", "center", "chamfer", "circle", "clean", "close", "combine",
    "cone", "consolidate", "copyWorkplane", "cskHole", "cut", "cutBlind", "cutThruAll", "cylinder",
    "edge", "edges", "ellipse", "equals", "extrude", "face", "faces", "fillet", "finalize", "findSolid",
    "fuse", "get", "hole", "hLine", "hLineTo", "intersect", "items", "line", "lineTo", "loft",
    "makeBox", "makeCone", "makeCylinder", "makeSphere", "mirror", "mirrorX", "mirrorY", "move",
    "moveTo", "newObject", "offset2D", "placeSketch", "polarArray", "polygon", "polyline", "pushPoints",
    "radiusArc", "rarray", "rect", "revolve", "rotate", "sagittaArc", "section", "shell", "size",
    "slot", "slot2D", "solids", "sphere", "spline", "split", "sweep", "tag", "threePointArc",
    "toTuple", "transformed", "translate", "union", "vLine", "vLineTo", "val", "vals", "values",
    "vertices", "wires", "workplane", "workplaneFromTagged", "acos", "asin", "atan", "atan2",
    "ceil", "cos", "degrees", "e", "floor", "hypot", "pi", "radians", "sin", "sqrt", "tan", "tau",
}


def _iter_binding_names(target, protected_names):
    if target is None:
        return
    if isinstance(target, ast.Name):
        yield target.id
    elif isinstance(target, (ast.Tuple, ast.List)):
        for element in target.elts:
            yield from _iter_binding_names(element, protected_names)
    elif isinstance(target, ast.Starred):
        yield from _iter_binding_names(target.value, protected_names)
    elif isinstance(target, ast.Attribute):
        raise CadError(400, "unsafe_script", "Attribute mutation is outside the modeling subset.")
    elif isinstance(target, ast.Subscript):
        if isinstance(target.value, ast.Name) and target.value.id in protected_names:
            raise CadError(400, "unsafe_script", "Mutating protected names is outside the modeling subset.")
    else:
        raise CadError(400, "unsafe_script", "Unsupported assignment target in modeling subset.")


def _check_private_identifier(name, message):
    if not isinstance(name, str) or name.startswith("_") or "__" in name:
        raise CadError(400, "unsafe_script", message)


def check_script(source):
    if len(source.encode("utf-8")) > SCRIPT_LIMIT or encoded_size(source) > 16_000:
        raise CadError(413, "script_too_large", "The CadQuery script exceeds the source or JSON size limit.")
    try:
        tree = ast.parse(source)
        compile(tree, "<cadquery>", "exec")
    except (SyntaxError, RecursionError, ValueError) as exc:
        line = getattr(exc, "lineno", None)
        where = f" at line {line}" if line else ""
        raise CadError(400, "invalid_script", f"Invalid Python syntax{where}.") from exc

    allowed_calls = set(SAFE_NAMES)
    top_level_funcs = set()
    imported_names = set()
    top_level_nodes = set(tree.body)

    for node in ast.walk(tree):
        if type(node) not in _ALLOWED_NODE_TYPES:
            raise CadError(400, "unsafe_script", f"Python construct '{type(node).__name__}' is outside the modeling subset.")
        if getattr(node, "decorator_list", None) or getattr(node, "type_params", None):
            raise CadError(400, "unsafe_script", "Decorators and type parameters are outside the modeling subset.")
        if isinstance(node, ast.comprehension) and node.is_async:
            raise CadError(400, "unsafe_script", "Async comprehensions are outside the modeling subset.")
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name not in SAFE_MODULES:
                    raise CadError(400, "unsafe_script", "Only CadQuery and math imports are allowed.")
                bound = alias.asname or alias.name
                _check_private_identifier(bound, "Import aliases cannot shadow Python builtins or private names.")
                if bound in FORBIDDEN_NAMES or bound in SAFE_NAMES or bound in SAFE_CONSTANTS or bound in top_level_funcs:
                    raise CadError(400, "unsafe_script", "Import aliases cannot shadow Python builtins or protected names.")
                imported_names.add(bound)
        elif isinstance(node, ast.ImportFrom):
            if (node.level or node.module not in SAFE_MODULES
                    or any(alias.name not in SAFE_ATTRIBUTES for alias in node.names)):
                raise CadError(400, "unsafe_script", "Only recognized CadQuery and math imports are allowed.")
            for alias in node.names:
                bound = alias.asname or alias.name
                _check_private_identifier(bound, "Import aliases cannot shadow Python builtins or private names.")
                if bound in FORBIDDEN_NAMES or bound in SAFE_NAMES or bound in SAFE_CONSTANTS or bound in top_level_funcs:
                    raise CadError(400, "unsafe_script", "Import aliases cannot shadow Python builtins or protected names.")
                imported_names.add(bound)
                if node in top_level_nodes:
                    allowed_calls.add(bound)
        elif isinstance(node, ast.FunctionDef):
            if node not in top_level_nodes:
                raise CadError(400, "unsafe_script", "Only top-level helper functions are allowed in the modeling subset.")
            _check_private_identifier(node.name, "Function names cannot shadow Python builtins or private names.")
            if (node.name in FORBIDDEN_NAMES or node.name in SAFE_NAMES or node.name in SAFE_CONSTANTS
                    or node.name in top_level_funcs or node.name in allowed_calls or node.name in imported_names):
                raise CadError(400, "unsafe_script", "Function names cannot shadow Python builtins or protected names.")
            top_level_funcs.add(node.name)
            allowed_calls.add(node.name)

    protected_names = allowed_calls | top_level_funcs | imported_names | SAFE_CONSTANTS | FORBIDDEN_NAMES

    def reject_protected_binding(target):
        for bound_name in _iter_binding_names(target, protected_names):
            _check_private_identifier(bound_name, "Private names cannot be bound in the modeling subset.")
            if bound_name in protected_names:
                raise CadError(
                    400,
                    "unsafe_script",
                    f"Reassigning or shadowing protected name '{bound_name}' is outside the modeling subset.",
                )

    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                reject_protected_binding(target)
        elif isinstance(node, (ast.AnnAssign, ast.AugAssign, ast.For, ast.comprehension, ast.NamedExpr)):
            reject_protected_binding(node.target)
        elif isinstance(node, ast.With):
            for item in node.items:
                if item.optional_vars is not None:
                    reject_protected_binding(item.optional_vars)
        elif isinstance(node, ast.Delete):
            for target in node.targets:
                reject_protected_binding(target)
        elif isinstance(node, ast.arg):
            _check_private_identifier(node.arg, "Private or builtin parameter names are outside the modeling subset.")
            if node.arg in protected_names:
                raise CadError(400, "unsafe_script", "Parameter names cannot shadow Python builtins or protected names.")
        elif isinstance(node, ast.Attribute):
            if not isinstance(node.ctx, ast.Load):
                raise CadError(400, "unsafe_script", "Attribute mutation is outside the modeling subset.")
            if node.attr.startswith("_") or "__" in node.attr or node.attr not in SAFE_ATTRIBUTES:
                raise CadError(400, "unsafe_script", "Attribute access is limited to modeling and math operations.")
        elif isinstance(node, ast.Name):
            if node.id.startswith("_") or "__" in node.id or node.id in FORBIDDEN_NAMES:
                raise CadError(400, "unsafe_script", "Private or builtin Python names are outside the modeling subset.")
            if isinstance(node.ctx, (ast.Store, ast.Del)) and node.id in protected_names:
                raise CadError(
                    400,
                    "unsafe_script",
                    f"Reassigning or deleting protected name '{node.id}' is outside the modeling subset.",
                )
        elif isinstance(node, ast.Subscript):
            if isinstance(node.ctx, ast.Del):
                raise CadError(400, "unsafe_script", "Subscript deletion is outside the modeling subset.")
            for sub in ast.walk(node.slice):
                if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                    if sub.value.startswith("_") or "__" in sub.value:
                        raise CadError(400, "unsafe_script", "Private subscript access is outside the modeling subset.")
        elif isinstance(node, ast.Call):
            target = node.func
            if not ((isinstance(target, ast.Attribute) and isinstance(target.ctx, ast.Load)) or
                    (isinstance(target, ast.Name) and target.id in allowed_calls and target.id not in FORBIDDEN_NAMES)):
                raise CadError(400, "unsafe_script", "Calls are limited to recognized modeling operations.")
            for kw in node.keywords:
                if kw.arg is not None and (kw.arg.startswith("_") or "__" in kw.arg or kw.arg in FORBIDDEN_NAMES):
                    raise CadError(400, "unsafe_script", "Private or builtin keyword arguments are outside the modeling subset.")
        elif isinstance(node, ast.Constant):
            if not isinstance(node.value, (int, float, str, bool, type(None))):
                raise CadError(400, "unsafe_script", "Unsupported literal type in modeling subset.")
            if isinstance(node.value, str):
                if re.search(r"(?i)(?:[a-z]:[/\\]|https?://|file://)", node.value):
                    raise CadError(400, "unsafe_script", "Drive paths and URLs are outside the modeling subset.")
                if _DUNDER_STR_RE.search(node.value):
                    raise CadError(400, "unsafe_script", "Dunder identifiers are outside the modeling subset.")


def script_save(args, context):
    source = args["script"]
    check_script(source)
    with storage.database(part_path(context), write=True) as connection:
        part = storage.get(connection, part_id(args))
        check_revision(part, args)
        if args["expected_sha256"] != part["script_sha256"]:
            raise CadError(409, "sha256_conflict", "Reload the script before saving it.",
                           current_sha256=part["script_sha256"], current_revision=part["revision"])
        if source != part["script"]:
            part.update(script=source, script_sha256=sha256(source), revision=part["revision"] + 1)
            storage.update(connection, part)
        result = part_result(part)
    return dict(result, script_sha256=part["script_sha256"])


def mesh_evaluate(args, context):
    backend = args.get("backend", "stdlib")
    if backend == "auto":
        backend = "stdlib"
    base_dir = None
    if backend != "stdlib":
        if context.get("read_only") is True:
            raise CadError(403, "read_only", "Use the stdlib backend for read-only mesh evaluation.")
        base_dir = data_root(context)
        if not backend_status(base_dir)[backend]:
            raise CadError(503, "backend_unavailable", f"The optional {backend} backend is unavailable.")
    part = load_part(args, context)
    try:
        if backend == "stdlib":
            geometry = mesh.tessellate(part["template"], part["params"])
        else:
            host_spec = None
            try:
                host_spec = find_spec(backend)
            except (ImportError, ValueError):
                host_spec = None
            if host_spec is not None:
                evaluator = {"cadquery": mesh.cadquery_mesh, "manifold3d": mesh.manifold_mesh}[backend]
                geometry = evaluator(part["template"], part["params"])
            else:
                with backends.backend_busy_lock(base_dir, "cadquery", "mesh_evaluate"):
                    venv_python = backends.resolve_cadquery_python(base_dir)
                    env, tmp_root, _ = backends.isolated_env(base_dir)
                    geometry = exports.run_venv_mesh_evaluate(
                        backend, part["template"], part["params"], venv_python, env, tmp_root, SRC_ROOT
                    )
        if not geometry.faces:
            raise ValueError("Empty mesh")
    except CadError:
        raise
    except Exception as exc:
        raise CadError(422, "mesh_failed", f"{backend} could not tessellate the part.") from exc

    stats = mesh.stats(geometry)
    summary = dict(stats, backend=backend)
    result = dict(summary, mesh_stats=stats, part_id=part["part_id"], revision=part["revision"])
    result["mesh"] = dict(summary, vertices=geometry.vertices, faces=geometry.faces)
    if encoded_size(dict(result, ok=True)) >= RESPONSE_LIMIT:
        result["mesh"] = dict(summary, vertices=[], faces=[])
        result["geometry_omitted"] = True
    return result


def printability_check(args, context):
    part = load_part(args, context)
    template, params = part["template"], part["params"]
    stats = mesh.stats(mesh.tessellate(template, params))
    bed = args.get("bed_mm", [220, 220, 250])
    if len(bed) != 3 or any(type(v) not in (int, float) or not 0.01 <= v <= 10_000 for v in bed):
        raise ValueError("bed_mm must contain three positive dimensions in millimeters.")
    required_wall = args.get("min_wall_mm", 1.2)
    wall = round(mesh.min_wall(template, params), 6)
    fits = all(value <= limit for value, limit in zip(stats["bounding_box_mm"]["size"], bed))
    overhang = stats["overhang_face_count"] > 0
    checks = dict(watertight=stats["watertight"], bed_fit=fits, wall_thickness=wall >= required_wall)
    grams = stats["volume_cm3"] * args.get("density_g_cm3", 1.24)
    warnings = [message for flag, message in (
        (not checks["wall_thickness"], "Some features are below the minimum wall thickness."),
        (not fits, "The part exceeds the printer bed in its modeled orientation."),
        (not stats["watertight"], "The mesh has open or inconsistently oriented edges."),
        (overhang, "Downward-facing surfaces above the base may require support."),
    ) if flag]
    return dict(
        stats, part_id=part["part_id"], revision=part["revision"], printable=all(checks.values()),
        checks=checks, bed_mm=bed, fits_bed=fits, min_wall_mm=wall,
        min_wall_thickness_mm=wall, required_min_wall_mm=required_wall, overhang_risk=overhang,
        estimated_pla_grams=round(grams, 4),
        estimated_pla_cost=round(grams * args.get("cost_per_kg", 25.0) / 1000, 4),
        warnings=warnings,
    )


def export_mesh(args, context):
    path_to_db = storage.database_path(part_path(context))
    part = load_part(args, context)
    check_revision(part, args)
    format_name = args.get("format", "stl")
    if format_name == "stl":
        format_name = "stl_binary" if args.get("binary", True) else "stl_ascii"
    encoders = {
        "stl_binary": (".stl", exports.encode_stl_binary),
        "stl_ascii": (".stl", exports.encode_stl_ascii),
        "obj": (".obj", exports.encode_obj),
    }
    if format_name == "step":
        suffix = ".step"
        base_dir = data_root(context)
        if backend_status()["cadquery"]:
            _, tmp_root, _ = backends.isolated_env(base_dir)
            data = exports.encode_step(part, tmp_root=tmp_root)
        else:
            with backends.backend_busy_lock(base_dir, "cadquery", "export"):
                try:
                    python = backends.resolve_cadquery_python(base_dir)
                except CadError as exc:
                    if exc.code == "backend_unavailable":
                        exc.details["hint"] = str(exc)
                    raise
                env, tmp_root, _ = backends.isolated_env(base_dir)
                data = exports.encode_step(part, python, env, tmp_root)
    else:
        suffix, encode = encoders[format_name]
        data = encode(mesh.tessellate(part["template"], part["params"]))
    path, root = exports.destination(args.get("output_dir"), args.get("filename", part["part_id"]),
                                     suffix, path_to_db.parent, context.get("workspace_root"))
    receipt = exports.write_export(path, root, data, create_root=root == path_to_db.parent)
    if format_name == "step":
        receipt["backend"] = "cadquery"
    return dict(receipt, part_id=part["part_id"], revision=part["revision"], format=format_name,
                units="mm")


def openscad_plan(args, context):
    part = load_part(args, context)
    check_revision(part, args)
    return exports.openscad_plan(part, args, part_path(context).parent, context.get("workspace_root"))


def backend_install_tool(args, context):
    return backends.backend_install(args, data_root(context))


def backend_remove_tool(args, context):
    return backends.backend_remove(args, data_root(context))


def openscad_render_tool(args, context):
    base_dir = data_root(context)
    part = load_part(args, context)
    check_revision(part, args)
    with backends.backend_busy_lock(base_dir, "openscad", "render"):
        openscad_bin = backends.resolve_openscad_binary(base_dir)
        env, tmp_root, _ = backends.isolated_env(base_dir)
        return exports.openscad_render(
            part, args, base_dir, context.get("workspace_root"), openscad_bin, env, tmp_root
        )


def cadquery_execute_tool(args, context):
    base_dir = data_root(context)
    part = load_part(args, context)
    check_revision(part, args)
    check_script(part["script"])
    with backends.backend_busy_lock(base_dir, "cadquery", "execute"):
        venv_python = backends.resolve_cadquery_python(base_dir)
        env, tmp_root, _ = backends.isolated_env(base_dir)
        return exports.cadquery_execute(
            part, args, base_dir, context.get("workspace_root"), venv_python, env, tmp_root
        )


def preflight(args, context):
    base_dir = data_root(context)
    engines = backends.detect_all_engines(base_dir, allow_repair=not bool(context.get("read_only")))
    result = dict(backends=backend_status(base_dir, engines=engines), engines=engines,
                  units="mm", ready=True, warnings=[])
    if "part_id" in args:
        part = load_part(args, context)
        stats = mesh.stats(mesh.tessellate(part["template"], part["params"]))
        result.update(part_id=part["part_id"], revision=part["revision"], mesh_stats=stats,
                      ready=stats["watertight"] and stats["volume_cm3"] > 0)
    return result


def runtime_status(args, context):
    path = storage.database_path(part_path(context))
    base_dir = backends.validate_data_dir(path.parent)
    engines = backends.detect_all_engines(base_dir, allow_repair=not bool(context.get("read_only")))
    with storage.database(path) as connection:
        initialized = connection is not None
        health = connection.execute("PRAGMA quick_check(1)").fetchone()[0] if initialized else "ok"
    return dict(version=VERSION, units="mm", db_path=str(path), db_health=health,
                db_initialized=initialized, runtime_root=str(base_dir / "runtime"),
                backends=backend_status(base_dir, engines=engines), engines=engines,
                openscad=dict(repository="openscad/openscad", license=exports.OPENSCAD_LICENSE,
                              opt_in_required=True))


def bom_estimate(args, context):
    has_part = "part_id" in args
    has_asm = "assembly_part_ids" in args
    has_tpl = "template" in args
    has_custom = ("bounding_box_mm" in args) or ("solid_volume_cm3" in args)
    selected_sources = sum(int(flag) for flag in (has_part, has_asm, has_tpl, has_custom))
    if selected_sources > 1:
        raise ValueError("Provide at most one geometry source: part_id, assembly_part_ids, template, or custom dimensions.")

    material = args.get("material", "PLA")
    layer_height_mm = float(args.get("layer_height_mm", 0.20))
    infill_percent = float(args.get("infill_percent", 20.0))
    wall_loops = int(args.get("wall_loops", 3))
    quantity = int(args.get("quantity", 1))
    cost_per_kg_usd = args.get("cost_per_kg_usd")
    fastener_sizes = args.get("fastener_sizes")

    part_meta = {}
    items = []
    if has_asm:
        raw_ids = args["assembly_part_ids"]
        if not raw_ids:
            raise ValueError("assembly_part_ids must contain at least one part_id.")
        for pid in raw_ids:
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", pid):
                raise ValueError("Invalid part ID in assembly_part_ids.")
        total_solid = 0.0
        total_area = 0.0
        total_x = max_y = max_z = 0.0
        with storage.database(part_path(context)) as connection:
            for pid in raw_ids:
                part = storage.get(connection, pid)
                geom = mesh.tessellate(part["template"], part["params"])
                st = mesh.stats(geom)
                area = bom.mesh_surface_area_cm2(geom)
                sx, sy, sz = st["bounding_box_mm"]["size"]
                total_solid += st["volume_cm3"]
                total_area += area
                # No transforms are supplied. Lay parts side by side along X.
                total_x += sx
                max_y = max(max_y, sy)
                max_z = max(max_z, sz)
                items.append(
                    {
                        "part_id": part["part_id"],
                        "name": part["name"],
                        "template": part["template"],
                        "revision": part["revision"],
                        "bounding_box_mm": [round(sx, 4), round(sy, 4), round(sz, 4)],
                        "solid_volume_cm3": round(st["volume_cm3"], 4),
                        "surface_area_cm2": area,
                    }
                )
        bbox = (total_x, max_y, max_z)
        solid_cm3 = total_solid
        area_cm2 = total_area
        source_label = f"assembly:{len(raw_ids)}_parts"
    elif has_part:
        part = load_part(args, context)
        geom = mesh.tessellate(part["template"], part["params"])
        st = mesh.stats(geom)
        area = bom.mesh_surface_area_cm2(geom)
        sx, sy, sz = st["bounding_box_mm"]["size"]
        bbox = (sx, sy, sz)
        solid_cm3 = st["volume_cm3"]
        area_cm2 = area
        source_label = f"part:{part['template']}"
        part_meta = {"part_id": part["part_id"], "revision": part["revision"]}
        items.append(
            {
                "part_id": part["part_id"],
                "name": part["name"],
                "template": part["template"],
                "revision": part["revision"],
                "bounding_box_mm": [round(sx, 4), round(sy, 4), round(sz, 4)],
                "solid_volume_cm3": round(solid_cm3, 4),
                "surface_area_cm2": area,
            }
        )
    elif has_tpl:
        tpl = args["template"]
        params = mesh.TEMPLATES[tpl]
        geom = mesh.tessellate(tpl, params)
        st = mesh.stats(geom)
        area = bom.mesh_surface_area_cm2(geom)
        bbox = tuple(st["bounding_box_mm"]["size"])
        solid_cm3 = st["volume_cm3"]
        area_cm2 = area
        source_label = f"template:{tpl}"
    elif has_custom:
        if "bounding_box_mm" in args:
            raw_bbox = args["bounding_box_mm"]
            if len(raw_bbox) != 3 or any(type(v) not in (int, float) or not 0.1 <= v <= 10_000 for v in raw_bbox):
                raise ValueError("bounding_box_mm must contain three dimensions (0.1..10000 mm).")
            bbox = (float(raw_bbox[0]), float(raw_bbox[1]), float(raw_bbox[2]))
            bbox_vol = (bbox[0] * bbox[1] * bbox[2]) / 1000.0
            solid_cm3 = float(args["solid_volume_cm3"]) if "solid_volume_cm3" in args else bbox_vol * 0.35
            if solid_cm3 > bbox_vol * (1 + 1e-12):
                raise ValueError("Solid volume exceeds the bounding box.")
            bbox_area_cm2 = 2.0 * (bbox[0] * bbox[1] + bbox[1] * bbox[2] + bbox[2] * bbox[0]) / 100.0
            ratio = max(0.05, min(1.0, solid_cm3 / bbox_vol))
            area_cm2 = bbox_area_cm2 * (ratio ** (2.0 / 3.0))
        else:
            solid_cm3 = float(args["solid_volume_cm3"])
            side_mm = (solid_cm3 * 1000.0) ** (1.0 / 3.0)
            bbox = (side_mm, side_mm, side_mm)
            area_cm2 = 6.0 * ((side_mm / 10.0) ** 2)
        source_label = "custom_dimensions"
    else:
        tpl = "planetary_flange"
        geom = mesh.tessellate(tpl, mesh.TEMPLATES[tpl])
        st = mesh.stats(geom)
        area = bom.mesh_surface_area_cm2(geom)
        bbox = tuple(st["bounding_box_mm"]["size"])
        solid_cm3 = st["volume_cm3"]
        area_cm2 = area
        source_label = f"reference:{tpl}"

    report = bom.estimate_bom(
        source=source_label,
        bounding_box_mm=bbox,
        solid_volume_cm3=solid_cm3,
        surface_area_cm2=area_cm2,
        material=material,
        layer_height_mm=layer_height_mm,
        infill_percent=infill_percent,
        wall_loops=wall_loops,
        quantity=quantity,
        cost_per_kg_usd=cost_per_kg_usd,
        fastener_sizes=fastener_sizes,
        items=items,
    )
    return {**part_meta, **report}


TOOLS = {
    "part_list": part_list, "part_create": part_create, "part_get": part_get,
    "param_update": param_update, "script_save": script_save, "mesh_evaluate": mesh_evaluate,
    "printability_check": printability_check, "bom_estimate": bom_estimate,
    "export_mesh": export_mesh, "openscad_plan": openscad_plan,
    "openscad_render": openscad_render_tool, "cadquery_execute": cadquery_execute_tool,
    "backend_install": backend_install_tool, "backend_remove": backend_remove_tool,
    "preflight": preflight, "runtime_status": runtime_status,
}


def check_arguments(arguments, schema):
    types = {"string": (str,), "integer": (int,), "object": (dict,), "array": (list,),
             "boolean": (bool,), "number": (int, float)}
    schema_type = schema["type"]
    if type(arguments) not in types[schema_type]:
        raise ValueError(f"Expected a JSON {schema_type}.")
    if "enum" in schema and arguments not in schema["enum"]:
        raise ValueError("Unsupported option.")
    if schema_type in ("number", "integer"):
        if not schema.get("minimum", -10_000) <= arguments <= schema.get("maximum", 10_000):
            raise ValueError("Numeric argument is outside the supported range.")
    elif schema_type == "object":
        properties = schema["properties"]
        if set(arguments) - properties.keys() or set(schema.get("required", [])) - arguments.keys():
            raise ValueError("Unexpected or missing argument fields.")
        for key, value in arguments.items():
            check_arguments(value, properties[key])
    elif schema_type == "array":
        if len(arguments) > 16:
            raise ValueError("Array argument exceeds supported length.")
        for value in arguments:
            check_arguments(value, schema["items"])


def failure(status, code, message, **details):
    return dict(ok=False, status=status, error=dict(code=code, message=message, status=status, **details))


def invoke(tool: str, arguments: dict, context: dict | None = None) -> dict:
    try:
        if not isinstance(tool, str) or tool not in TOOLS:
            raise CadError(404, "unknown_tool", "The requested CAD tool does not exist.")
        if context is not None and not isinstance(context, dict):
            raise ValueError("Context must be an object.")
        context = {} if context is None else context
        if context.get("read_only") is True and tool in WRITE_TOOLS:
            raise CadError(403, "read_only", "This tool requires write access.")
        check_arguments(arguments, TOOL_INPUTS[tool])
        result = dict(ok=True, **TOOLS[tool](arguments, context))
        if tool in WRITE_TOOLS:
            _bump_host_state(context)
        if encoded_size(result) >= RESPONSE_LIMIT:
            raise CadError(413, "response_too_large", "The response exceeds the JSON size budget.")
        return result
    except CadError as exc:
        return failure(exc.status, exc.code, str(exc), **exc.details)
    except UnicodeError:
        return failure(400, "invalid_encoding", "Input text must be valid UTF-8.")
    except ValueError as exc:
        return failure(400, "invalid_arguments", str(exc)[:200])
    except sqlite3.OperationalError as exc:
        if (getattr(exc, "sqlite_errorcode", 0) & 255) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            return failure(503, "database_busy", "The CAD database is busy. Retry the request.")
        return failure(500, "database_error", "The CAD database could not complete the request.")
    except sqlite3.DatabaseError:
        return failure(500, "database_error", "The CAD database could not complete the request.")
    except (OSError, RuntimeError):
        return failure(500, "local_io_error", "The local CAD operation could not be completed.")
