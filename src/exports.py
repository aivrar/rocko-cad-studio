"""Deterministic mesh encoders and atomic writes beneath local export roots."""

from contextlib import contextmanager
import errno
import hashlib
import math
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
from uuid import uuid4

from mesh import face_normal, parameters
from storage import CadError, absolute_path, clean_path


EXPORT_ROOTS = (Path("/var/lib/agent-rocko"), Path("/mnt/e"))


def encode_obj(mesh):
    lines = ["# Rocko CAD Studio | units: mm", "o part"]
    lines += ["v %.8f %.8f %.8f" % vertex for vertex in mesh.vertices]
    lines += ["f %d %d %d" % tuple(i+1 for i in face) for face in mesh.faces]
    return ("\n".join(lines) + "\n").encode("ascii")


def stl_triangles(mesh):
    for face in mesh.faces:
        points = tuple(mesh.vertices[i] for i in face)
        normal = face_normal(*points)
        magnitude = math.hypot(*normal)
        unit = tuple(v/magnitude for v in normal) if magnitude else (0, 0, 0)
        yield unit, points


def encode_stl_binary(mesh):
    data = bytearray(struct.pack("<80sI", b"Rocko CAD Studio | units: mm", len(mesh.faces)))
    for normal, points in stl_triangles(mesh):
        data.extend(struct.pack("<12fH", *normal, *points[0], *points[1], *points[2], 0))
    return bytes(data)


def encode_stl_ascii(mesh):
    lines = ["solid part"]
    for normal, points in stl_triangles(mesh):
        lines.extend(("  facet normal %.8f %.8f %.8f" % normal, "    outer loop"))
        lines.extend("      vertex %.8f %.8f %.8f" % point for point in points)
        lines.extend(("    endloop", "  endfacet"))
    lines.append("endsolid part")
    return ("\n".join(lines) + "\n").encode("ascii")


def destination(output_dir, filename, suffix, data_dir, workspace_root):
    default = absolute_path(data_dir) / "exports"
    workspace = absolute_path(workspace_root) if workspace_root is not None else None
    roots = EXPORT_ROOTS + (data_dir,) + ((workspace,) if workspace is not None else ())
    directory = default if output_dir is None else clean_path(output_dir)
    if not directory.is_absolute():
        directory = (workspace or default) / directory
    candidates = [root for root in roots if root != Path("/") and directory.is_relative_to(root)]
    if not candidates:
        raise CadError(403, "path_forbidden", "The export directory is outside the allowed roots.")
    root = max(candidates, key=lambda item: len(item.parts))
    if not isinstance(filename, str) or not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,95}", filename):
        raise CadError(400, "invalid_filename", "Use a plain export filename with letters, digits, dots, dashes or underscores.")
    name = filename if filename.lower().endswith(suffix) else filename + suffix
    path = directory / name
    clean_path(path)
    return path, root


@contextmanager
def directory_handle(directory, root, *, create_root=False):
    """Walk with no-follow directory handles so symlinks cannot redirect writes."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    descriptor = os.open("/", flags)
    try:
        for depth, name in enumerate(directory.parts[1:], 2):
            prefix = Path(*directory.parts[:depth])
            if (prefix.is_relative_to(root)
                    and (prefix != root or create_root)):
                try:
                    os.mkdir(name, dir_fd=descriptor)
                except FileExistsError:
                    pass
            try:
                child = os.open(name, flags, dir_fd=descriptor)
            except OSError as exc:
                if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                    raise CadError(403, "path_forbidden", "Export directories must be real directories.") from exc
                raise
            os.close(descriptor)
            descriptor = child
        yield descriptor
    finally:
        os.close(descriptor)


def write_export(path, root, data, *, create_root=False):
    with directory_handle(path.parent, root, create_root=create_root) as directory:
        try:
            destination_stat = os.stat(path.name, dir_fd=directory, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            if not stat.S_ISREG(destination_stat.st_mode):
                raise CadError(403, "path_forbidden", "Export target must be a regular file.")
        temporary = ".cad-" + uuid4().hex + ".tmp"
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        descriptor = os.open(temporary, flags, 0o600, dir_fd=directory)
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path.name, src_dir_fd=directory, dst_dir_fd=directory)
        finally:
            try:
                os.unlink(temporary, dir_fd=directory)
            except FileNotFoundError:
                pass
    return dict(path=str(path), filename=path.name, size_bytes=len(data),
                sha256=hashlib.sha256(data).hexdigest())


OPENSCAD_LICENSE = "GPL-2.0-or-later + CGAL — user-installed external CLI"

_SCAD_SOLIDS = {
    "planetary_flange": """flange_h = min(max(4, height * 0.19), height * 0.32, 16);
barrel_r = outer_diameter / 2 - min(max(1.8, (outer_diameter - bore_diameter) * 0.14), height * 0.14);
bolt_r = (outer_diameter / 2 + flange_diameter / 2 - 1.6) / 2;
difference() {
    union() {
        cylinder(d=flange_diameter, h=flange_h);
        cylinder(r=barrel_r, h=height * 0.87);
        cylinder(r=bore_diameter / 2 + (barrel_r - bore_diameter / 2) * 0.56, h=height);
        for (i = [0 : fin_count - 1])
            rotate([0, 0, i * 360 / fin_count])
                translate([barrel_r - 1, -1.7, height * 0.26])
                    cube([outer_diameter / 2 - barrel_r + 1, 3.4, height * 0.49]);
    }
    translate([0, 0, -eps]) cylinder(d=bore_diameter, h=height + 2*eps);
    for (k = [0 : bolt_holes - 1])
        rotate([0, 0, (k + 0.5) * 360 / bolt_holes])
            translate([bolt_r, 0, -eps])
                cylinder(d=5.2, h=flange_h + 2*eps);
}""",
    "spacer_ring": """difference() {
    cylinder(d=outer_diameter, h=height);
    translate([0, 0, -eps]) cylinder(d=inner_diameter, h=height + 2*eps);
}""",
    "enclosure": """difference() {
    cube([width, depth, height]);
    translate([wall_thickness, wall_thickness, wall_thickness])
        cube([width - 2*wall_thickness, depth - 2*wall_thickness, height - wall_thickness + eps]);
}""",
    "l_bracket": """union() {
    cube([width, depth, thickness]);
    cube([width, thickness, height]);
}""",
    "mounting_plate": """difference() {
    if (fillet_radius > 0)
        hull()
            for (x = [fillet_radius, width - fillet_radius], y = [fillet_radius, depth - fillet_radius])
                translate([x, y, 0]) cylinder(r=fillet_radius, h=thickness);
    else cube([width, depth, thickness]);
    for (x = [width/4, 3*width/4], y = [depth/4, 3*depth/4])
        translate([x, y, -eps]) cylinder(d=hole_diameter, h=thickness + 2*eps);
}""",
}


def build_openscad_script(part):
    template = part["template"]
    values = parameters(template, part["params"])
    lines = ["// Dimensions in millimeters", "$fn = 64;", "eps = 0.001;"]
    lines.extend(f"{key} = {value};" for key, value in values.items())
    return ("\n".join([*lines, "", _SCAD_SOLIDS[template], ""])).encode("ascii")


def _truncate_text(text, limit=4000):
    if not text:
        return ""
    value = str(text)
    if len(value) <= limit:
        return value
    return value[: limit - 15] + "\n...[truncated]"


def _validate_output_target(output):
    if output.is_symlink() or output.resolve() != output:
        raise CadError(403, "path_forbidden", "Use a regular local export target.")
    if output.exists() and (not output.is_file() or output.stat().st_nlink != 1):
        raise CadError(403, "path_forbidden", "Use a regular local export target.")


def _sha256_file(path):
    digest = hashlib.sha256()
    size = 0
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            size += len(chunk)
            digest.update(chunk)
    return size, digest.hexdigest()


def openscad_plan(part, args, data_dir, workspace_root):
    script = build_openscad_script(part)
    name = args.get("filename", part["part_id"])
    path, root = destination(args.get("output_dir"), name, ".scad", data_dir, workspace_root)
    fmt = args.get("format", "stl")
    output, _ = destination(str(path.parent), path.stem, "." + fmt, data_dir, workspace_root)
    _validate_output_target(output)
    receipt = write_export(path, root, script, create_root=root == data_dir)
    return dict(receipt, part_id=part["part_id"], revision=part["revision"], units="mm",
                format=fmt, license=OPENSCAD_LICENSE, command=["openscad", "-o", str(output), str(path)])


def openscad_render(part, args, data_dir, workspace_root, openscad_bin, isolated_env):
    fmt = args.get("output_format", "stl")
    if fmt not in ("stl", "3mf", "png"):
        raise CadError(400, "invalid_format", "OpenSCAD output_format must be stl, 3mf, or png.")
    timeout_seconds = int(args.get("timeout_seconds", 120))
    script = build_openscad_script(part)
    default_dir = str(absolute_path(data_dir) / "exports" / part["part_id"])
    raw_dir = args.get("output_dir")
    target_dir = default_dir if raw_dir is None else raw_dir
    name = args.get("filename", part["part_id"])

    scad_path, root = destination(target_dir, name, ".scad", data_dir, workspace_root)
    output_path, _ = destination(str(scad_path.parent), scad_path.stem, "." + fmt, data_dir, workspace_root)
    _validate_output_target(output_path)

    write_export(scad_path, root, script, create_root=root == data_dir)

    render_env = dict(isolated_env)
    if fmt == "png" and not render_env.get("DISPLAY"):
        render_env.setdefault("QT_QPA_PLATFORM", "offscreen")

    command = [str(openscad_bin), "-o", str(output_path), str(scad_path)]
    try:
        proc = subprocess.run(
            command,
            cwd=str(scad_path.parent),
            env=render_env,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            shell=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise CadError(
            504,
            "render_timeout",
            f"OpenSCAD render timed out after {timeout_seconds} seconds.",
            scad_path=str(scad_path),
        ) from exc
    except OSError as exc:
        raise CadError(500, "render_failed", f"Failed to launch OpenSCAD: {exc}") from exc

    stdout = _truncate_text(proc.stdout)
    stderr = _truncate_text(proc.stderr)
    if proc.returncode != 0:
        raise CadError(
            422,
            "render_failed",
            f"OpenSCAD exited with status {proc.returncode}.",
            returncode=proc.returncode,
            stdout=stdout,
            stderr=stderr,
            scad_path=str(scad_path),
        )
    _validate_output_target(output_path)
    if not output_path.is_file():
        raise CadError(
            422,
            "render_failed",
            "OpenSCAD completed without producing an output file.",
            returncode=proc.returncode,
            stdout=stdout,
            stderr=stderr,
            scad_path=str(scad_path),
        )
    size_bytes, digest = _sha256_file(output_path)
    if size_bytes == 0:
        raise CadError(
            422,
            "render_failed",
            "OpenSCAD produced an empty output file.",
            returncode=proc.returncode,
            stdout=stdout,
            stderr=stderr,
            scad_path=str(scad_path),
        )
    return {
        "part_id": part["part_id"],
        "revision": part["revision"],
        "backend": "openscad",
        "executable": str(openscad_bin),
        "output_format": fmt,
        "format": fmt,
        "scad_path": str(scad_path),
        "path": str(output_path),
        "filename": output_path.name,
        "size_bytes": size_bytes,
        "sha256": digest,
        "returncode": proc.returncode,
        "stdout": stdout,
        "stderr": stderr,
        "command": command,
        "units": "mm",
    }


_CADQUERY_RUNNER = """import sys
script_path, out_path, fmt = sys.argv[1], sys.argv[2], sys.argv[3]
with open(script_path, "r", encoding="utf-8") as fh:
    source = fh.read()
namespace = {"__name__": "__main__"}
exec(compile(source, script_path, "exec"), namespace)
obj = namespace.get("result")
if obj is None:
    raise RuntimeError("CadQuery script did not assign a 'result' variable.")
import cadquery as cq
if fmt == "obj":
    shape = obj.val() if hasattr(obj, "val") else (obj.toCompound() if hasattr(obj, "toCompound") else obj)
    if hasattr(shape, "clean"):
        shape = shape.clean()
    try:
        verts, faces = shape.tessellate(0.05, 0.15)
    except TypeError:
        verts, faces = shape.tessellate(0.05)
    lines = ["# Rocko CAD Studio | units: mm", "o part"]
    for v in verts:
        coords = v.toTuple() if hasattr(v, "toTuple") else tuple(v)
        lines.append("v %.8f %.8f %.8f" % (coords[0], coords[1], coords[2]))
    for f in faces:
        lines.append("f %d %d %d" % (f[0] + 1, f[1] + 1, f[2] + 1))
    with open(out_path, "w", encoding="ascii") as out:
        out.write("\\n".join(lines) + "\\n")
elif fmt == "stl":
    cq.exporters.export(obj, out_path, exportType="STL")
elif fmt == "step":
    cq.exporters.export(obj, out_path, exportType="STEP")
else:
    raise ValueError("Unsupported output format: " + fmt)
"""


def _write_temp_text(tmp_root, prefix, suffix, text):
    tmp_root.mkdir(parents=True, exist_ok=True)
    if tmp_root.is_symlink():
        raise CadError(403, "path_forbidden", "Temporary runtime directory must not be a symlink.")
    path = tmp_root / f".{prefix}-{uuid4().hex}{suffix}"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    fd = os.open(path, flags, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    return path


def cadquery_execute(part, args, data_dir, workspace_root, venv_python, isolated_env, tmp_root):
    fmt = args.get("output_format", "stl")
    if fmt not in ("stl", "obj", "step"):
        raise CadError(400, "invalid_format", "CadQuery output_format must be stl, obj, or step.")
    timeout_seconds = int(args.get("timeout_seconds", 120))
    default_dir = str(absolute_path(data_dir) / "exports" / part["part_id"])
    raw_dir = args.get("output_dir")
    target_dir = default_dir if raw_dir is None else raw_dir
    name = args.get("filename", part["part_id"])

    output_path, root = destination(target_dir, name, "." + fmt, data_dir, workspace_root)
    _validate_output_target(output_path)

    # Create parent directory safely without following symlinks.
    with directory_handle(output_path.parent, root, create_root=root == data_dir):
        pass

    script_tmp = _write_temp_text(tmp_root, "cq-script", ".py", part["script"])
    runner_tmp = _write_temp_text(tmp_root, "cq-runner", ".py", _CADQUERY_RUNNER)
    try:
        try:
            proc = subprocess.run(
                [str(venv_python), str(runner_tmp), str(script_tmp), str(output_path), fmt],
                cwd=str(output_path.parent),
                env=isolated_env,
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                shell=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise CadError(
                504,
                "execution_timeout",
                f"CadQuery script execution timed out after {timeout_seconds} seconds.",
            ) from exc
        except OSError as exc:
            raise CadError(500, "execution_failed", f"Failed to launch CadQuery venv interpreter: {exc}") from exc
    finally:
        for temp_file in (script_tmp, runner_tmp):
            try:
                temp_file.unlink()
            except FileNotFoundError:
                pass

    stdout = _truncate_text(proc.stdout)
    stderr = _truncate_text(proc.stderr)
    if proc.returncode != 0:
        raise CadError(
            422,
            "execution_failed",
            f"CadQuery script exited with status {proc.returncode}.",
            returncode=proc.returncode,
            stdout=stdout,
            stderr=stderr,
        )
    _validate_output_target(output_path)
    if not output_path.is_file():
        raise CadError(
            422,
            "execution_failed",
            "CadQuery script completed without producing an output file.",
            returncode=proc.returncode,
            stdout=stdout,
            stderr=stderr,
        )
    size_bytes, digest = _sha256_file(output_path)
    if size_bytes == 0:
        raise CadError(
            422,
            "execution_failed",
            "CadQuery produced an empty output file.",
            returncode=proc.returncode,
            stdout=stdout,
            stderr=stderr,
        )
    return {
        "part_id": part["part_id"],
        "revision": part["revision"],
        "backend": "cadquery",
        "executable": str(venv_python),
        "output_format": fmt,
        "format": fmt,
        "path": str(output_path),
        "filename": output_path.name,
        "size_bytes": size_bytes,
        "sha256": digest,
        "returncode": proc.returncode,
        "stdout": stdout,
        "stderr": stderr,
        "units": "mm",
    }
