# -*- coding: utf-8 -*-
"""License API client for desktop app."""
from __future__ import annotations

import json
import secrets
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from core import APP, atomic_json, read_json

from licensing.config import API_BASE, ENFORCE, REQUEST_TIMEOUT
from licensing.dpapi import decode_protected, encode_protected


class LicenseOfflineError(OSError):
    """Network unreachable; app may open in offline mode."""


class LicenseAPIError(ValueError):
    pass


def infer_license_state_from_local(row: dict | None) -> str:
    """When startup/validate has no row yet, avoid flashing need_key if key is already on disk."""
    if not row:
        return "need_key"
    license_id = (row.get("license_id") or "").strip() if row.get("license_id") else ""
    if not license_id:
        return "need_key"
    stored = (row.get("license_status") or "").strip().lower()
    if stored == "allowed":
        return "allowed"
    if stored in ("need_bind", "pending_bind"):
        return "need_bind"
    subject = (row.get("bound_eitaa_subject") or "").strip()
    if subject:
        return "allowed"
    return "need_bind"


class LicenseClient:
    def __init__(self, api_base: str | None = None):
        self.api_base = (api_base or API_BASE).rstrip("/")
        self.install_path = APP / "install.json"
        self.session_validated = False
        self.startup_validated = False
        self.offline = False
        self.last_connect_error = ""
        self.account_states: dict[str, str] = {}
        self._pending_token: str | None = None

    @property
    def enforce(self) -> bool:
        return ENFORCE

    def install_id(self) -> str:
        """Stable per-machine id; never rotate if install.json already exists."""
        APP.mkdir(parents=True, exist_ok=True)
        legacy_plain: str | None = None
        if self.install_path.exists():
            try:
                raw = read_json(self.install_path)
                blob = raw.get("install_id_protected")
                if isinstance(blob, str) and blob.strip():
                    try:
                        return decode_protected(blob.strip()).decode("utf-8")
                    except Exception:
                        pass
                legacy = raw.get("install_id")
                if isinstance(legacy, str) and legacy.strip():
                    legacy_plain = legacy.strip()
            except Exception:
                pass
        if legacy_plain:
            atomic_json(
                self.install_path,
                {
                    "version": 1,
                    "install_id": legacy_plain,
                    "install_id_protected": encode_protected(legacy_plain.encode("utf-8")),
                },
            )
            return legacy_plain
        value = str(uuid.uuid4())
        atomic_json(
            self.install_path,
            {
                "version": 1,
                "install_id": value,
                "install_id_protected": encode_protected(value.encode("utf-8")),
            },
        )
        return value

    def _post(self, path: str, payload: dict) -> dict:
        url = self.api_base + path
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=data,
            headers={"Content-Type": "application/json; charset=utf-8", "Accept": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
                body = resp.read().decode("utf-8")
                return json.loads(body) if body.strip() else {}
        except urllib.error.HTTPError as exc:
            try:
                detail = json.loads(exc.read().decode("utf-8"))
                message = detail.get("detail") or detail.get("error") or str(exc)
            except Exception:
                message = exc.reason or str(exc)
            raise LicenseAPIError(str(message)) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            self.last_connect_error = f"{url} — {reason}"
            raise LicenseOfflineError(
                "اتصال به سرور لایسنس برقرار نشد. آدرس: "
                + self.api_base
                + " — اینترنت یا آدرس سرور (license_api.txt) را بررسی کنید."
            ) from exc

    def redeem(self, code: str) -> dict:
        code = (code or "").strip().replace(" ", "").upper()
        if not code:
            raise LicenseAPIError("کلید فعال‌سازی خالی است.")
        result = self._post(
            "/v1/keys/redeem",
            {"code": code, "install_id": self.install_id()},
        )
        token = result.get("license_token")
        if isinstance(token, str) and token.strip():
            self._pending_token = token.strip()
        return result

    def peek_pending_token(self) -> str | None:
        token = self._pending_token
        return token.strip() if isinstance(token, str) and token.strip() else None

    def consume_pending_token(self) -> str | None:
        token = self.peek_pending_token()
        self._pending_token = None
        return token

    def clear_pending_token(self) -> None:
        self._pending_token = None

    def bind(
        self,
        license_token: str | None,
        eitaa_subject: str,
        *,
        license_id: str | None = None,
    ) -> dict:
        subject = (eitaa_subject or "").strip()
        if not subject:
            raise LicenseAPIError("شناسه حساب ایتا شناسایی نشد.")
        install_id = self.install_id()
        lid = (license_id or "").strip()
        if lid:
            # توکن منقضی نفرست؛ سرور با license_id + install_id برای pending_bind قبول می‌کند.
            return self._post(
                "/v1/accounts/bind",
                {"eitaa_subject": subject, "install_id": install_id, "license_id": lid},
            )
        token = (license_token or "").strip()
        if token:
            return self._post(
                "/v1/accounts/bind",
                {"eitaa_subject": subject, "install_id": install_id, "license_token": token},
            )
        raise LicenseAPIError("اطلاعات اتصال لایسنس کافی نیست؛ کلید را دوباره فعال کنید.")

    def validate_startup(self, accounts: list[dict]) -> dict:
        if not self.enforce:
            self.session_validated = True
            self.offline = False
            self.account_states = {str(a["id"]): "allowed" for a in accounts}
            return {"offline": False, "accounts": self.account_states}
        payload_accounts = []
        for row in accounts:
            payload_accounts.append(
                {
                    "local_account_id": row["id"],
                    "license_id": row.get("license_id"),
                    "eitaa_subject": row.get("bound_eitaa_subject"),
                }
            )
        try:
            result = self._post(
                "/v1/startup/validate",
                {"install_id": self.install_id(), "accounts": payload_accounts},
            )
        except LicenseOfflineError:
            self.offline = True
            self.session_validated = False
            self.startup_validated = True
            self.account_states = {str(a["id"]): "offline" for a in accounts}
            return {"offline": True, "accounts": self.account_states}
        self.offline = False
        states = result.get("accounts") or {}
        self.account_states = {str(k): str(v) for k, v in states.items()}
        for row in accounts:
            aid = str(row["id"])
            if aid not in self.account_states:
                self.account_states[aid] = infer_license_state_from_local(row)
        self.startup_validated = True
        allowed_current = any(s == "allowed" for s in self.account_states.values())
        has_license = any(a.get("license_id") for a in accounts)
        self.session_validated = allowed_current or not has_license
        return result

    def report_identity_mismatch(self, license_id: str, observed_subject: str, expected_subject: str | None) -> None:
        if not self.enforce or self.offline:
            return
        try:
            self._post(
                "/v1/accounts/mismatch",
                {
                    "install_id": self.install_id(),
                    "license_id": license_id,
                    "observed_subject": observed_subject,
                    "expected_subject": expected_subject,
                },
            )
        except (LicenseOfflineError, LicenseAPIError):
            pass

    def current_state(self, account_id: str, local_row: dict | None = None) -> str:
        aid = str(account_id)
        if aid in self.account_states:
            state = self.account_states[aid]
            if state != "offline":
                return state
        return infer_license_state_from_local(local_row)

    def operations_allowed(self, account_id: str, local_row: dict | None = None) -> bool:
        if not self.enforce:
            return True
        if self.offline:
            return False
        return self.current_state(account_id, local_row=local_row) == "allowed"

    def needs_activation(self, row: dict) -> bool:
        if not self.enforce:
            return False
        if self.offline:
            return False
        state = self.current_state(row["id"], local_row=row)
        if not row.get("license_id"):
            return True
        return state in ("need_key", "need_bind", "identity_mismatch", "revoked")