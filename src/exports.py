"""Deterministic mesh encoders and atomic writes beneath local export roots."""

from contextlib import contextmanager
import errno
import hashlib
import json
import math
import os
from pathlib import Path
import re
import selectors
import signal
import stat
import struct
import subprocess
from tempfile import TemporaryDirectory
import threading
import time
from uuid import uuid4

import csv
import io
import zipfile

from mesh import Mesh, _planetary_flange_dims, cadquery_shape, face_normal, parameters
from rocko_core import durable_io, safe_fs
from storage import CadError, absolute_path, clean_path, paths_equal


EXPORT_ROOTS = ()
O_NOFOLLOW_FLAG = getattr(os, "O_NOFOLLOW", 0)
MAX_SUBPROCESS_CAPTURE_BYTES = 65_536
PIPE_READ_CHUNK_BYTES = 16_384
MAX_MESH_JSON_BYTES = 64 * 1024 * 1024
FADV_THRESHOLD_BYTES = durable_io.LARGE_FILE_THRESHOLD_BYTES
_ANSI_RE = re.compile(r"\x1b(?:\[[0-9;?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _evict_page_cache(fd, size_bytes=None):
    if size_bytes is not None and size_bytes < FADV_THRESHOLD_BYTES:
        return
    durable_io.evict_page_cache(fd, min_bytes=FADV_THRESHOLD_BYTES)


def _ensure_safe_tmp_root(tmp_root):
    if tmp_root is None:
        raise CadError(400, "invalid_path", "An off-C: temporary directory (tmp_root) is required.")
    tmp_dir = absolute_path(tmp_root)
    if tmp_dir.is_symlink():
        raise CadError(403, "path_forbidden", "Temporary runtime directory must not be a symlink.")
    tmp_dir.mkdir(parents=True, exist_ok=True)
    if tmp_dir.is_symlink() or not tmp_dir.is_dir():
        raise CadError(403, "path_forbidden", "Temporary runtime directory must be a regular directory.")
    return tmp_dir


def _write_step(template, params, path):
    import cadquery as cq

    shape = cadquery_shape(template, params)
    if not shape.isValid() or not shape.Solids():
        raise ValueError("Expected a valid solid")
    cq.exporters.export(shape, str(path), exportType="STEP")


_STEP_RUNNER = """import json, sys
src, template, params, path = sys.argv[1:]
sys.path.insert(0, src)
from exports import _write_step
try:
    import cadquery
except Exception:
    sys.exit(3)
_write_step(template, json.loads(params), path)
"""


def encode_step(part, python=None, env=None, tmp_root=None):
    setup = "Run backend_install with backend='cadquery' and accept_license=True after reviewing the license."
    tmp_dir = _ensure_safe_tmp_root(tmp_root)
    try:
        with TemporaryDirectory(dir=str(tmp_dir)) as directory:
            path = Path(directory) / "part.step"
            if python is None:
                _write_step(part["template"], part["params"], path)
            else:
                proc = _run_subprocess_bounded(
                    [str(python), "-I", "-c", _STEP_RUNNER, str(Path(__file__).resolve().parent),
                     part["template"], json.dumps(part["params"]), str(path)],
                    cwd=directory, env=env, timeout_seconds=120)
                if proc.returncode == 3:
                    raise ImportError("CadQuery unavailable")
                proc.check_returncode()
            data = path.read_bytes()
            if not (data.startswith(b"ISO-10303-21;") and data.rstrip().endswith(b"END-ISO-10303-21;")
                    and b"HEADER;" in data and b"DATA;" in data and b"FILE_SCHEMA" in data
                    and re.search(rb"#\d+\s*=\s*\w*BREP\s*\(", data)):
                raise ValueError("Incomplete STEP solid")
            return data
    except CadError:
        raise
    except ImportError as exc:
        raise CadError(503, "backend_unavailable", "STEP requires CadQuery. " + setup,
                       backend="cadquery", hint=setup) from exc
    except subprocess.TimeoutExpired as exc:
        raise CadError(504, "execution_timeout", "STEP export exceeded 120 seconds.",
                       hint="Simplify the part and retry.") from exc
    except Exception as exc:
        raise CadError(422, "step_export_failed", "CadQuery could not export a valid STEP solid.",
                       backend="cadquery", hint="Check part dimensions and overlapping cuts, or export STL.") from exc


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


def encode_3mf(mesh, part_name="part"):
    """Encode a valid 3MF (3D Manufacturing Format) OPC ZIP package in millimeters."""
    safe_name = re.sub(r"[^A-Za-z0-9 _.-]", "_", str(part_name or "part"))[:80]
    content_types = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\n'
        '  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>\n'
        '  <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>\n'
        '</Types>\n'
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
        '  <Relationship Target="/3D/3dmodel.model" Id="rel0" '
        'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>\n'
        '</Relationships>\n'
    )
    vert_lines = [
        f'          <vertex x="{v[0]:.6f}" y="{v[1]:.6f}" z="{v[2]:.6f}"/>'
        for v in mesh.vertices
    ]
    tri_lines = [
        f'          <triangle v1="{f[0]}" v2="{f[1]}" v3="{f[2]}"/>'
        for f in mesh.faces
    ]
    model_xml = "\n".join([
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<model unit="millimeter" xml:lang="en-US" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">',
        f'  <metadata name="Title">{safe_name}</metadata>',
        '  <metadata name="Application">Rocko CAD Studio 0.5.0</metadata>',
        '  <resources>',
        '    <object id="1" type="model">',
        '      <mesh>',
        '        <vertices>',
        *vert_lines,
        '        </vertices>',
        '        <triangles>',
        *tri_lines,
        '        </triangles>',
        '      </mesh>',
        '    </object>',
        '  </resources>',
        '  <build>',
        '    <item objectid="1"/>',
        '  </build>',
        '</model>',
        "",
    ])
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types.encode("utf-8"))
        zf.writestr("_rels/.rels", rels.encode("utf-8"))
        zf.writestr("3D/3dmodel.model", model_xml.encode("utf-8"))
    return buf.getvalue()


def encode_bom_csv(report):
    """Serialize a BOM report into RFC-4180 CSV bytes compatible with rocko-data-studio."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow([
        "source", "material", "process", "density_g_cm3", "cost_per_kg_usd",
        "quantity", "solid_volume_cm3", "effective_volume_cm3",
        "unit_weight_g", "total_weight_g", "unit_cost_usd", "total_cost_usd",
        "print_time_minutes", "print_time_formatted", "nozzle_temp_c", "bed_temp_c",
    ])
    for row in report.get("material_comparison", []):
        writer.writerow([
            report.get("source", ""),
            row.get("material", ""),
            row.get("process", ""),
            row.get("density_g_cm3", ""),
            row.get("cost_per_kg_usd", ""),
            report.get("quantity", 1),
            report.get("solid_volume_cm3", ""),
            row.get("effective_volume_cm3", ""),
            row.get("unit_weight_g", ""),
            row.get("total_weight_g", ""),
            row.get("unit_cost_usd", ""),
            row.get("total_cost_usd", ""),
            row.get("print_time_minutes", ""),
            row.get("print_time_formatted", ""),
            row.get("nozzle_temp_c", ""),
            row.get("bed_temp_c", ""),
        ])
    return buf.getvalue().encode("utf-8")


def destination(output_dir, filename, suffix, data_dir, workspace_root):
    data_root = absolute_path(data_dir)
    default = data_root / "exports"
    workspace = absolute_path(workspace_root) if workspace_root is not None else None
    roots = (data_root,) + ((workspace,) if workspace is not None else ())
    directory = default if output_dir is None else clean_path(output_dir)
    if not directory.is_absolute():
        directory = (workspace or default) / directory
    candidates = [
        root for root in roots
        if root != Path(root.anchor or "/") and directory.is_relative_to(root)
    ]
    if not candidates:
        raise CadError(403, "path_forbidden", "The export directory is outside the allowed roots.")
    root = max(candidates, key=lambda item: len(item.parts))
    if not isinstance(filename, str) or not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,95}", filename):
        raise CadError(400, "invalid_filename", "Use a plain export filename with letters, digits, dots, dashes or underscores.")
    name = filename if filename.lower().endswith(suffix) else filename + suffix
    path = directory / name
    clean_path(path)
    return path, root


def _ensure_no_symlink_chain(directory, root, *, create_root=False):
    parts = directory.parts
    if not parts:
        raise CadError(403, "path_forbidden", "Export directories must be real directories.")
    cursor = Path(parts[0])
    for segment in parts[1:]:
        cursor = cursor / segment
        if safe_fs.is_symlink_or_reparse(cursor):
            raise CadError(403, "path_forbidden", "Export directories must be real directories.")
        if cursor.is_relative_to(root) and (not paths_equal(cursor, root) or create_root):
            try:
                cursor.mkdir(exist_ok=True)
            except FileExistsError:
                pass
        if safe_fs.is_symlink_or_reparse(cursor) or not cursor.is_dir() or not paths_equal(cursor.resolve(), cursor):
            raise CadError(403, "path_forbidden", "Export directories must be real directories.")
    return cursor


@contextmanager
def directory_handle(directory, root, *, create_root=False):
    """Walk with no-follow directory handles so symlinks cannot redirect writes."""
    if os.name == "nt" or not hasattr(os, "O_DIRECTORY") or not hasattr(os, "O_NOFOLLOW"):
        yield _ensure_no_symlink_chain(directory, root, create_root=create_root)
        return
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
        if isinstance(directory, Path):
            target = directory / path.name
            if safe_fs.is_symlink_or_reparse(target):
                raise CadError(403, "path_forbidden", "Export target must be a regular file.")
            if target.exists():
                destination_stat = target.lstat()
                if not stat.S_ISREG(destination_stat.st_mode):
                    raise CadError(403, "path_forbidden", "Export target must be a regular file.")
            temporary = directory / (".cad-" + uuid4().hex + ".tmp")
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | O_NOFOLLOW_FLAG
            descriptor = os.open(temporary, flags, 0o600)
            try:
                with os.fdopen(descriptor, "wb") as handle:
                    handle.write(data)
                    handle.flush()
                    os.fsync(handle.fileno())
                    _evict_page_cache(handle.fileno(), len(data))
                os.replace(temporary, target)
            finally:
                try:
                    temporary.unlink()
                except FileNotFoundError:
                    pass
        else:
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
                    _evict_page_cache(handle.fileno(), len(data))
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
    "planetary_flange": """difference() {
    union() {
        cylinder(r=r_flange, h=h_flange);
        cylinder(r=r_root, h=z_fin_top);
        translate([0, 0, z_fin_top]) cylinder(r=r_upper_step, h=z_step_top - z_fin_top);
        translate([0, 0, z_step_top]) cylinder(r=r_pilot, h=height - z_step_top);
        for (i = [0 : fin_count - 1])
            rotate([0, 0, i * 360 / fin_count])
                translate([r_root - 1.0, -1.7, z_fin_bot])
                    cube([fin_depth + 1.4, 3.4, z_fin_top - z_fin_bot]);
    }
    translate([0, 0, -eps]) cylinder(r=r_bore, h=height + 2*eps);
    translate([0, 0, -eps]) cylinder(r=r_bearing_seat, h=z_seat_top + eps);
    rotate([0, 0, 126])
        translate([r_bore - kw_depth, -2.1, z_bore_taper_top])
            cube([kw_depth * 2.0, 4.2, height - z_bore_taper_top + eps]);
    for (k = [0 : bolt_holes - 1])
        rotate([0, 0, (k + 0.5) * 360 / bolt_holes]) {
            translate([r_bolt, 0, -eps])
                cylinder(r=r_bolt_hole, h=h_flange + 2*eps);
            translate([r_bolt, 0, h_flange - csk_depth])
                cylinder(r1=r_bolt_hole, r2=r_csk, h=csk_depth + eps);
        }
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
    if template == "planetary_flange":
        d = _planetary_flange_dims(values)
        for k in (
            "r_flange", "h_flange", "r_root", "z_fin_bot", "z_fin_top", "fin_depth",
            "r_upper_step", "z_step_top", "r_pilot", "r_bore", "r_bearing_seat",
            "z_seat_top", "kw_depth", "z_bore_taper_top", "r_bolt", "r_bolt_hole",
            "r_csk", "csk_depth",
        ):
            lines.append(f"{k} = {round(float(d[k]), 6)};")
    return ("\n".join([*lines, "", _SCAD_SOLIDS[template], ""])).encode("ascii")


def _truncate_text(text, limit=4000):
    if not text:
        return ""
    value = _CTRL_RE.sub("", _ANSI_RE.sub("", str(text)))
    max_bytes = max(32, int(limit))
    encoded = value.encode("utf-8", errors="replace")
    if len(encoded) <= max_bytes:
        return value
    suffix = "\n...[truncated]"
    budget = max(0, max_bytes - len(suffix.encode("utf-8")))
    return encoded[:budget].decode("utf-8", errors="ignore") + suffix


def _validate_output_target(output):
    if output.is_symlink() or not paths_equal(output.resolve(), output):
        raise CadError(403, "path_forbidden", "Use a regular local export target.")
    if output.exists() and (not output.is_file() or output.stat().st_nlink != 1):
        raise CadError(403, "path_forbidden", "Use a regular local export target.")


def _append_bounded(buf, chunk, limit):
    if not chunk:
        return False
    remaining = limit - len(buf)
    if remaining <= 0:
        return True
    if len(chunk) <= remaining:
        buf.extend(chunk)
        return False
    buf.extend(chunk[:remaining])
    return True


def _kill_process_tree(proc):
    if os.name != "nt":
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            try:
                proc.kill()
            except OSError:
                pass
    else:
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                shell=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
            )
        except (OSError, subprocess.SubprocessError):
            pass
        try:
            proc.kill()
        except OSError:
            pass
    try:
        proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        pass


def _run_subprocess_bounded(command, *, cwd, env, timeout_seconds, max_capture_bytes=MAX_SUBPROCESS_CAPTURE_BYTES):
    cap = max(1, int(max_capture_bytes))
    deadline = time.monotonic() + max(0.05, float(timeout_seconds))
    popen_kwargs = dict(
        cwd=str(cwd),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        shell=False,
    )
    if os.name != "nt":
        popen_kwargs["start_new_session"] = True
    elif hasattr(subprocess, "CREATE_NEW_PROCESS_GROUP"):
        popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP

    proc = subprocess.Popen(command, **popen_kwargs)
    out_buf = bytearray()
    err_buf = bytearray()
    out_trunc = False
    err_trunc = False
    timed_out = False

    if os.name != "nt":
        sel = selectors.DefaultSelector()
        try:
            for stream, tag in ((proc.stdout, "out"), (proc.stderr, "err")):
                if stream is not None:
                    os.set_blocking(stream.fileno(), False)
                    sel.register(stream, selectors.EVENT_READ, tag)
            while sel.get_map():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    timed_out = True
                    break
                events = sel.select(timeout=remaining)
                if not events:
                    if time.monotonic() >= deadline:
                        timed_out = True
                        break
                    continue
                for key, _mask in events:
                    stream = key.fileobj
                    try:
                        chunk = os.read(stream.fileno(), PIPE_READ_CHUNK_BYTES)
                    except BlockingIOError:
                        continue
                    except OSError:
                        chunk = b""
                    if not chunk:
                        sel.unregister(stream)
                        try:
                            stream.close()
                        except OSError:
                            pass
                        continue
                    if key.data == "out":
                        if _append_bounded(out_buf, chunk, cap):
                            out_trunc = True
                    else:
                        if _append_bounded(err_buf, chunk, cap):
                            err_trunc = True
            if not timed_out:
                remaining = max(0.0, deadline - time.monotonic())
                try:
                    proc.wait(timeout=remaining)
                except subprocess.TimeoutExpired:
                    timed_out = True
            if timed_out:
                _kill_process_tree(proc)
        finally:
            for key in list(sel.get_map().values()):
                try:
                    sel.unregister(key.fileobj)
                except Exception:
                    pass
            sel.close()
            for stream in (proc.stdout, proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass
            if proc.poll() is None:
                _kill_process_tree(proc)
    else:
        trunc_flags = {"out": False, "err": False}

        def _drain(stream, buf, flag_key):
            try:
                while True:
                    chunk = stream.read(PIPE_READ_CHUNK_BYTES)
                    if not chunk:
                        break
                    if _append_bounded(buf, chunk, cap):
                        trunc_flags[flag_key] = True
            except OSError:
                pass
            finally:
                try:
                    stream.close()
                except OSError:
                    pass

        t_out = threading.Thread(target=_drain, args=(proc.stdout, out_buf, "out"), daemon=True)
        t_err = threading.Thread(target=_drain, args=(proc.stderr, err_buf, "err"), daemon=True)
        t_out.start()
        t_err.start()
        try:
            remaining = max(0.0, deadline - time.monotonic())
            try:
                proc.wait(timeout=remaining)
            except subprocess.TimeoutExpired:
                timed_out = True
                _kill_process_tree(proc)
            for thread in (t_out, t_err):
                join_timeout = max(0.05, deadline - time.monotonic()) if not timed_out else 0.5
                thread.join(timeout=join_timeout)
                if thread.is_alive() and not timed_out:
                    timed_out = True
                    _kill_process_tree(proc)
                    thread.join(timeout=0.5)
        finally:
            if proc.poll() is None:
                _kill_process_tree(proc)
            for stream in (proc.stdout, proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass
        out_trunc = trunc_flags["out"]
        err_trunc = trunc_flags["err"]

    stdout = bytes(out_buf).decode("utf-8", errors="replace")
    stderr = bytes(err_buf).decode("utf-8", errors="replace")
    if out_trunc:
        stdout += "\n...[truncated]"
    if err_trunc:
        stderr += "\n...[truncated]"
    if timed_out:
        raise subprocess.TimeoutExpired(command, timeout_seconds, output=stdout, stderr=stderr)
    return subprocess.CompletedProcess(command, proc.returncode, stdout, stderr)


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
        _evict_page_cache(handle.fileno(), size)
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


def openscad_render(part, args, data_dir, workspace_root, openscad_bin, isolated_env, tmp_root=None):
    fmt = args.get("output_format", "stl")
    if fmt not in ("stl", "3mf", "png"):
        raise CadError(400, "invalid_format", "OpenSCAD output_format must be stl, 3mf, or png.")
    timeout_seconds = int(args.get("timeout_seconds", 120))
    data_dir_abs = absolute_path(data_dir)
    tmp_dir = _ensure_safe_tmp_root(tmp_root if tmp_root is not None else (data_dir_abs / "runtime" / ".tmp"))
    script = build_openscad_script(part)
    default_dir = str(data_dir_abs / "exports" / part["part_id"])
    raw_dir = args.get("output_dir")
    target_dir = default_dir if raw_dir is None else raw_dir
    name = args.get("filename", part["part_id"])

    scad_path, root = destination(target_dir, name, ".scad", data_dir_abs, workspace_root)
    output_path, _ = destination(str(scad_path.parent), scad_path.stem, "." + fmt, data_dir_abs, workspace_root)
    _validate_output_target(output_path)

    write_export(scad_path, root, script, create_root=paths_equal(root, data_dir_abs))

    render_env = dict(isolated_env)
    if fmt == "png" and not render_env.get("DISPLAY"):
        render_env.setdefault("QT_QPA_PLATFORM", "offscreen")

    public_command = [str(openscad_bin), "-o", str(output_path), str(scad_path)]
    with TemporaryDirectory(dir=str(tmp_dir)) as work_dir:
        staged_out = Path(work_dir) / f"render.{fmt}"
        command = [str(openscad_bin), "-o", str(staged_out), str(scad_path)]
        try:
            proc = _run_subprocess_bounded(
                command,
                cwd=work_dir,
                env=render_env,
                timeout_seconds=timeout_seconds,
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
        if staged_out.is_symlink() or not staged_out.is_file():
            raise CadError(
                422,
                "render_failed",
                "OpenSCAD completed without producing an output file.",
                returncode=proc.returncode,
                stdout=stdout,
                stderr=stderr,
                scad_path=str(scad_path),
            )
        data = staged_out.read_bytes()
        if not data:
            raise CadError(
                422,
                "render_failed",
                "OpenSCAD produced an empty output file.",
                returncode=proc.returncode,
                stdout=stdout,
                stderr=stderr,
                scad_path=str(scad_path),
            )
    receipt = write_export(output_path, root, data, create_root=paths_equal(root, data_dir_abs))
    return {
        "part_id": part["part_id"],
        "revision": part["revision"],
        "backend": "openscad",
        "executable": str(openscad_bin),
        "output_format": fmt,
        "format": fmt,
        "scad_path": str(scad_path),
        "path": receipt["path"],
        "filename": receipt["filename"],
        "size_bytes": receipt["size_bytes"],
        "sha256": receipt["sha256"],
        "returncode": proc.returncode,
        "stdout": stdout,
        "stderr": stderr,
        "command": public_command,
        "units": "mm",
    }


_CADQUERY_RUNNER = """import sys
script_path, out_path, fmt = sys.argv[1], sys.argv[2], sys.argv[3]
with open(script_path, "r", encoding="utf-8") as fh:
    source = fh.read()

_SAFE_MODULES = frozenset({"cadquery", "math"})
_real_import = __import__


def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    if level != 0 or name not in _SAFE_MODULES:
        raise ImportError(f"Module '{name}' is not allowed in the CadQuery modeling sandbox.")
    for item in (fromlist or ()):
        if not isinstance(item, str) or item.startswith("_") or "__" in item:
            raise ImportError(f"Import attribute '{item}' is not allowed in the CadQuery modeling sandbox.")
    return _real_import(name, globals, locals, fromlist, 0)


_SAFE_BUILTINS = {
    "abs": abs,
    "all": all,
    "any": any,
    "bool": bool,
    "dict": dict,
    "enumerate": enumerate,
    "float": float,
    "int": int,
    "len": len,
    "list": list,
    "max": max,
    "min": min,
    "range": range,
    "round": round,
    "set": set,
    "sum": sum,
    "tuple": tuple,
    "zip": zip,
    "True": True,
    "False": False,
    "None": None,
    "__import__": _safe_import,
}

namespace = {"__name__": "__main__", "__builtins__": _SAFE_BUILTINS}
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
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | O_NOFOLLOW_FLAG
    fd = os.open(path, flags, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    return path


def run_venv_mesh_evaluate(backend, template, params, venv_python, isolated_env, tmp_root, src_root, timeout_seconds=60):
    """Run cadquery/manifold3d tessellation inside the isolated CadQuery venv."""
    tmp_dir = _ensure_safe_tmp_root(tmp_root)
    eval_script = (
        "import json, sys\n"
        "src_root, backend, template, params_json, out_path = sys.argv[1:6]\n"
        "sys.path.insert(0, src_root)\n"
        "import mesh\n"
        "params = json.loads(params_json)\n"
        "fn = mesh.cadquery_mesh if backend == 'cadquery' else mesh.manifold_mesh\n"
        "geom = fn(template, params)\n"
        "with open(out_path, 'w', encoding='utf-8') as fh:\n"
        "    json.dump({'vertices': geom.vertices, 'faces': geom.faces}, fh)\n"
    )
    with TemporaryDirectory(dir=str(tmp_dir)) as work_dir:
        work_path = Path(work_dir)
        runner_tmp = _write_temp_text(work_path, "mesh-eval", ".py", eval_script)
        mesh_out = work_path / "mesh.json"
        proc = _run_subprocess_bounded(
            [str(venv_python), "-I", str(runner_tmp), str(src_root), backend, template,
             json.dumps(params), str(mesh_out)],
            cwd=work_dir,
            env=isolated_env,
            timeout_seconds=timeout_seconds,
        )
        if proc.returncode != 0:
            raise RuntimeError(_truncate_text(proc.stderr or proc.stdout, 600))
        if mesh_out.is_symlink() or not mesh_out.is_file():
            raise RuntimeError("Mesh evaluation completed without writing geometry output.")
        if mesh_out.stat().st_size > MAX_MESH_JSON_BYTES:
            raise RuntimeError("Evaluated mesh JSON exceeds maximum size budget.")
        payload = json.loads(mesh_out.read_text(encoding="utf-8"))
    result_mesh = Mesh()
    result_mesh.vertices = [tuple(float(v) for v in pt) for pt in payload["vertices"]]
    result_mesh.faces = [tuple(int(i) for i in f) for f in payload["faces"]]
    return result_mesh


def cadquery_execute(part, args, data_dir, workspace_root, venv_python, isolated_env, tmp_root):
    fmt = args.get("output_format", "stl")
    if fmt not in ("stl", "obj", "step"):
        raise CadError(400, "invalid_format", "CadQuery output_format must be stl, obj, or step.")
    timeout_seconds = int(args.get("timeout_seconds", 120))
    data_dir_abs = absolute_path(data_dir)
    tmp_dir = _ensure_safe_tmp_root(tmp_root)
    default_dir = str(data_dir_abs / "exports" / part["part_id"])
    raw_dir = args.get("output_dir")
    target_dir = default_dir if raw_dir is None else raw_dir
    name = args.get("filename", part["part_id"])

    output_path, root = destination(target_dir, name, "." + fmt, data_dir_abs, workspace_root)
    _validate_output_target(output_path)

    with TemporaryDirectory(dir=str(tmp_dir)) as work_dir:
        work_path = Path(work_dir)
        script_tmp = _write_temp_text(work_path, "cq-script", ".py", part["script"])
        runner_tmp = _write_temp_text(work_path, "cq-runner", ".py", _CADQUERY_RUNNER)
        staged_out = work_path / f"output.{fmt}"
        try:
            proc = _run_subprocess_bounded(
                [str(venv_python), "-I", str(runner_tmp), str(script_tmp), str(staged_out), fmt],
                cwd=work_dir,
                env=isolated_env,
                timeout_seconds=timeout_seconds,
            )
        except subprocess.TimeoutExpired as exc:
            raise CadError(
                504,
                "execution_timeout",
                f"CadQuery script execution timed out after {timeout_seconds} seconds.",
            ) from exc
        except OSError as exc:
            raise CadError(500, "execution_failed", f"Failed to launch CadQuery venv interpreter: {exc}") from exc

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
        if staged_out.is_symlink() or not staged_out.is_file():
            raise CadError(
                422,
                "execution_failed",
                "CadQuery script completed without producing an output file.",
                returncode=proc.returncode,
                stdout=stdout,
                stderr=stderr,
            )
        data = staged_out.read_bytes()
        if not data:
            raise CadError(
                422,
                "execution_failed",
                "CadQuery produced an empty output file.",
                returncode=proc.returncode,
                stdout=stdout,
                stderr=stderr,
            )

    receipt = write_export(output_path, root, data, create_root=paths_equal(root, data_dir_abs))
    return {
        "part_id": part["part_id"],
        "revision": part["revision"],
        "backend": "cadquery",
        "executable": str(venv_python),
        "output_format": fmt,
        "format": fmt,
        "path": receipt["path"],
        "filename": receipt["filename"],
        "size_bytes": receipt["size_bytes"],
        "sha256": receipt["sha256"],
        "returncode": proc.returncode,
        "stdout": stdout,
        "stderr": stderr,
        "units": "mm",
    }
