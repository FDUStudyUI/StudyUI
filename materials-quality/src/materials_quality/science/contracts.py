"""Shared operation contract; no dependency on the LFX runtime."""

from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from uuid import uuid4

import numpy as np
import pandas as pd

from materials_quality.common import select_columns, validate_table


@dataclass
class NodeResult:
    table: pd.DataFrame | None = None
    data: dict = field(default_factory=dict)
    artifacts: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    features: pd.DataFrame | None = None


def require_table(table, columns=None, min_rows=1):
    validate_table(table)
    if type(min_rows) is not int or min_rows < 0:
        raise ValueError("min_rows must be a nonnegative integer")
    if len(table) < min_rows:
        raise ValueError(f"at least {min_rows} rows are required")
    if columns is not None:
        select_columns(table, columns)
    return table.copy(deep=True)


def numeric_matrix(table, columns):
    frame = require_table(table, columns)
    selected = select_columns(frame, columns)
    if any(frame[c].map(lambda x: isinstance(x, (bool, np.bool_))).any() for c in selected):
        raise ValueError("boolean values require an explicit numeric conversion")
    if any(getattr(frame[c].dtype, "kind", None) in {"M", "m"} for c in selected):
        raise ValueError("date and duration values require an explicit numeric conversion")
    try:
        converted = frame[selected].apply(pd.to_numeric, errors="raise")
        if any(pd.api.types.is_complex_dtype(dtype) for dtype in converted.dtypes):
            raise ValueError("complex values cannot be converted to real measurement columns")
        values = converted.to_numpy(dtype=float)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("selected columns must contain finite numeric values") from exc
    if not np.isfinite(values).all():
        raise ValueError("selected columns contain missing or non-finite values")
    return values


REPO_ROOT = Path(__file__).resolve().parents[3]


def _project_roots():
    """Directories a relative workflow path may resolve against.

    Source checkouts resolve against the repository root. A wheel install has
    no repository, so example paths resolve from the caller's directory or an
    explicitly configured data root instead.
    """
    roots = [REPO_ROOT.resolve()]
    cwd = Path.cwd().resolve()
    if cwd not in roots:
        roots.append(cwd)
    configured = os.environ.get("STUDYUI_DATA_ROOT")
    if configured:
        extra = Path(configured).expanduser().resolve()
        if extra not in roots:
            roots.append(extra)
    return roots


def read_path(config, data=None):
    config = config or {}
    path = config.get("path") or config.get("file_path")
    if not path and isinstance(data, dict):
        path = data.get("file_path")
    if not isinstance(path, (str, Path)) or not str(path).strip():
        raise ValueError("provide config.path or an upstream file_path")
    raw = Path(path).expanduser()
    if raw.is_absolute():
        resolved = raw.resolve()
    else:
        candidates = []
        for root in _project_roots():
            candidate = (root / raw).resolve()
            if candidate != root and root not in candidate.parents:
                continue
            candidates.append(candidate)
            if candidate.is_file():
                resolved = candidate
                break
        else:
            if not candidates:
                raise ValueError("relative input path must stay inside the repository")
            resolved = candidates[0]
    if not resolved.is_file():
        raise ValueError(f"input file does not exist: {resolved}")
    return resolved


def export_filename(filename, extension):
    """Complete an omitted export suffix; keep explicit format conflicts visible."""
    if not isinstance(filename, str) or Path(filename).name != filename or filename in {"", ".", ".."}:
        raise ValueError("artifact filename must be a simple file name")
    if not Path(filename).suffix:
        return f"{filename}.{extension}"
    if Path(filename).suffix.lower() != f".{extension}":
        raise ValueError(f"filename must end in .{extension}")
    return filename


def artifact_path(config, filename):
    config = config or {}
    if not isinstance(filename, str) or Path(filename).name != filename or filename in {"", ".", ".."}:
        raise ValueError("artifact filename must be a simple file name")
    directory = config.get("output_dir")
    if directory is not None and not isinstance(directory, (str, Path)):
        raise ValueError("output_dir must be a path string")
    directory = Path(directory).expanduser() if directory else Path(tempfile.mkdtemp(prefix="studyui-"))
    directory = directory.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / filename
    if target.exists() and not config.get("overwrite", False):
        target = target.with_name(f"{target.stem}-{uuid4().hex[:10]}{target.suffix}")
    return target
