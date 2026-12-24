# -*- coding: utf-8 -*-
"""License API configuration (override via environment)."""
from __future__ import annotations

import os

DEFAULT_API_BASE = "http://127.0.0.1:8765"
API_BASE = (os.environ.get("EITAA_LICENSE_API") or DEFAULT_API_BASE).rstrip("/")
ENFORCE = os.environ.get("LICENSE_ENFORCE", "1").strip().lower() not in ("0", "false", "no", "off")
REQUEST_TIMEOUT = float(os.environ.get("EITAA_LICENSE_TIMEOUT", "12"))