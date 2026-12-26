# -*- coding: utf-8 -*-
"""License API configuration (override via environment or license_api.txt)."""
from __future__ import annotations

import os
import sys
from pathlib import Path

# Set your production host before release build, or ship license_api.txt beside the EXE.
DEFAULT_API_BASE = "https://kimiyayevahsh.ir"
ENFORCE = os.environ.get("LICENSE_ENFORCE", "1").strip().lower() not in ("0", "false", "no", "off")
REQUEST_TIMEOUT = float(os.environ.get("EITAA_LICENSE_TIMEOUT", "12"))


def _read_api_file(path: Path) -> str | None:
    if not path.is_file():
        return None
    try:
        line = path.read_text(encoding="utf-8").strip().splitlines()[0].strip()
    except OSError:
        return None
    if not line or line.startswith("#"):
        return None
    return line.rstrip("/")


def resolve_api_base() -> str:
    env = (os.environ.get("EITAA_LICENSE_API") or "").strip().rstrip("/")
    if env:
        return env
    candidates: list[Path] = []
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidates.append(exe_dir / "license_api.txt")
    candidates.append(Path(__file__).resolve().parent.parent / "license_api.txt")
    from core import APP

    candidates.append(APP / "license_api.txt")
    for path in candidates:
        value = _read_api_file(path)
        if value:
            return value
    return DEFAULT_API_BASE.rstrip("/")


API_BASE = resolve_api_base()