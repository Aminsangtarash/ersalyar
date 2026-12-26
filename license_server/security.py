# -*- coding: utf-8 -*-
from __future__ import annotations

import hashlib
import os
import re
import secrets
import time
from collections import defaultdict, deque

import jwt

PEPPER = os.environ.get("LICENSE_KEY_PEPPER", "change-me-pepper")
JWT_SECRET = os.environ.get("LICENSE_JWT_SECRET", "change-me-jwt-secret")
ADMIN_SECRET = os.environ.get("LICENSE_ADMIN_SECRET", "change-me-admin")
JWT_ISSUER = "eitaa-sender-license"
JWT_TTL_SECONDS = int(os.environ.get("LICENSE_JWT_TTL", "86400"))


def hash_code(code: str) -> str:
    normalized = re.sub(r"[^A-Z0-9]", "", (code or "").upper())
    payload = f"{normalized}:{PEPPER}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def generate_code() -> str:
    raw = secrets.token_hex(6).upper()
    return f"{raw[0:4]}-{raw[4:8]}-{raw[8:12]}"


def issue_license_token(license_id: str, install_id: str, status: str) -> str:
    now = int(time.time())
    payload = {
        "iss": JWT_ISSUER,
        "sub": license_id,
        "install_id": install_id,
        "status": status,
        "iat": now,
        "exp": now + JWT_TTL_SECONDS,
    }
    return jwt.encode(payload, JWT_SECRET, algorithm="HS256")


def decode_license_token(token: str) -> dict:
    return jwt.decode(token, JWT_SECRET, algorithms=["HS256"], issuer=JWT_ISSUER)


class RateLimiter:
    def __init__(self, limit: int = 60, window_seconds: int = 60):
        self.limit = limit
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str) -> bool:
        now = time.time()
        bucket = self._hits[key]
        while bucket and now - bucket[0] > self.window:
            bucket.popleft()
        if len(bucket) >= self.limit:
            return False
        bucket.append(now)
        return True