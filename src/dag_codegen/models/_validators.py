"""Shared validation helpers for data contracts."""

from __future__ import annotations

import re
from pathlib import PurePosixPath

_WINDOWS_DRIVE_RE = re.compile(r"^[a-zA-Z]:")
_IDENTIFIER_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_.:-]*$")


def normalize_safe_relative_path(raw_path: str) -> str:
    """Validate and normalize a logical artifact path to POSIX relative form.

    Rejects empty paths, absolute paths (POSIX or Windows drive/UNC), null bytes,
    and any parent-directory traversal (`..`) segment.
    """
    if not isinstance(raw_path, str):
        raise ValueError("Path must be a string")
    if "\x00" in raw_path:
        raise ValueError(f"Path contains null byte: {raw_path!r}")

    candidate = raw_path.strip().replace("\\", "/")
    if not candidate:
        raise ValueError("Path must not be empty")
    if candidate.startswith("/") or candidate.startswith("//"):
        raise ValueError(f"Absolute or UNC path is not allowed: {raw_path!r}")
    if _WINDOWS_DRIVE_RE.match(candidate):
        raise ValueError(f"Windows drive path is not allowed: {raw_path!r}")

    parts = [p for p in candidate.split("/") if p not in ("", ".")]
    if not parts:
        raise ValueError(f"Path resolves to empty/current directory: {raw_path!r}")
    if any(part == ".." for part in parts):
        raise ValueError(f"Path traversal ('..') is not allowed: {raw_path!r}")

    normalized = PurePosixPath(*parts).as_posix()
    if normalized in ("", ".") or normalized.startswith("/") or ".." in normalized.split("/"):
        raise ValueError(f"Invalid normalized relative path: {raw_path!r}")
    return normalized


def ensure_unique_strings(values: list[str], field_name: str) -> list[str]:
    """Strip items, reject blank strings, and reject duplicates while preserving order."""
    seen: set[str] = set()
    cleaned: list[str] = []
    for item in values:
        val = item.strip()
        if not val:
            raise ValueError(f"{field_name} must not contain empty values")
        if val in seen:
            raise ValueError(f"{field_name} contains duplicate value: {val!r}")
        seen.add(val)
        cleaned.append(val)
    return cleaned


def validate_identifier(value: str, field_name: str) -> str:
    """Validate stable machine-readable identifiers (task_id, agent_id, etc.)."""
    val = value.strip()
    if not val or not _IDENTIFIER_RE.match(val):
        raise ValueError(
            f"{field_name} must start with a letter and contain only letters, digits, "
            f"'_', '.', ':', or '-': got {value!r}"
        )
    return val
