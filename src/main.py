"""Tier 2 tool entrypoint for Rocko CAD Studio."""

import ast
import builtins
import hashlib
from importlib.util import find_spec
import json
import math
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
from uuid import uuid4

# The host can load this entrypoint directly from its file.
SRC_ROOT = Path(__file__).resolve().parent
APP_ROOT = SRC_ROOT.parent
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

import assemblies  # noqa: E402
import backends  # noqa: E402
import bom  # noqa: E402
import constraints  # noqa: E402
import drawings  # noqa: E402
import exports  # noqa: E402
import features  # noqa: E402
import gcode  # noqa: E402
import mesh  # noqa: E402
from rocko_core import artifacts, budget, packs, safe_fs  # noqa: E402
import sketch  # noqa: E402
import slicers  # noqa: E402
import storage  # noqa: E402
from storage import CadError  # noqa: E402


VERSION = "0.5.0"
DB_PATH = APP_ROOT / "data" / storage.DB_NAME
RESPONSE_LIMIT = budget.DEFAULT_MAX_STDOUT_BYTES
SCRIPT_LIMIT = 8_192
ALWAYS_WRITE_TOOLS = {
    "part_create", "param_update", "script_save", "export_mesh", "openscad_plan",
    "openscad_render", "cadquery_execute", "backend_install", "backend_remove",
    "drawing_export", "slice_execute",
}
WRITE_TOOLS = ALWAYS_WRITE_TOOLS | {"sketch_manage", "feature_edit", "assembly_manage"}
_READ_ONLY_ACTIONS = {
    "sketch_manage": frozenset({"get", "list"}),
    "feature_edit": frozenset({"get"}),
    "assembly_manage": frozenset({"get", "list", "check_interference"}),
}


def _is_mutating_call(tool, arguments):
    """Action-aware mutability classification (M03)."""
    if tool in ALWAYS_WRITE_TOOLS:
        return True
    if tool == "bom_estimate":
        return bool(isinstance(arguments, dict) and arguments.get("export_csv"))
    ro_actions = _READ_ONLY_ACTIONS.get(tool)
    if ro_actions is not None:
        action = arguments.get("action") if isinstance(arguments, dict) else None
        return action not in ro_actions
    return False
OPTIONAL_ENGINES = ("cadquery", "manifold3d", "trimesh")
TEMPLATE_NAMES = {
    "planetary_flange": "CNC Flanged Servo Gearbox Housing",
    "enclosure": "Enclosure", "l_bracket": "L-Bracket",
    "mounting_plate": "Mounting Plate", "spacer_ring": "Spacer Ring",
}
MANIFEST_PATH = APP_ROOT / "rocko-app.json"
TOOL_INPUTS = {tool["name"]: tool["input_schema"]
               for tool in json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))["tools"]}


def encoded_size(value):
    return budget.worst_case_json_bytes(value)


def sha256(script):
    return hashlib.sha256(script.encode("utf-8")).hexdigest()


def data_root(context):
    return backends.validate_data_dir(part_path(context).parent)


def _bump_host_state(context):
    """Best-effort host watermark bump so Agent Rocko dispatches host.state.changed (M02)."""
    try:
        fallback_dir = part_path(context).parent
        storage.bump_host_state(context, fallback_data_dir=fallback_dir)
        return None
    except (sqlite3.Error, OSError, CadError) as exc:
        return f"Host state sync skipped: {type(exc).__name__}: {str(exc)[:140]}"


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


def part_id(args, key="part_id"):
    if not isinstance(args, dict) or key not in args or not isinstance(args[key], str):
        raise ValueError(f"Missing required field '{key}'.")
    value = args[key]
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value):
        raise ValueError(f"Invalid {key}.")
    return value


def load_part(args, context):
    with storage.database(part_path(context)) as connection:
        return storage.get(connection, part_id(args))


def _make_sketch_lookup(conn):
    def _lookup(sid):
        if conn is None:
            return None
        try:
            return storage.get_sketch(conn, sid)
        except CadError as exc:
            if exc.code == "sketch_not_found":
                return None
            raise

    return _lookup


def _resolve_part_geometry_with_conn(conn, part, *, ignore_feature_tree=False, allow_empty=False):
    """Authoritative geometry evaluator: preserves empty rolled-back/suppressed meshes (C03)."""
    if not ignore_feature_tree and conn is not None:
        tree = storage.get_feature_tree(conn, part["part_id"])
        if tree is not None:
            geom, _summary, _script = features.regenerate_part_geometry(
                part, tree, sketch_lookup=_make_sketch_lookup(conn)
            )
            if not geom.faces and not allow_empty:
                raise CadError(
                    422,
                    "empty_mesh",
                    "Part feature tree evaluates to empty geometry (all features suppressed or rolled back).",
                )
            return geom
    return mesh.tessellate(part["template"], part["params"])


def _resolve_part_geometry(part, context, *, ignore_feature_tree=False, allow_empty=False):
    with storage.database(part_path(context)) as connection:
        return _resolve_part_geometry_with_conn(
            connection, part, ignore_feature_tree=ignore_feature_tree, allow_empty=allow_empty
        )


def _require_template_only_feature_state(part, context, *, operation_label):
    """Reject template-only export/eval backends when custom features are active (H01, C03)."""
    with storage.database(part_path(context)) as connection:
        tree = storage.get_feature_tree(connection, part["part_id"])
        if tree is None or not features.has_custom_active_state(tree):
            return
        geom, _summary, _script = features.regenerate_part_geometry(
            part, tree, sketch_lookup=_make_sketch_lookup(connection)
        )
        if not geom.faces:
            raise CadError(
                422,
                "empty_mesh",
                "Part feature tree evaluates to empty geometry (all features suppressed or rolled back).",
            )
    raise CadError(
        422,
        "unsupported_feature_export",
        f"{operation_label} only supports unmodified template geometry; this part has custom active parametric features. "
        "Use stdlib STL/OBJ/3MF export or cadquery_execute with a regenerated script instead.",
    )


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


def check_revision(record, args):
    if "expected_revision" in args and args["expected_revision"] != record["revision"]:
        raise CadError(409, "revision_conflict", "Reload before updating.",
                       current_revision=record["revision"])


def _make_artifact_receipt(file_path, root, *, kind, revision, parent_ids=None):
    return artifacts.build_artifact_receipt(
        Path(file_path),
        app_root=Path(root),
        producer="rocko-cad-studio",
        kind=kind,
        revision=revision,
        license_id="user-provided",
        parent_ids=parent_ids or [],
    )


def _store_artifact_best_effort(context, receipt):
    try:
        with storage.database(part_path(context), write=True) as connection:
            storage.record_artifact(connection, receipt)
        return None
    except (sqlite3.Error, OSError, CadError) as exc:
        return f"Artifact catalog persistence skipped: {type(exc).__name__}: {str(exc)[:120]}"


def part_list(args, context):
    after, limit = args.get("after", ""), args.get("limit", 40)
    if after and not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", after):
        raise ValueError("Invalid list cursor.")
    with storage.database(part_path(context)) as connection:
        parts, more = storage.list_parts(connection, after, limit)
    templates = [dict(id=key, template=key, name=TEMPLATE_NAMES[key], params=params,
                      parameters=params) for key, params in mesh.TEMPLATES.items()]
    page = []
    remaining = RESPONSE_LIMIT - encoded_size(templates) - 1024
    for part in parts:
        item_size = encoded_size(part) + 4
        if page and remaining - item_size < 0:
            more = True
            break
        remaining -= item_size
        page.append(part)
    result = dict(parts=page, templates=templates, has_more=more)
    if more and page:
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
    part = load_part(args, context)
    res = part_result(part)
    with storage.database(part_path(context)) as connection:
        ftree = storage.get_feature_tree(connection, part["part_id"])
        if ftree is not None:
            _geom, summary, _script = features.regenerate_part_geometry(
                part, ftree, sketch_lookup=_make_sketch_lookup(connection)
            )
            res["part"]["parametric_features"] = summary["feature_states"]
            if ftree["rollback_index"] is not None:
                res["part"]["rollback_index"] = ftree["rollback_index"]
            res["part"]["mesh_stats"] = summary["mesh_stats"]
    return res


def param_update(args, context):
    changes = param_arguments(args)
    if not changes:
        raise ValueError("Supply at least one updated parameter.")
    regenerated_tree = False
    with storage.database(part_path(context), write=True) as connection:
        part = storage.get(connection, part_id(args))
        check_revision(part, args)
        template, previous = part["template"], part["params"]
        part["params"] = mesh.parameters(template, changes, previous)
        if part["script"] == mesh.starter_script(template, previous):
            part["script"] = mesh.starter_script(template, part["params"])
            part["script_sha256"] = sha256(part["script"])
        part["revision"] += 1
        storage.update(connection, part)
        ftree = storage.get_feature_tree(connection, part["part_id"])
        if ftree is not None:
            for f in ftree["features"]:
                if f.get("type") == "base_template":
                    f["params"] = dict(part["params"])
            ftree["revision"] = part["revision"]
            ftree["updated_at"] = storage.now_iso()
            storage.save_feature_tree(connection, ftree)
            regenerated_tree = True
        result = part_result(part)
        if regenerated_tree and ftree is not None:
            _geom, summary, _script = features.regenerate_part_geometry(
                part, ftree, sketch_lookup=_make_sketch_lookup(connection)
            )
            result["feature_tree_regenerated"] = True
            result["part"]["parametric_features"] = summary["feature_states"]
            result["part"]["mesh_stats"] = summary["mesh_stats"]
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
    ast.FunctionDef, ast.Return, ast.Assign, ast.AnnAssign, ast.AugAssign,
    ast.For, ast.While, ast.If, ast.Import, ast.ImportFrom, ast.alias,
    ast.Expr, ast.Pass, ast.Break, ast.Continue,
    ast.arguments, ast.arg,
    ast.BoolOp, ast.BinOp, ast.UnaryOp, ast.IfExp, ast.Dict, ast.Set,
    ast.ListComp, ast.SetComp, ast.DictComp, ast.comprehension,
    ast.Compare, ast.Call, ast.keyword, ast.Constant, ast.Attribute,
    ast.Subscript, ast.Slice, ast.Starred, ast.Name, ast.List, ast.Tuple,
    ast.Load, ast.Store,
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
            geometry = _resolve_part_geometry(
                part, context, ignore_feature_tree=bool(args.get("ignore_feature_tree", False))
            )
        else:
            if not args.get("ignore_feature_tree", False):
                _require_template_only_feature_state(part, context, operation_label=f"mesh_evaluate(backend='{backend}')")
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
            raise CadError(422, "empty_mesh", "Evaluated mesh has zero faces.")
    except CadError:
        raise
    except Exception as exc:
        raise CadError(422, "mesh_failed", f"{backend} could not tessellate the part.") from exc

    stats = mesh.stats(geometry)
    summary = dict(stats, backend=backend)
    result = dict(
        vertex_count=stats["vertex_count"],
        face_count=stats["face_count"],
        triangle_count=stats["triangle_count"],
        bounding_box_mm=stats["bounding_box_mm"],
        bounds_mm=stats["bounds_mm"],
        volume_mm3=stats["volume_mm3"],
        volume_cm3=stats["volume_cm3"],
        watertight=stats["watertight"],
        overhang_face_count=stats["overhang_face_count"],
        backend=backend,
        mesh_stats=stats,
        part_id=part["part_id"],
        revision=part["revision"],
    )
    if "section_z_mm" in args:
        result["section"] = mesh.section_slice(geometry, args["section_z_mm"])
    result["mesh"] = dict(summary, vertices=geometry.vertices, faces=geometry.faces)
    if encoded_size(dict(result, ok=True)) >= RESPONSE_LIMIT:
        result["mesh"] = dict(summary, vertices=[], faces=[])
        result["geometry_omitted"] = True
    return result


def printability_check(args, context):
    part = load_part(args, context)
    template, params = part["template"], part["params"]
    overhang_angle_deg = float(args.get("overhang_angle_deg", 45.0))
    nozzle_dia = float(args.get("nozzle_diameter_mm", 0.4))
    with storage.database(part_path(context)) as connection:
        geometry = _resolve_part_geometry_with_conn(connection, part)
        ftree = storage.get_feature_tree(connection, part["part_id"]) if connection is not None else None
        feat_wall = features.compute_feature_min_wall(
            part, ftree, sketch_lookup=_make_sketch_lookup(connection), geometry=geometry
        )
    stats = mesh.stats(geometry, overhang_angle_deg=overhang_angle_deg)
    bed = args.get("bed_mm", [220, 220, 250])
    if len(bed) != 3 or any(type(v) not in (int, float) or not 0.01 <= v <= 10_000 for v in bed):
        raise ValueError("bed_mm must contain three positive dimensions in millimeters.")
    required_wall = float(args.get("min_wall_mm", max(1.2, nozzle_dia * 3.0)))
    wall = round(feat_wall if feat_wall is not None else mesh.min_wall(template, params), 6)
    fits = all(value <= limit for value, limit in zip(stats["bounding_box_mm"]["size"], bed))
    overhang = stats["overhang_face_count"] > 0
    manifold_ok = stats["watertight"] and stats["non_manifold_edge_count"] == 0 and stats["open_edge_count"] == 0
    bed_contact_mm2 = stats["bed_contact_area_mm2"]
    bed_adhesion_ratio = stats["bed_adhesion_ratio"]
    bed_adhesion_ok = bed_contact_mm2 >= 25.0 or bed_adhesion_ratio >= 0.15
    brim_recommended = not bed_adhesion_ok or (stats["bounding_box_mm"]["size"][2] > max(stats["bounding_box_mm"]["size"][:2]) * 2.2)

    checks = dict(
        watertight=stats["watertight"],
        manifold=manifold_ok,
        bed_fit=fits,
        wall_thickness=wall >= required_wall,
        bed_adhesion=bed_adhesion_ok,
    )
    grams = stats["volume_cm3"] * args.get("density_g_cm3", 1.24)
    warnings = [message for flag, message in (
        (not checks["wall_thickness"], f"Minimum wall ({wall:.2f} mm) is below {required_wall:.2f} mm threshold."),
        (not fits, "The part exceeds the printer bed in its modeled orientation."),
        (not manifold_ok, f"Non-manifold ({stats['non_manifold_edge_count']}) or open ({stats['open_edge_count']}) edges detected."),
        (overhang, f"Downward surfaces exceed {overhang_angle_deg:.0f} deg overhang ({stats['overhang_face_count']} faces) and may require support."),
        (brim_recommended, f"Low first-layer bed contact ({bed_contact_mm2:.1f} mm^2); enable a brim for bed adhesion."),
    ) if flag]
    core_printable = checks["watertight"] and checks["bed_fit"] and checks["wall_thickness"]
    dfm = {
        "surface_area_cm2": stats["surface_area_cm2"],
        "open_edge_count": stats["open_edge_count"],
        "non_manifold_edge_count": stats["non_manifold_edge_count"],
        "manifold_ok": manifold_ok,
        "thin_wall_risk": not checks["wall_thickness"],
        "nozzle_diameter_mm": nozzle_dia,
        "overhang_angle_deg": overhang_angle_deg,
        "max_overhang_angle_deg": stats["max_overhang_angle_deg"],
        "overhang_area_mm2": stats["overhang_area_mm2"],
        "bed_contact_area_mm2": bed_contact_mm2,
        "bed_adhesion_ratio": bed_adhesion_ratio,
        "bed_adhesion_ok": bed_adhesion_ok,
        "brim_recommended": brim_recommended,
    }
    return dict(
        vertex_count=stats["vertex_count"],
        face_count=stats["face_count"],
        triangle_count=stats["triangle_count"],
        bounding_box_mm=stats["bounding_box_mm"],
        bounds_mm=stats["bounds_mm"],
        volume_mm3=stats["volume_mm3"],
        volume_cm3=stats["volume_cm3"],
        watertight=stats["watertight"],
        overhang_face_count=stats["overhang_face_count"],
        part_id=part["part_id"],
        revision=part["revision"],
        printable=core_printable,
        checks=checks,
        bed_mm=bed,
        fits_bed=fits,
        min_wall_mm=wall,
        min_wall_thickness_mm=wall,
        required_min_wall_mm=required_wall,
        overhang_risk=overhang,
        estimated_pla_grams=round(grams, 4),
        estimated_pla_cost=round(grams * args.get("cost_per_kg", 25.0) / 1000, 4),
        warnings=warnings,
        dfm=dfm,
    )


def export_mesh(args, context):
    path_to_db = storage.database_path(part_path(context))
    part = load_part(args, context)
    check_revision(part, args)
    format_name = args.get("format", "stl")
    if format_name == "stl":
        format_name = "stl_binary" if args.get("binary", True) else "stl_ascii"
    encoders = {
        "stl_binary": (".stl", "mesh.stl", lambda g: exports.encode_stl_binary(g)),
        "stl_ascii": (".stl", "mesh.stl", lambda g: exports.encode_stl_ascii(g)),
        "obj": (".obj", "mesh.obj", lambda g: exports.encode_obj(g)),
        "3mf": (".3mf", "mesh.3mf", lambda g: exports.encode_3mf(g, part["name"])),
    }
    if format_name == "step":
        _require_template_only_feature_state(part, context, operation_label="STEP export")
        suffix = ".step"
        art_kind = "cad.step"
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
    elif format_name == "bom_csv":
        suffix = ".csv"
        art_kind = "table.csv"
        bom_report = bom_estimate({"part_id": part["part_id"]}, context)
        data = exports.encode_bom_csv(bom_report)
    else:
        suffix, art_kind, encode = encoders[format_name]
        data = encode(_resolve_part_geometry(part, context))
    path, root = exports.destination(args.get("output_dir"), args.get("filename", part["part_id"]),
                                     suffix, path_to_db.parent, context.get("workspace_root"))
    receipt = exports.write_export(path, root, data, create_root=root == path_to_db.parent)
    artifact = _make_artifact_receipt(path, root, kind=art_kind, revision=part["revision"], parent_ids=[part["part_id"]])
    _store_artifact_best_effort(context, artifact)
    if format_name == "step":
        receipt["backend"] = "cadquery"
    consumers = ["rocko-data-studio"] if format_name == "bom_csv" else ["rocko-3d-studio"]
    return dict(
        receipt,
        part_id=part["part_id"],
        revision=part["revision"],
        format=format_name,
        units="mm",
        artifact=artifact,
        recommended_consumers=consumers,
    )


def openscad_plan(args, context):
    part = load_part(args, context)
    check_revision(part, args)
    _require_template_only_feature_state(part, context, operation_label="openscad_plan")
    return exports.openscad_plan(part, args, part_path(context).parent, context.get("workspace_root"))


def backend_install_tool(args, context):
    return backends.backend_install(args, data_root(context))


def backend_remove_tool(args, context):
    return backends.backend_remove(args, data_root(context))


def openscad_render_tool(args, context):
    base_dir = data_root(context)
    part = load_part(args, context)
    check_revision(part, args)
    _require_template_only_feature_state(part, context, operation_label="openscad_render")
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
    pack_list = packs.summarize_packs(APP_ROOT, base_dir, engines=engines)
    result = dict(
        backends=backend_status(base_dir, engines=engines),
        engines=engines,
        packs=pack_list,
        units="mm",
        ready=True,
        warnings=[],
    )
    if "part_id" in args:
        part = load_part(args, context)
        geom = _resolve_part_geometry(part, context, allow_empty=True)
        if not geom.faces:
            stats = features._empty_mesh_stats()
            result["warnings"].append("Part feature tree currently evaluates to empty geometry.")
            result.update(part_id=part["part_id"], revision=part["revision"], mesh_stats=stats, ready=False)
        else:
            stats = mesh.stats(geom)
            result.update(part_id=part["part_id"], revision=part["revision"], mesh_stats=stats,
                          ready=stats["watertight"] and stats["volume_cm3"] > 0)
    return result


def runtime_status(args, context):
    path = storage.database_path(part_path(context))
    base_dir = backends.validate_data_dir(path.parent)
    engines = backends.detect_all_engines(base_dir, allow_repair=not bool(context.get("read_only")))
    pack_list = packs.summarize_packs(APP_ROOT, base_dir, engines=engines)
    with storage.database(path) as connection:
        initialized = connection is not None
        health = connection.execute("PRAGMA quick_check(1)").fetchone()[0] if initialized else "ok"
    return dict(
        version=VERSION,
        units="mm",
        db_path=str(path),
        db_health=health,
        db_initialized=initialized,
        runtime_root=str(base_dir / "runtime"),
        backends=backend_status(base_dir, engines=engines),
        engines=engines,
        packs=pack_list,
        openscad=dict(repository="openscad/openscad", license=exports.OPENSCAD_LICENSE,
                      opt_in_required=True),
    )


def bom_estimate(args, context):
    if args.get("export_csv") and context.get("read_only") is True:
        raise CadError(403, "read_only", "BOM CSV export requires write access.")
    has_part = "part_id" in args
    has_asm_ids = "assembly_part_ids" in args
    has_asm_id = "assembly_id" in args
    has_tpl = "template" in args
    has_custom = ("bounding_box_mm" in args) or ("solid_volume_cm3" in args)
    selected_sources = sum(int(flag) for flag in (has_part, has_asm_ids, has_asm_id, has_tpl, has_custom))
    if selected_sources > 1:
        raise ValueError("Provide at most one geometry source: part_id, assembly_id, assembly_part_ids, template, or custom dimensions.")

    material = args.get("material", "PLA")
    layer_height_mm = float(args.get("layer_height_mm", 0.20))
    infill_percent = float(args.get("infill_percent", 20.0))
    wall_loops = int(args.get("wall_loops", 3))
    quantity = int(args.get("quantity", 1))
    cost_per_kg_usd = args.get("cost_per_kg_usd")
    fastener_sizes = args.get("fastener_sizes")

    part_meta = {}
    items = []
    if has_asm_id:
        aid = part_id(args, "assembly_id")
        with storage.database(part_path(context)) as connection:
            asm = storage.get_assembly(connection, aid)
            raw_ids = [c["part_id"] for c in asm["components"] if not c.get("suppressed")]
            if not raw_ids:
                raise ValueError("Assembly has no active components.")
            total_solid = 0.0
            total_area = 0.0
            part_meshes = {}
            for pid in raw_ids:
                part = storage.get(connection, pid)
                geom = _resolve_part_geometry_with_conn(connection, part)
                part_meshes[pid] = geom
                st = mesh.stats(geom)
                area = bom.mesh_surface_area_cm2(geom)
                sx, sy, sz = st["bounding_box_mm"]["size"]
                total_solid += st["volume_cm3"]
                total_area += area
                items.append({
                    "part_id": part["part_id"],
                    "name": part["name"],
                    "template": part["template"],
                    "revision": part["revision"],
                    "bounding_box_mm": [round(sx, 4), round(sy, 4), round(sz, 4)],
                    "solid_volume_cm3": round(st["volume_cm3"], 4),
                    "surface_area_cm2": area,
                })
            ev = assemblies.evaluate_assembly(asm, part_meshes)
            bbox = tuple(max(0.1, float(v)) for v in ev["assembly_bbox_mm"]["size"])
        solid_cm3 = total_solid
        area_cm2 = total_area
        source_label = f"assembly:{asm['assembly_id']}"
        part_meta = {"assembly_id": asm["assembly_id"], "revision": asm["revision"]}
    elif has_asm_ids:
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
                geom = _resolve_part_geometry_with_conn(connection, part)
                st = mesh.stats(geom)
                area = bom.mesh_surface_area_cm2(geom)
                sx, sy, sz = st["bounding_box_mm"]["size"]
                total_solid += st["volume_cm3"]
                total_area += area
                total_x += sx
                max_y = max(max_y, sy)
                max_z = max(max_z, sz)
                items.append({
                    "part_id": part["part_id"],
                    "name": part["name"],
                    "template": part["template"],
                    "revision": part["revision"],
                    "bounding_box_mm": [round(sx, 4), round(sy, 4), round(sz, 4)],
                    "solid_volume_cm3": round(st["volume_cm3"], 4),
                    "surface_area_cm2": area,
                })
        bbox = (total_x, max_y, max_z)
        solid_cm3 = total_solid
        area_cm2 = total_area
        source_label = f"assembly:{len(raw_ids)}_parts"
    elif has_part:
        part = load_part(args, context)
        geom = _resolve_part_geometry(part, context)
        st = mesh.stats(geom)
        area = bom.mesh_surface_area_cm2(geom)
        sx, sy, sz = st["bounding_box_mm"]["size"]
        bbox = (sx, sy, sz)
        solid_cm3 = st["volume_cm3"]
        area_cm2 = area
        source_label = f"part:{part['template']}"
        part_meta = {"part_id": part["part_id"], "revision": part["revision"]}
        items.append({
            "part_id": part["part_id"],
            "name": part["name"],
            "template": part["template"],
            "revision": part["revision"],
            "bounding_box_mm": [round(sx, 4), round(sy, 4), round(sz, 4)],
            "solid_volume_cm3": round(solid_cm3, 4),
            "surface_area_cm2": area,
        })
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
    out = {**part_meta, **report}
    if args.get("export_csv"):
        path_to_db = storage.database_path(part_path(context))
        csv_bytes = exports.encode_bom_csv(report)
        fname = args.get("filename") or f"bom_{part_meta.get('part_id') or part_meta.get('assembly_id') or 'estimate'}"
        dest, root = exports.destination(
            args.get("output_dir"), fname, ".csv", path_to_db.parent, context.get("workspace_root")
        )
        csv_receipt = exports.write_export(dest, root, csv_bytes, create_root=root == path_to_db.parent)
        artifact = _make_artifact_receipt(
            dest, root, kind="table.csv", revision=part_meta.get("revision", 1),
            parent_ids=[p for p in (part_meta.get("part_id"), part_meta.get("assembly_id")) if p],
        )
        _store_artifact_best_effort(context, artifact)
        out["csv_export"] = csv_receipt
        out["artifact"] = artifact
        out["recommended_consumers"] = ["rocko-data-studio"]
    return out


# =========================================================================
# 7 New Pro CAD Tools (v0.5.0)
# =========================================================================

def _bump_referencing_parts_for_sketch(conn, sketch_id):
    """Bump geometry revision of any part whose feature tree references sketch_id (H02)."""
    bumped = []
    for ftree in storage.list_feature_trees_referencing_sketch(conn, sketch_id):
        try:
            ref_part = storage.get(conn, ftree["part_id"])
        except CadError:
            continue
        ref_part["revision"] += 1
        ftree["revision"] = ref_part["revision"]
        ftree["updated_at"] = storage.now_iso()
        storage.update(conn, ref_part)
        storage.save_feature_tree(conn, ftree)
        bumped.append({"part_id": ref_part["part_id"], "revision": ref_part["revision"]})
    return bumped


def _public_sketch_doc(sk):
    """Avoid duplicating large solved payload inside both sketch.solved and top-level solve (H03)."""
    doc = {
        "sketch_id": sk["sketch_id"],
        "name": sk["name"],
        "plane": sk["plane"],
        "offset_mm": sk["offset_mm"],
        "entities": sk["entities"],
        "constraints": sk["constraints"],
        "revision": sk["revision"],
        "updated_at": sk["updated_at"],
    }
    if sk.get("part_id"):
        doc["part_id"] = sk["part_id"]
    if isinstance(sk.get("solved"), dict):
        s = sk["solved"]
        doc["status"] = s.get("constraint_status", "unsolved")
        doc["solved"] = {
            "constraint_status": s.get("constraint_status", "unsolved"),
            "solver_status": s.get("solver_status", s.get("constraint_status", "unsolved")),
            "converged": bool(s.get("converged", False)),
            "remaining_dof": int(s.get("remaining_dof", 0)),
            "max_residual_mm": float(s.get("max_residual_mm", 0.0)),
        }
    return doc


def sketch_manage(args, context):
    action = args["action"]
    if action == "list":
        with storage.database(part_path(context)) as conn:
            rows = storage.list_sketches(conn, part_id=args.get("part_id"), limit=args.get("limit", 50))
        return {
            "action": "list",
            "sketches": [
                {
                    "sketch_id": s["sketch_id"],
                    "part_id": s["part_id"],
                    "name": s["name"],
                    "plane": s["plane"],
                    "entity_count": len(s["entities"]),
                    "constraint_count": len(s["constraints"]),
                    "revision": s["revision"],
                    "status": (s.get("solved") or {}).get("constraint_status", "unsolved"),
                }
                for s in rows
            ],
        }

    if action == "get":
        sid = part_id(args, "sketch_id")
        with storage.database(part_path(context)) as conn:
            sk = storage.get_sketch(conn, sid)
        out_get = {
            "action": "get",
            "sketch_id": sk["sketch_id"],
            "revision": sk["revision"],
            "sketch": _public_sketch_doc(sk),
            "profile_summary": sketch.summarize_profile(sk["entities"]),
        }
        if sk.get("solved") is not None:
            out_get["solve"] = sk["solved"]
        return out_get

    with storage.database(part_path(context), write=True) as conn:
        if action == "create":
            plane = args.get("plane", "XY")
            if plane not in sketch.VALID_PLANES:
                raise ValueError("Plane must be XY, XZ, or YZ.")
            name = str(args.get("name") or "Sketch 1").strip()
            if not 1 <= len(name) <= 120:
                raise ValueError("Sketch name must be 1..120 characters.")
            pid = args.get("part_id")
            if pid:
                storage.get(conn, part_id(args, "part_id"))
            ents = sketch.normalize_entities(args.get("entities", []))
            cons = constraints.normalize_constraints(args.get("constraints", []))
            solved = constraints.solve_sketch(ents, cons) if cons else None
            sk = {
                "sketch_id": f"sk_{uuid4().hex[:12]}",
                "part_id": pid,
                "name": name,
                "plane": plane,
                "offset_mm": float(args.get("offset_mm", 0.0)),
                "entities": solved["entities"] if (solved and solved["converged"]) else ents,
                "constraints": cons,
                "solved": solved,
                "revision": 1,
                "updated_at": storage.now_iso(),
            }
            storage.save_sketch(conn, sk)
            out_cr = {
                "action": "create",
                "sketch_id": sk["sketch_id"],
                "revision": sk["revision"],
                "sketch": _public_sketch_doc(sk),
                "profile_summary": sketch.summarize_profile(sk["entities"]),
            }
            if solved is not None:
                out_cr["solve"] = solved
            return out_cr

        sid = part_id(args, "sketch_id")
        sk = storage.get_sketch(conn, sid)
        check_revision(sk, args)

        if action == "delete":
            storage.delete_sketch(conn, sid)
            _bump_referencing_parts_for_sketch(conn, sid)
            return {"action": "delete", "sketch_id": sid, "deleted": True}

        if action == "update":
            if "name" in args:
                sk["name"] = str(args["name"]).strip()[:120]
            if "plane" in args:
                sk["plane"] = args["plane"]
            if "offset_mm" in args:
                sk["offset_mm"] = float(args["offset_mm"])
            if "entities" in args:
                sk["entities"] = sketch.normalize_entities(args["entities"])
            if "constraints" in args:
                sk["constraints"] = constraints.normalize_constraints(args["constraints"])
        elif action == "add_entity":
            raw_ent = args.get("entity")
            if not raw_ent:
                raise ValueError("add_entity requires an 'entity' object.")
            new_ent = sketch.normalize_entity(raw_ent, len(sk["entities"]))
            if any(e["id"] == new_ent["id"] for e in sk["entities"]):
                raise CadError(409, "duplicate_entity", f"Entity '{new_ent['id']}' already exists.")
            sk["entities"].append(new_ent)
        elif action == "update_entity":
            raw_ent = args.get("entity")
            eid = args.get("entity_id") or (raw_ent.get("id") if isinstance(raw_ent, dict) else None)
            if not eid or not isinstance(raw_ent, dict):
                raise ValueError("update_entity requires 'entity_id' and 'entity'.")
            idx = next((i for i, e in enumerate(sk["entities"]) if e["id"] == eid), None)
            if idx is None:
                raise CadError(404, "entity_not_found", f"Entity '{eid}' not found.")
            base_ent = dict(sk["entities"][idx])
            # M08: normalize diameter/radius update aliases before merging existing canonical fields
            if "diameter" in raw_ent and "radius" not in raw_ent:
                base_ent.pop("radius", None)
            elif "radius" in raw_ent and "diameter" not in raw_ent:
                base_ent.pop("diameter", None)
            merged = {**base_ent, **raw_ent, "id": eid}
            sk["entities"][idx] = sketch.normalize_entity(merged, idx)
        elif action == "delete_entity":
            eid = args.get("entity_id")
            if not eid:
                raise ValueError("delete_entity requires 'entity_id'.")
            before = len(sk["entities"])
            sk["entities"] = [e for e in sk["entities"] if e["id"] != eid]
            if len(sk["entities"]) == before:
                raise CadError(404, "entity_not_found", f"Entity '{eid}' not found.")
            sk["constraints"] = [
                c for c in sk["constraints"]
                if not any(ref == eid or ref.startswith(eid + ".") for ref in c["entities"])
            ]
        elif action == "add_constraint":
            raw_con = args.get("constraint")
            if not raw_con:
                raise ValueError("add_constraint requires a 'constraint' object.")
            new_con = constraints.normalize_constraint(raw_con, len(sk["constraints"]))
            if any(c["id"] == new_con["id"] for c in sk["constraints"]):
                raise CadError(409, "duplicate_constraint", f"Constraint '{new_con['id']}' already exists.")
            sk["constraints"].append(new_con)
        elif action == "delete_constraint":
            cid = args.get("constraint_id")
            if not cid:
                raise ValueError("delete_constraint requires 'constraint_id'.")
            before = len(sk["constraints"])
            sk["constraints"] = [c for c in sk["constraints"] if c["id"] != cid]
            if len(sk["constraints"]) == before:
                raise CadError(404, "constraint_not_found", f"Constraint '{cid}' not found.")
        elif action == "solve":
            pass
        else:
            raise ValueError(f"Unsupported sketch_manage action '{action}'.")

        tol = float(args.get("tolerance_mm", 1e-4))
        if sk["constraints"]:
            solved = constraints.solve_sketch(sk["entities"], sk["constraints"], tolerance_mm=tol)
            sk["solved"] = solved
            if solved["converged"]:
                sk["entities"] = solved["entities"]
        else:
            sk["solved"] = None
        sk["revision"] += 1
        sk["updated_at"] = storage.now_iso()
        storage.save_sketch(conn, sk)
        # H02: Propagate revision invalidation to any part whose feature tree extrudes/cuts this sketch!
        _bump_referencing_parts_for_sketch(conn, sk["sketch_id"])
        out_sk = {
            "action": action,
            "sketch_id": sk["sketch_id"],
            "revision": sk["revision"],
            "sketch": _public_sketch_doc(sk),
            "profile_summary": sketch.summarize_profile(sk["entities"]),
        }
        if sk["solved"] is not None:
            out_sk["solve"] = sk["solved"]
        return out_sk


def constraint_solve(args, context):
    tol = float(args.get("tolerance_mm", 1e-4))
    max_iter = int(args.get("max_iterations", 100))
    sketch_id = args.get("sketch_id")
    if sketch_id:
        with storage.database(part_path(context)) as conn:
            sk = storage.get_sketch(conn, part_id(args, "sketch_id"))
        ents = args.get("entities", sk["entities"])
        cons = args.get("constraints", sk["constraints"])
        result = constraints.solve_sketch(ents, cons, tolerance_mm=tol, max_iterations=max_iter)
        result["sketch_id"] = sk["sketch_id"]
        result["revision"] = sk["revision"]
        return result
    ents = args.get("entities")
    cons = args.get("constraints", [])
    if ents is None:
        raise ValueError("Provide either 'sketch_id' or inline 'entities' (with optional 'constraints').")
    return constraints.solve_sketch(ents, cons, tolerance_mm=tol, max_iterations=max_iter)


def feature_edit(args, context):
    action = args["action"]
    pid = part_id(args)
    if action == "get":
        with storage.database(part_path(context)) as conn:
            part = storage.get(conn, pid)
            tree = storage.get_feature_tree(conn, pid) or features.default_tree_for_part(part)
            _geom, summary, script_src = features.regenerate_part_geometry(
                part, tree, sketch_lookup=_make_sketch_lookup(conn)
            )
        out_get = {
            "action": "get",
            "part_id": pid,
            "revision": tree["revision"],
            "part_revision": part["revision"],
            "features": tree["features"],
            "regeneration": summary,
            "script_preview": script_src,
        }
        if tree["rollback_index"] is not None:
            out_get["rollback_index"] = tree["rollback_index"]
        return out_get

    with storage.database(part_path(context), write=True) as conn:
        part = storage.get(conn, pid)
        tree = storage.get_feature_tree(conn, pid) or features.default_tree_for_part(part)
        # H02: enforce optimistic concurrency against the unified part geometry revision
        check_revision(part, args)
        flist = list(tree["features"])

        if action == "add":
            if "type" not in args:
                raise ValueError("add action requires 'type'.")
            existing_ids = {f["feature_id"] for f in flist}
            default_parent = flist[-1]["feature_id"] if flist else None
            new_feat = features.normalize_feature(
                {
                    "feature_id": args.get("feature_id"),
                    "name": args.get("name"),
                    "type": args["type"],
                    "depends_on": args.get("depends_on"),
                    "params": args.get("params") or {},
                },
                existing_ids,
                default_parent=default_parent,
            )
            if new_feat["feature_id"] in existing_ids:
                raise CadError(409, "duplicate_feature", f"Feature '{new_feat['feature_id']}' already exists.")
            flist.append(new_feat)
            features.validate_topological_order(flist)
        elif action == "update":
            fid = args.get("feature_id")
            if not fid:
                raise ValueError("update requires 'feature_id'.")
            idx = next((i for i, f in enumerate(flist) if f["feature_id"] == fid), None)
            if idx is None:
                raise CadError(404, "feature_not_found", f"Feature '{fid}' not found.")
            existing_ids = {f["feature_id"] for f in flist[:idx]}
            cur = flist[idx]
            merged = {
                "feature_id": fid,
                "name": args.get("name", cur["name"]),
                "type": args.get("type", cur["type"]),
                "depends_on": args.get("depends_on", cur["depends_on"]),
                "suppressed": cur.get("suppressed", False),
                "params": {**cur.get("params", {}), **(args.get("params") or {})},
            }
            if merged["type"] == "base_template":
                flist[idx] = merged
            else:
                flist[idx] = features.normalize_feature(merged, existing_ids)
            features.validate_topological_order(flist)
        elif action in ("suppress", "unsuppress"):
            fid = args.get("feature_id")
            if not fid:
                raise ValueError(f"{action} requires 'feature_id'.")
            idx = next((i for i, f in enumerate(flist) if f["feature_id"] == fid), None)
            if idx is None:
                raise CadError(404, "feature_not_found", f"Feature '{fid}' not found.")
            flist[idx]["suppressed"] = (action == "suppress")
        elif action == "reorder":
            fid = args.get("feature_id")
            target_idx = args.get("target_index")
            if not fid or target_idx is None:
                raise ValueError("reorder requires 'feature_id' and 'target_index'.")
            old_idx = next((i for i, f in enumerate(flist) if f["feature_id"] == fid), None)
            if old_idx is None:
                raise CadError(404, "feature_not_found", f"Feature '{fid}' not found.")
            item = flist.pop(old_idx)
            clamped = max(0, min(int(target_idx), len(flist)))
            flist.insert(clamped, item)
            features.validate_topological_order(flist)
        elif action == "rollback":
            if args.get("clear_rollback"):
                tree["rollback_index"] = None
            elif "rollback_index" in args:
                rb = int(args["rollback_index"])
                if rb < -1 or rb >= len(flist):
                    raise ValueError(f"rollback_index must be between -1 and {len(flist) - 1}.")
                tree["rollback_index"] = rb
            else:
                tree["rollback_index"] = None
        elif action == "delete":
            fid = args.get("feature_id")
            if not fid:
                raise ValueError("delete requires 'feature_id'.")
            if not any(f["feature_id"] == fid for f in flist):
                raise CadError(404, "feature_not_found", f"Feature '{fid}' not found.")
            if fid == "base_0":
                raise CadError(400, "cannot_delete_base", "Base template feature cannot be deleted; suppress it instead.")
            dependents = [f["feature_id"] for f in flist if fid in f.get("depends_on", [])]
            if dependents and not args.get("cascade"):
                raise CadError(
                    409,
                    "has_dependents",
                    f"Feature '{fid}' has dependent features: {', '.join(dependents)}. Pass cascade=true to delete.",
                )
            to_remove = {fid}
            if args.get("cascade"):
                changed = True
                while changed:
                    changed = False
                    for f in flist:
                        if f["feature_id"] not in to_remove and any(d in to_remove for d in f.get("depends_on", [])):
                            to_remove.add(f["feature_id"])
                            changed = True
            flist = [f for f in flist if f["feature_id"] not in to_remove]
            if tree["rollback_index"] is not None and tree["rollback_index"] >= len(flist):
                tree["rollback_index"] = len(flist) - 1 if flist else None
        elif action == "regenerate":
            features.validate_topological_order(flist)
        else:
            raise ValueError(f"Unsupported feature_edit action '{action}'.")

        tree["features"] = flist
        _geom, summary, script_src = features.regenerate_part_geometry(
            part, tree, sketch_lookup=_make_sketch_lookup(conn)
        )
        # H02: bump owning part's geometry revision transactionally alongside feature tree!
        part["revision"] += 1
        tree["revision"] = part["revision"]
        tree["updated_at"] = storage.now_iso()
        storage.update(conn, part)
        storage.save_feature_tree(conn, tree)
        out_fe = {
            "action": action,
            "part_id": pid,
            "revision": tree["revision"],
            "part_revision": part["revision"],
            "features": tree["features"],
            "regeneration": summary,
            "script_preview": script_src,
        }
        if tree["rollback_index"] is not None:
            out_fe["rollback_index"] = tree["rollback_index"]
        return out_fe


def _load_assembly_part_meshes(conn, asm):
    part_meshes = {}
    for comp in asm.get("components", []):
        if comp.get("suppressed"):
            continue
        pid = comp["part_id"]
        if pid not in part_meshes:
            p = storage.get(conn, pid)
            part_meshes[pid] = _resolve_part_geometry_with_conn(conn, p, allow_empty=False)
    return part_meshes


def _compact_assembly_summary(ev):
    """Non-duplicated compact summary so assembly_manage responses stay well under 35 KiB (H03)."""
    intf = ev.get("interference") or {}
    return {
        "assembly_id": ev["assembly_id"],
        "name": ev["name"],
        "revision": ev["revision"],
        "explode_factor": ev["explode_factor"],
        "component_count": ev["component_count"],
        "active_component_count": ev.get("active_component_count", ev["component_count"]),
        "mate_count": ev["mate_count"],
        "mates_satisfied": ev.get("mates_satisfied", True),
        "assembly_bbox_mm": ev["assembly_bbox_mm"],
        "has_interference": bool(intf.get("has_interference")),
        "collision_count": int(intf.get("collision_count", 0)),
    }


def assembly_manage(args, context):
    action = args["action"]
    if action == "list":
        with storage.database(part_path(context)) as conn:
            rows = storage.list_assemblies(conn, limit=args.get("limit", 50))
        return {
            "action": "list",
            "assemblies": [
                {
                    "assembly_id": a["assembly_id"],
                    "name": a["name"],
                    "component_count": len(a["components"]),
                    "mate_count": len(a["mates"]),
                    "explode_factor": a["explode_factor"],
                    "revision": a["revision"],
                }
                for a in rows
            ],
        }

    if action in ("get", "check_interference"):
        aid = part_id(args, "assembly_id")
        with storage.database(part_path(context)) as conn:
            asm = storage.get_assembly(conn, aid)
            pm = _load_assembly_part_meshes(conn, asm)
        ev = assemblies.evaluate_assembly(
            asm,
            pm,
            clearance_mm=float(args.get("clearance_mm", 0.0)),
            explode_factor=args.get("explode_factor"),
        )
        return {"action": action, "assembly": _compact_assembly_summary(ev), **ev}

    with storage.database(part_path(context), write=True) as conn:
        if action == "create":
            name = str(args.get("name") or "Assembly 1").strip()
            if not 1 <= len(name) <= 120:
                raise ValueError("Assembly name must be 1..120 characters.")
            comps = []
            seen_iids = set()
            for raw_c in (args.get("components") or []):
                comp = assemblies.normalize_component(raw_c)
                if comp["instance_id"] in seen_iids:
                    raise CadError(409, "duplicate_instance", f"Duplicate instance '{comp['instance_id']}'.")
                storage.get(conn, comp["part_id"])
                seen_iids.add(comp["instance_id"])
                comps.append(comp)
            asm = {
                "assembly_id": f"asm_{uuid4().hex[:12]}",
                "name": name,
                "components": comps,
                "mates": [],
                "explode_factor": float(args.get("explode_factor", 0.0)),
                "revision": 1,
                "updated_at": storage.now_iso(),
            }
            pm = _load_assembly_part_meshes(conn, asm)
            ev = assemblies.evaluate_assembly(asm, pm, clearance_mm=float(args.get("clearance_mm", 0.0)))
            storage.save_assembly(conn, asm)
            return {"action": "create", "assembly": _compact_assembly_summary(ev), **ev}

        aid = part_id(args, "assembly_id")
        asm = storage.get_assembly(conn, aid)
        check_revision(asm, args)

        if action == "delete":
            storage.delete_assembly(conn, aid)
            return {"action": "delete", "assembly_id": aid, "deleted": True}

        if action == "add_component":
            comp = assemblies.normalize_component({
                "instance_id": args.get("instance_id"),
                "part_id": args.get("part_id"),
                "name": args.get("name"),
                "position_mm": args.get("position_mm"),
                "rotation_deg": args.get("rotation_deg"),
                "fixed": args.get("fixed", False),
                "suppressed": args.get("suppressed", False),
            })
            if any(c["instance_id"] == comp["instance_id"] for c in asm["components"]):
                raise CadError(409, "duplicate_instance", f"Instance '{comp['instance_id']}' already exists.")
            storage.get(conn, comp["part_id"])
            asm["components"].append(comp)
        elif action == "update_component":
            iid = args.get("instance_id")
            if not iid:
                raise ValueError("update_component requires 'instance_id'.")
            idx = next((i for i, c in enumerate(asm["components"]) if c["instance_id"] == iid), None)
            if idx is None:
                raise CadError(404, "instance_not_found", f"Instance '{iid}' not found.")
            cur = asm["components"][idx]
            merged = {
                "instance_id": iid,
                "part_id": args.get("part_id", cur["part_id"]),
                "name": args.get("name", cur["name"]),
                "position_mm": args.get("position_mm", cur["transform"]["position_mm"]),
                "rotation_deg": args.get("rotation_deg", cur["transform"]["rotation_deg"]),
                "fixed": args.get("fixed", cur["fixed"]),
                "suppressed": args.get("suppressed", cur["suppressed"]),
            }
            storage.get(conn, merged["part_id"])
            asm["components"][idx] = assemblies.normalize_component(merged)
        elif action == "remove_component":
            iid = args.get("instance_id")
            if not iid:
                raise ValueError("remove_component requires 'instance_id'.")
            before = len(asm["components"])
            asm["components"] = [c for c in asm["components"] if c["instance_id"] != iid]
            if len(asm["components"]) == before:
                raise CadError(404, "instance_not_found", f"Instance '{iid}' not found.")
            asm["mates"] = [m for m in asm["mates"] if m["source_instance"] != iid and m["target_instance"] != iid]
        elif action == "add_mate":
            iids = {c["instance_id"] for c in asm["components"]}
            mate = assemblies.normalize_mate(
                {
                    "mate_id": args.get("mate_id"),
                    "type": args.get("mate_type"),
                    "source_instance": args.get("source_instance"),
                    "target_instance": args.get("target_instance"),
                    "axis": args.get("axis", "z"),
                    "offset_mm": args.get("offset_mm", 0.0),
                },
                iids,
            )
            if any(m["mate_id"] == mate["mate_id"] for m in asm["mates"]):
                raise CadError(409, "duplicate_mate", f"Mate '{mate['mate_id']}' already exists.")
            asm["mates"].append(mate)
        elif action == "remove_mate":
            mid = args.get("mate_id")
            if not mid:
                raise ValueError("remove_mate requires 'mate_id'.")
            before = len(asm["mates"])
            asm["mates"] = [m for m in asm["mates"] if m["mate_id"] != mid]
            if len(asm["mates"]) == before:
                raise CadError(404, "mate_not_found", f"Mate '{mid}' not found.")
        elif action == "explode":
            asm["explode_factor"] = round(float(args.get("explode_factor", 1.0)), 4)
        else:
            raise ValueError(f"Unsupported assembly_manage action '{action}'.")

        pm = _load_assembly_part_meshes(conn, asm)
        asm["revision"] += 1
        asm["updated_at"] = storage.now_iso()
        ev = assemblies.evaluate_assembly(asm, pm, clearance_mm=float(args.get("clearance_mm", 0.0)))
        storage.save_assembly(conn, asm)
        return {"action": action, "assembly": _compact_assembly_summary(ev), **ev}


def drawing_export(args, context):
    has_part = "part_id" in args
    has_asm = "assembly_id" in args
    if has_part == has_asm:
        raise ValueError("Supply exactly one of 'part_id' or 'assembly_id'.")

    path_to_db = storage.database_path(part_path(context))
    if has_part:
        part = load_part(args, context)
        check_revision(part, args)
        geom = _resolve_part_geometry(part, context)
        title = args.get("title") or part["name"]
        source_id = part["part_id"]
        revision = part["revision"]
        params = part["params"]
    else:
        aid = part_id(args, "assembly_id")
        with storage.database(part_path(context)) as conn:
            asm = storage.get_assembly(conn, aid)
            check_revision(asm, args)
            pm = _load_assembly_part_meshes(conn, asm)
        geom = assemblies.merge_assembly_mesh(asm, pm)
        title = args.get("title") or asm["name"]
        source_id = asm["assembly_id"]
        revision = asm["revision"]
        params = None

    fmt = args.get("format", "both")
    projection = args.get("projection", "third_angle")
    tol_class = args.get("tolerance_class", "ISO 2768-m (±0.10 mm)")
    outputs, summary = drawings.generate_engineering_drawing(
        geom,
        title=title,
        part_id=source_id,
        revision=revision,
        params=params,
        tolerance_class=tol_class,
        projection=projection,
        fmt=fmt,
    )

    base_name = args.get("filename", f"{source_id}_drawing")
    files_out = {}
    artifact_list = []
    for ext, raw_bytes in outputs.items():
        dest, root = exports.destination(
            args.get("output_dir"), base_name, "." + ext, path_to_db.parent, context.get("workspace_root")
        )
        rec = exports.write_export(dest, root, raw_bytes, create_root=root == path_to_db.parent)
        art = _make_artifact_receipt(
            dest, root, kind=f"drawing.{ext}", revision=revision, parent_ids=[source_id]
        )
        _store_artifact_best_effort(context, art)
        files_out[ext] = dict(rec, artifact=art)
        artifact_list.append(art)

    primary_ext = "svg" if "svg" in files_out else "dxf"
    primary = files_out[primary_ext]
    out_dwg = {
        "revision": revision,
        "format": fmt,
        "path": primary["path"],
        "filename": primary["filename"],
        "size_bytes": primary["size_bytes"],
        "sha256": primary["sha256"],
        "files": files_out,
        "artifacts": artifact_list,
        "drawing": summary,
        "units": "mm",
    }
    if has_part:
        out_dwg["part_id"] = source_id
    else:
        out_dwg["assembly_id"] = source_id
    return out_dwg


def _read_safe_input_file(raw_path, context, *, allowed_suffixes, max_bytes=32 * 1024 * 1024):
    path_to_db = storage.database_path(part_path(context))
    data_dir_abs = path_to_db.parent
    ws = storage.absolute_path(context["workspace_root"]) if context.get("workspace_root") else None
    roots = (data_dir_abs,) + ((ws,) if ws is not None else ())
    target = storage.clean_path(raw_path)
    if not target.is_absolute():
        target = (ws or data_dir_abs) / target
    try:
        safe_target = safe_fs.validate_safe_path(target, require_absolute=True)
    except (safe_fs.UnsafePathError, ValueError) as exc:
        raise CadError(403, "path_forbidden", str(exc)) from exc
    if not any(safe_target == r or safe_target.is_relative_to(r) for r in roots):
        raise CadError(403, "path_forbidden", "Input file is outside allowed data/workspace roots.")
    if safe_target.suffix.lower() not in allowed_suffixes:
        raise CadError(400, "invalid_format", f"File extension must be one of {sorted(allowed_suffixes)}.")
    if safe_fs.is_symlink_or_reparse(safe_target) or not safe_target.is_file():
        raise CadError(404, "file_not_found", f"Input file not found: {safe_target.name}")
    size = safe_target.lstat().st_size
    if size > max_bytes:
        raise CadError(413, "file_too_large", f"Input file exceeds {max_bytes} byte limit.")
    return safe_target, safe_target.read_bytes()


def slice_execute(args, context):
    has_part = "part_id" in args
    has_asm = "assembly_id" in args
    has_stl = "stl_path" in args
    has_cube = "cube_mm" in args
    if sum(int(x) for x in (has_part, has_asm, has_stl, has_cube)) != 1:
        raise ValueError("Provide exactly one slice input: part_id, assembly_id, stl_path, or cube_mm.")

    path_to_db = storage.database_path(part_path(context))
    base_dir = data_root(context)
    cfg = slicers.resolve_profile(args)
    parent_ids = []
    revision = 1

    if has_part:
        part = load_part(args, context)
        check_revision(part, args)
        geom = _resolve_part_geometry(part, context)
        stl_bytes = exports.encode_stl_binary(geom)
        source_label = part["part_id"]
        revision = part["revision"]
        parent_ids = [part["part_id"]]
    elif has_asm:
        aid = part_id(args, "assembly_id")
        with storage.database(part_path(context)) as conn:
            asm = storage.get_assembly(conn, aid)
            check_revision(asm, args)
            pm = _load_assembly_part_meshes(conn, asm)
        geom = assemblies.merge_assembly_mesh(asm, pm)
        stl_bytes = exports.encode_stl_binary(geom)
        source_label = asm["assembly_id"]
        revision = asm["revision"]
        parent_ids = [asm["assembly_id"]]
    elif has_stl:
        stl_file, stl_bytes = _read_safe_input_file(args["stl_path"], context, allowed_suffixes=(".stl",))
        geom = slicers.parse_stl_bytes(stl_bytes)
        source_label = stl_file.stem
    else:
        dims = args["cube_mm"]
        if len(dims) != 3 or any(v <= 0.1 or v > 1000.0 for v in dims):
            raise ValueError("cube_mm must be [x, y, z] in 0.1..1000 mm.")
        geom = mesh.Mesh()
        features._append_box(geom, 0.0, 0.0, 0.0, float(dims[0]), float(dims[1]), float(dims[2]))
        stl_bytes = exports.encode_stl_binary(geom)
        source_label = f"cube_{int(dims[0])}x{int(dims[1])}x{int(dims[2])}"

    req_backend = args.get("slicer_backend", "auto")
    used_backend = "stdlib"
    gcode_bytes = None

    if req_backend in ("orcaslicer", "prusaslicer"):
        cli_bin = slicers.resolve_external_slicer(req_backend, base_dir)
        if not cli_bin:
            raise CadError(
                503,
                "backend_unavailable",
                f"Optional slicer CLI '{req_backend}' is not installed. Use slicer_backend='stdlib' or install {req_backend}.",
                backend=req_backend,
            )
        env, tmp_root, _ = backends.isolated_env(base_dir)
        gcode_bytes = slicers.slice_with_external_cli(
            req_backend, cli_bin, stl_bytes, cfg, env, tmp_root, timeout_seconds=int(args.get("timeout_seconds", 120))
        )
        used_backend = req_backend
    else:
        gcode_bytes = slicers.slice_mesh_stdlib(geom, cfg)
        used_backend = "stdlib"

    # H11: Inspect generated G-code BEFORE writing to disk; reject zero-extrusion slices cleanly!
    inspection = gcode.inspect_gcode(
        gcode_bytes.decode("ascii", errors="replace"),
        material=cfg["material"],
        bed_mm=cfg["bed_mm"],
        layer_start=0,
        layer_limit=40,
        preview_layer=0,
    )
    if not inspection["checks"]["has_extrusion"]:
        raise CadError(
            422,
            "empty_slice",
            "Slicer output contained no positive extrusion moves; no G-code file was published.",
        )

    fname = args.get("filename", f"{source_label}_{cfg['profile_name']}")
    dest, root = exports.destination(
        args.get("output_dir"), fname, ".gcode", path_to_db.parent, context.get("workspace_root")
    )
    receipt = exports.write_export(dest, root, gcode_bytes, create_root=root == path_to_db.parent)
    artifact = _make_artifact_receipt(
        dest, root, kind="toolpath.gcode", revision=revision, parent_ids=parent_ids
    )
    _store_artifact_best_effort(context, artifact)

    return {
        "source": source_label,
        "revision": revision,
        "slicer_backend": used_backend,
        "machine_control_enabled": False,
        "profile": cfg,
        "path": receipt["path"],
        "filename": receipt["filename"],
        "size_bytes": receipt["size_bytes"],
        "sha256": receipt["sha256"],
        "artifact": artifact,
        "inspection": inspection,
        "units": "mm",
    }


def gcode_inspect(args, context):
    has_path = "gcode_path" in args
    has_text = "gcode_text" in args
    if has_path == has_text:
        raise ValueError("Provide exactly one of 'gcode_path' or 'gcode_text'.")
    source_name = "inline"
    if has_path:
        gpath, raw = _read_safe_input_file(args["gcode_path"], context, allowed_suffixes=(".gcode", ".gco", ".g"))
        text = raw.decode("utf-8", errors="replace")
        source_name = str(gpath)
    else:
        text = args["gcode_text"]
        if len(text.encode("utf-8")) > 4 * 1024 * 1024:
            raise CadError(413, "gcode_too_large", "Inline gcode_text exceeds 4 MiB limit; pass gcode_path instead.")
    report = gcode.inspect_gcode(
        text,
        material=args.get("material", "PLA"),
        filament_diameter_mm=float(args.get("filament_diameter_mm", gcode.FILAMENT_DIAMETER_MM)),
        bed_mm=args.get("bed_mm"),
        layer_start=int(args.get("layer_start", 0)),
        layer_limit=int(args.get("layer_limit", 50)),
        preview_layer=args.get("preview_layer"),
    )
    return {"source": source_name, **report}


TOOLS = {
    "part_list": part_list, "part_create": part_create, "part_get": part_get,
    "param_update": param_update, "script_save": script_save, "mesh_evaluate": mesh_evaluate,
    "printability_check": printability_check, "bom_estimate": bom_estimate,
    "export_mesh": export_mesh, "openscad_plan": openscad_plan,
    "openscad_render": openscad_render_tool, "cadquery_execute": cadquery_execute_tool,
    "backend_install": backend_install_tool, "backend_remove": backend_remove_tool,
    "preflight": preflight, "runtime_status": runtime_status,
    # 7 New Pro CAD Tools (v0.5.0)
    "sketch_manage": sketch_manage,
    "constraint_solve": constraint_solve,
    "feature_edit": feature_edit,
    "assembly_manage": assembly_manage,
    "drawing_export": drawing_export,
    "slice_execute": slice_execute,
    "gcode_inspect": gcode_inspect,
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
        if isinstance(arguments, float) and not math.isfinite(arguments):
            raise ValueError("Numeric argument must be finite.")
        if not schema.get("minimum", -100_000) <= arguments <= schema.get("maximum", 100_000):
            raise ValueError("Numeric argument is outside the supported range.")
    elif schema_type == "object":
        properties = schema["properties"]
        if set(arguments) - properties.keys() or set(schema.get("required", [])) - arguments.keys():
            raise ValueError("Unexpected or missing argument fields.")
        for key, value in arguments.items():
            check_arguments(value, properties[key])
    elif schema_type == "array":
        if len(arguments) > 256:
            raise ValueError("Array argument exceeds supported length.")
        for value in arguments:
            check_arguments(value, schema["items"])


def failure(status, code, message, **details):
    payload = dict(ok=False, status=status, error=dict(code=code, message=message, status=status, **details))
    return budget.enforce_response_budget(payload, max_bytes=RESPONSE_LIMIT)


def invoke(tool: str, arguments: dict, context: dict | None = None) -> dict:
    try:
        if not isinstance(tool, str) or tool not in TOOLS:
            raise CadError(404, "unknown_tool", "The requested CAD tool does not exist.")
        if context is not None and not isinstance(context, dict):
            raise ValueError("Context must be an object.")
        context = {} if context is None else context
        mutating = _is_mutating_call(tool, arguments)
        if context.get("read_only") is True and mutating:
            raise CadError(403, "read_only", "This tool action requires write access.")
        check_arguments(arguments, TOOL_INPUTS[tool])
        result = dict(ok=True, **TOOLS[tool](arguments, context))
        if mutating:
            sync_warn = _bump_host_state(context)
            if sync_warn:
                result["host_sync_warning"] = sync_warn
        return budget.enforce_response_budget(result, max_bytes=RESPONSE_LIMIT)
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
    except OSError:
        return failure(500, "io_error", "Local filesystem operation failed.")
