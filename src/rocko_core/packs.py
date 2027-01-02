"""Optional pack catalog reader (metadata-only; never imports heavyweight dependencies)."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import shutil
from typing import Any

from . import safe_fs

_MODULE_PROBES = {
    "cadquery": "cadquery",
    "ocp": "OCP",
    "ezdxf": "ezdxf",
}

_CLI_PROBES = {
    "openscad": ("openscad",),
    "freecad": ("freecadcmd", "FreeCADCmd"),
    "orcaslicer": ("orca-slicer", "orcaslicer", "OrcaSlicer"),
    "prusaslicer": ("prusa-slicer", "prusaslicer", "PrusaSlicer"),
}


def load_packs_catalog(app_root: Path) -> dict[str, Any]:
    """Read rocko-packs.json cleanly without importing optional pack code."""
    catalog_path = app_root / "rocko-packs.json"
    if not catalog_path.is_file() or safe_fs.is_symlink_or_reparse(catalog_path):
        return {
            "schema_version": 1,
            "suite_id": "rocko-cad-suite",
            "host_app_id": "rocko-cad-studio",
            "packs": [],
        }
    try:
        doc = json.loads(catalog_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {
            "schema_version": 1,
            "suite_id": "rocko-cad-suite",
            "host_app_id": "rocko-cad-studio",
            "packs": [],
        }
    return doc if isinstance(doc, dict) else {"schema_version": 1, "packs": []}


def probe_optional_pack_available(pack_id: str, data_dir: Path, *, engines: dict[str, Any] | None = None) -> bool:
    """Check whether an optional pack is actually ready (aligning with backends.py when supplied)."""
    if isinstance(engines, dict) and pack_id in engines:
        return bool(engines[pack_id].get("ready"))
    rt_folder = data_dir / "runtime" / pack_id
    try:
        if rt_folder.is_dir() and not safe_fs.is_symlink_or_reparse(rt_folder):
            receipt_file = rt_folder / "install.json"
            if receipt_file.is_file() and not safe_fs.is_symlink_or_reparse(receipt_file):
                rec = json.loads(receipt_file.read_text(encoding="utf-8"))
                if isinstance(rec, dict) and rec.get("status") == "installed" and rec.get("verified") is True:
                    exe = rec.get("executable")
                    if exe and Path(exe).is_file() and not safe_fs.is_c_drive_string(str(exe)):
                        return True
    except (OSError, ValueError):
        pass

    mod_name = _MODULE_PROBES.get(pack_id)
    if mod_name:
        try:
            if importlib.util.find_spec(mod_name) is not None:
                return True
        except (ImportError, ValueError):
            pass

    cli_names = _CLI_PROBES.get(pack_id, ())
    for name in cli_names:
        found = shutil.which(name)
        if not found or safe_fs.is_c_drive_string(found):
            continue
        try:
            resolved = Path(found).resolve()
            if not safe_fs.is_c_drive_path(resolved):
                return True
        except OSError:
            continue
    return False


def summarize_packs(app_root: Path, data_dir: Path, *, engines: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Return bounded status summary of all optional packs declared in rocko-packs.json."""
    catalog = load_packs_catalog(app_root)
    out: list[dict[str, Any]] = []
    for entry in catalog.get("packs") or []:
        if not isinstance(entry, dict):
            continue
        pid = str(entry.get("pack_id") or "")
        if not pid:
            continue
        avail = probe_optional_pack_available(pid, data_dir, engines=engines)
        out.append({
            "pack_id": pid,
            "name": str(entry.get("name") or pid),
            "group": str(entry.get("group") or "cad"),
            "license": str(entry.get("license") or "unknown"),
            "license_badge": str(entry.get("license_badge") or "unverified"),
            "license_review": str(entry.get("license_review") or "pending"),
            "repository": str(entry.get("repository") or ""),
            "storage_subpath": str(entry.get("storage_subpath") or f"runtime/{pid}"),
            "default_enabled": bool(entry.get("default_enabled", False)),
            "available": avail,
            "capabilities": list(entry.get("capabilities") or []),
        })
    return out
