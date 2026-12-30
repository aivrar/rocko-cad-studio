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

import backends
import exports
import mesh
import storage
from storage import CadError


VERSION = "0.3.1"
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
_DISALLOWED_NODES = tuple(
    node_cls for node_cls in (
        ast.ClassDef, ast.AsyncFunctionDef, ast.Await, ast.AsyncFor, ast.AsyncWith,
        ast.Lambda, ast.Yield, ast.YieldFrom, ast.Global, ast.Nonlocal,
        ast.Delete, ast.With, ast.Try, getattr(ast, "TryStar", None), ast.Raise,
    ) if node_cls is not None
)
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
    top_level_nodes = set(tree.body)

    for node in ast.walk(tree):
        if isinstance(node, _DISALLOWED_NODES):
            raise CadError(400, "unsafe_script", f"Python construct '{type(node).__name__}' is outside the modeling subset.")
        if getattr(node, "decorator_list", None):
            raise CadError(400, "unsafe_script", "Decorators are outside the modeling subset.")
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name not in SAFE_MODULES:
                    raise CadError(400, "unsafe_script", "Only CadQuery and math imports are allowed.")
                bound = alias.asname or alias.name
                if bound.startswith("_") or bound in FORBIDDEN_NAMES or bound in SAFE_NAMES:
                    raise CadError(400, "unsafe_script", "Import aliases cannot shadow Python builtins or private names.")
        elif isinstance(node, ast.ImportFrom):
            if (node.level or node.module not in SAFE_MODULES
                    or any(alias.name not in SAFE_ATTRIBUTES for alias in node.names)):
                raise CadError(400, "unsafe_script", "Only recognized CadQuery and math imports are allowed.")
            for alias in node.names:
                bound = alias.asname or alias.name
                if bound.startswith("_") or bound in FORBIDDEN_NAMES or bound in SAFE_NAMES:
                    raise CadError(400, "unsafe_script", "Import aliases cannot shadow Python builtins or private names.")
                if node in top_level_nodes:
                    allowed_calls.add(bound)
        elif isinstance(node, ast.FunctionDef):
            if node.name.startswith("_") or node.name in FORBIDDEN_NAMES or node.name in SAFE_NAMES:
                raise CadError(400, "unsafe_script", "Function names cannot shadow Python builtins or private names.")
            if node in top_level_nodes:
                allowed_calls.add(node.name)
        elif isinstance(node, ast.arg):
            if node.arg.startswith("_") or node.arg in FORBIDDEN_NAMES:
                raise CadError(400, "unsafe_script", "Private or builtin parameter names are outside the modeling subset.")

    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            if node.attr.startswith("_") or node.attr not in SAFE_ATTRIBUTES:
                raise CadError(400, "unsafe_script", "Attribute access is limited to modeling and math operations.")
        elif isinstance(node, ast.Name):
            if node.id.startswith("_") or node.id in FORBIDDEN_NAMES:
                raise CadError(400, "unsafe_script", "Private or builtin Python names are outside the modeling subset.")
        elif isinstance(node, ast.Subscript):
            if isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str) and node.slice.value.startswith("_"):
                raise CadError(400, "unsafe_script", "Private subscript access is outside the modeling subset.")
        elif isinstance(node, ast.Call):
            target = node.func
            if not (isinstance(target, ast.Attribute) or
                    (isinstance(target, ast.Name) and target.id in allowed_calls and target.id not in FORBIDDEN_NAMES)):
                raise CadError(400, "unsafe_script", "Calls are limited to recognized modeling operations.")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if re.search(r"(?i)(?:[a-z]:[/\\]|https?://|file://)", node.value):
                raise CadError(400, "unsafe_script", "Drive paths and URLs are outside the modeling subset.")
            if re.fullmatch(r"__[A-Za-z0-9_]+__", node.value):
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
        if backend_status()["cadquery"]:
            data = exports.encode_step(part)
        else:
            base_dir = data_root(context)
            try:
                python = backends.resolve_cadquery_python(base_dir)
            except CadError as exc:
                if exc.code == "backend_unavailable":
                    exc.details["hint"] = str(exc)
                raise
            with backends.backend_busy_lock(base_dir, "cadquery", "export"):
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
    openscad_bin = backends.resolve_openscad_binary(base_dir)
    env, _, _ = backends.isolated_env(base_dir)
    with backends.backend_busy_lock(base_dir, "openscad", "render"):
        return exports.openscad_render(part, args, base_dir, context.get("workspace_root"), openscad_bin, env)


def cadquery_execute_tool(args, context):
    base_dir = data_root(context)
    part = load_part(args, context)
    check_revision(part, args)
    check_script(part["script"])
    venv_python = backends.resolve_cadquery_python(base_dir)
    env, tmp_root, _ = backends.isolated_env(base_dir)
    with backends.backend_busy_lock(base_dir, "cadquery", "execute"):
        return exports.cadquery_execute(part, args, base_dir, context.get("workspace_root"), venv_python, env, tmp_root)


def preflight(args, context):
    base_dir = data_root(context)
    engines = backends.detect_all_engines(base_dir)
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
    engines = backends.detect_all_engines(base_dir)
    with storage.database(path) as connection:
        initialized = connection is not None
        health = connection.execute("PRAGMA quick_check(1)").fetchone()[0] if initialized else "ok"
    return dict(version=VERSION, units="mm", db_path=str(path), db_health=health,
                db_initialized=initialized, runtime_root=str(base_dir / "runtime"),
                backends=backend_status(base_dir, engines=engines), engines=engines,
                openscad=dict(repository="openscad/openscad", license=exports.OPENSCAD_LICENSE,
                              opt_in_required=True))


TOOLS = {
    "part_list": part_list, "part_create": part_create, "part_get": part_get,
    "param_update": param_update, "script_save": script_save, "mesh_evaluate": mesh_evaluate,
    "printability_check": printability_check, "export_mesh": export_mesh,
    "openscad_plan": openscad_plan, "openscad_render": openscad_render_tool,
    "cadquery_execute": cadquery_execute_tool, "backend_install": backend_install_tool,
    "backend_remove": backend_remove_tool, "preflight": preflight, "runtime_status": runtime_status,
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
