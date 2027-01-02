"""Dual-encoding stdout budgeting, ANSI/control stripping, and non-finite float rejection."""
from __future__ import annotations

import json
import math
import re
from typing import Any

DEFAULT_MAX_STDOUT_BYTES = 35_000
HARD_MAX_STDOUT_BYTES = 36_000
TARGET_STDOUT_BYTES = 34_000

_ANSI_OSC_RE = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
_ANSI_CSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_ANSI_SINGLE_RE = re.compile(r"\x1b[@-Z\\-_]")
_DISALLOWED_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")


def strip_control_text(text: str) -> str:
    """Strip ANSI escape codes and disallowed control characters (preserves \\n and \\t)."""
    if not text:
        return ""
    cleaned = _ANSI_OSC_RE.sub("", text)
    cleaned = _ANSI_CSI_RE.sub("", cleaned)
    cleaned = _ANSI_SINGLE_RE.sub("", cleaned)
    cleaned = cleaned.replace("\r\n", "\n").replace("\r", "\n")
    return _DISALLOWED_CTRL_RE.sub("", cleaned)


def sanitize_payload(value: Any, *, reject_nonfinite: bool = True) -> Any:
    """Recursively strip ANSI/control chars from strings and reject NaN/Inf floats."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            if reject_nonfinite:
                raise ValueError(f"Non-finite float value not allowed in JSON output: {value!r}")
            return 0.0
        return value
    if isinstance(value, str):
        return strip_control_text(value)
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            sk = strip_control_text(str(k))
            out[sk] = sanitize_payload(v, reject_nonfinite=reject_nonfinite)
        return out
    if isinstance(value, (list, tuple)):
        return [sanitize_payload(item, reject_nonfinite=reject_nonfinite) for item in value]
    return strip_control_text(str(value))


def measure_dual_json_bytes(obj: Any, *, include_newline: bool = True) -> tuple[int, int]:
    """Return worst-case (ascii_bytes, utf8_bytes) for strict JSON serialization.

    Uses standard JSON separators (worst-case larger than compact separators) so both
    compact and standard host serializers stay strictly within budget.
    """
    extra = 1 if include_newline else 0
    a_raw = json.dumps(obj, ensure_ascii=True, allow_nan=False).encode("utf-8")
    u_raw = json.dumps(obj, ensure_ascii=False, allow_nan=False).encode("utf-8")
    return len(a_raw) + extra, len(u_raw) + extra


def worst_case_json_bytes(obj: Any, *, include_newline: bool = True) -> int:
    a_len, u_len = measure_dual_json_bytes(obj, include_newline=include_newline)
    return max(a_len, u_len)


def truncate_string_dual_bytes(text: str, max_bytes: int, *, from_tail: bool = False) -> str:
    """Truncate a string so both ASCII-escaped and UTF-8 JSON encodings fit within max_bytes."""
    clean = strip_control_text(text)
    if max_bytes <= 0 or not clean:
        return ""
    if worst_case_json_bytes(clean, include_newline=False) <= max_bytes:
        return clean
    marker = "...[truncated]\n" if from_tail else "\n...[truncated]"
    if worst_case_json_bytes(marker, include_newline=False) >= max_bytes:
        return ""
    lo, hi = 0, len(clean)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        cand = (marker + clean[-mid:]) if from_tail else (clean[:mid] + marker)
        if worst_case_json_bytes(cand, include_newline=False) <= max_bytes:
            lo = mid
        else:
            hi = mid - 1
    if lo == 0:
        return marker if from_tail else ""
    return (marker + clean[-lo:]) if from_tail else (clean[:lo] + marker)


def paginate_records(
    records: list[Any], *, max_bytes: int = TARGET_STDOUT_BYTES, overhead_bytes: int = 512
) -> tuple[list[Any], bool]:
    """Return complete records that fit within max_bytes in both JSON encodings."""
    budget = max(256, max_bytes - overhead_bytes)
    used = 0
    kept: list[Any] = []
    for item in records:
        item_bytes = worst_case_json_bytes(item, include_newline=False) + 2
        if kept and used + item_bytes > budget:
            return kept, True
        kept.append(item)
        used += item_bytes
    return kept, False


def enforce_response_budget(
    payload: dict[str, Any],
    *,
    max_bytes: int = DEFAULT_MAX_STDOUT_BYTES,
) -> dict[str, Any]:
    """Sanitize payload, reject NaN/Inf, and ensure dual-encoding size <= max_bytes."""
    clean = sanitize_payload(payload, reject_nonfinite=True)
    if worst_case_json_bytes(clean) <= max_bytes:
        return clean

    # Progressively trim verbose diagnostic text fields before touching structured lists.
    for field_name, cap in (
        ("stdout", 1200),
        ("stderr", 1200),
        ("logs", 1200),
        ("script_preview", 1200),
        ("svg_preview", 8000),
        ("csv_preview", 4000),
    ):
        if isinstance(clean.get(field_name), str):
            clean[field_name] = truncate_string_dual_bytes(clean[field_name], cap, from_tail=(field_name in ("stdout", "stderr", "logs")))
            if worst_case_json_bytes(clean) <= max_bytes:
                return clean

    if isinstance(clean.get("error"), dict):
        if isinstance(clean["error"].get("message"), str):
            clean["error"]["message"] = truncate_string_dual_bytes(clean["error"]["message"], 1200)
        for sub in ("stdout", "stderr"):
            if isinstance(clean["error"].get(sub), str):
                clean["error"][sub] = truncate_string_dual_bytes(clean["error"][sub], 600, from_tail=True)
        if worst_case_json_bytes(clean) <= max_bytes:
            return clean

    # Trim inline preview arrays cleanly without splitting records.
    for list_key in (
        "preview_segments",
        "layers",
        "warnings",
        "diagnostics",
        "constraint_diagnostics",
        "collisions",
        "components",
        "mates",
        "features",
        "entities",
        "constraints",
    ):
        val = clean.get(list_key)
        if isinstance(val, list) and len(val) > 1:
            trimmed = False
            while len(val) > 1 and worst_case_json_bytes(clean) > max_bytes:
                val.pop()
                trimmed = True
            if trimmed:
                clean["truncated"] = True
                if list_key == "layers":
                    clean["layers_has_more"] = True
            if worst_case_json_bytes(clean) <= max_bytes:
                return clean

    # Also trim nested collection lists cleanly (down to 0 items if needed so mutations never 413 post-commit)
    for nested_parent in ("assembly", "interference", "inspection", "regeneration", "sketch", "solve"):
        sub = clean.get(nested_parent)
        if isinstance(sub, dict):
            # Drop duplicated solved sub-object inside sketch when top-level solve already exists
            if nested_parent == "sketch" and "solved" in sub and worst_case_json_bytes(clean) > max_bytes:
                sub.pop("solved", None)
                sub["truncated"] = True
                if worst_case_json_bytes(clean) <= max_bytes:
                    return clean
            for list_key in (
                "preview_segments",
                "layers",
                "collisions",
                "components",
                "mates",
                "feature_states",
                "constraint_diagnostics",
                "conflicting_constraints",
                "redundant_constraints",
                "constraints",
                "entities",
                "warnings",
            ):
                val = sub.get(list_key)
                if isinstance(val, list) and len(val) > 0:
                    trimmed = False
                    while len(val) > 0 and worst_case_json_bytes(clean) > max_bytes:
                        val.pop()
                        trimmed = True
                    if trimmed:
                        sub["truncated"] = True
                        if list_key == "layers":
                            sub["layers_has_more"] = True
                    if worst_case_json_bytes(clean) <= max_bytes:
                        return clean

    # Final graceful trim on top-level arrays down to empty with truncated=True before 413
    for list_key in (
        "preview_segments",
        "layers",
        "constraint_diagnostics",
        "collisions",
        "components",
        "mates",
        "features",
        "entities",
        "constraints",
        "warnings",
    ):
        val = clean.get(list_key)
        if isinstance(val, list) and len(val) > 0:
            while len(val) > 0 and worst_case_json_bytes(clean) > max_bytes:
                val.pop()
            clean["truncated"] = True
            if list_key == "layers":
                clean["layers_has_more"] = True
            if worst_case_json_bytes(clean) <= max_bytes:
                return clean

    return {
        "ok": False,
        "status": 413,
        "error": {
            "code": "response_too_large",
            "message": "The response exceeds the dual-encoding JSON size budget.",
            "status": 413,
        },
    }
