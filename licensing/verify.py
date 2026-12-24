# -*- coding: utf-8 -*-
"""Optional JWT verification for license tokens returned by the server."""
from __future__ import annotations

import os

import jwt

_DEFAULT_SECRET = os.environ.get("EITAA_LICENSE_JWT_PUBLIC", "")


def verify_license_token(token: str, secret: str | None = None) -> dict:
    key = (secret or _DEFAULT_SECRET or os.environ.get("LICENSE_JWT_SECRET", "")).strip()
    if not key:
        raise ValueError("JWT verification secret not configured.")
    return jwt.decode(token, key, algorithms=["HS256"], issuer="eitaa-sender-license")