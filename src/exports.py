"""Deterministic mesh encoders and atomic writes beneath local export roots."""

from contextlib import contextmanager
import hashlib
import math
import os
from pathlib import Path
import re
import stat
import struct
from uuid import uuid4

from mesh import face_normal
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
            except NotADirectoryError as exc:
                raise CadError(403, "path_forbidden", "Export directories must be real directories.") from exc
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
