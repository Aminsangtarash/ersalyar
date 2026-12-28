# -*- coding: utf-8 -*-
"""Local named browser profiles. No credentials are copied or exported."""
import re
import secrets
from pathlib import Path

from core import APP, PROFILE, Application, atomic_json, read_json
from licensing.dpapi import decode_protected, encode_protected


def _blank_license_fields():
    return {
        "license_id": None,
        "license_status": "",
        "bound_eitaa_subject": None,
        "license_pending_token_protected": None,
    }


class AccountStore:
    def __init__(self, base=APP, default_profile=PROFILE):
        self.base = Path(base)
        self.base.mkdir(parents=True, exist_ok=True)
        self.default_profile = Path(default_profile)
        self.path = self.base / "accounts.json"
        if self.path.exists():
            self.doc = read_json(self.path)
            self._maybe_migrate()
        else:
            self.doc = {
                "version": 2,
                "current": "default",
                "accounts": [{"id": "default", "name": "حساب فعلی", "send_key": "Enter", **_blank_license_fields()}],
            }
            self.save()
        self.validate()

    def _maybe_migrate(self):
        ver = self.doc.get("version")
        if ver not in (1, 2):
            raise ValueError("فایل حساب‌ها نامعتبر است؛ هیچ نشست یا ارسالی تغییر نکرد.")
        changed = ver != 2
        rows = []
        for row in self.doc.get("accounts") or []:
            item = dict(row)
            for key, value in _blank_license_fields().items():
                if key not in item:
                    item[key] = value
                    changed = True
            if item.get("send_key") not in ("Enter", "Control+Enter"):
                item["send_key"] = "Enter"
                changed = True
            lid = item.get("license_id")
            if lid is not None and not (isinstance(lid, str) and lid.strip()):
                item["license_id"] = None
                changed = True
            subj = item.get("bound_eitaa_subject")
            if subj is not None and not isinstance(subj, str):
                item["bound_eitaa_subject"] = str(subj)
                changed = True
            rows.append(item)
        current = self.doc.get("current", "default")
        ids = {r.get("id") for r in rows}
        if current not in ids:
            current = "default" if "default" in ids else (rows[0]["id"] if rows else "default")
            changed = True
        self.doc = {"version": 2, "current": current, "accounts": rows}
        if changed:
            self.save()

    def validate(self):
        rows = self.doc.get("accounts", [])
        ids = [r.get("id") for r in rows]
        if (
            self.doc.get("version") != 2
            or not rows
            or len(ids) != len(set(ids))
            or "default" not in ids
            or self.doc.get("current") not in ids
            or any(not isinstance(i, str) or not re.fullmatch(r"(?:default|[a-f0-9]{16})", i) for i in ids)
            or any(not isinstance(r.get("name"), str) or not r["name"].strip() for r in rows)
            or any(r.get("send_key", "Enter") not in ("Enter", "Control+Enter") for r in rows)
        ):
            raise ValueError("فایل حساب‌ها نامعتبر است؛ هیچ نشست یا ارسالی تغییر نکرد.")
        for row in rows:
            lid = row.get("license_id")
            if lid is not None and (not isinstance(lid, str) or not lid.strip()):
                raise ValueError("فایل حساب‌ها نامعتبر است؛ هیچ نشست یا ارسالی تغییر نکرد.")
            subj = row.get("bound_eitaa_subject")
            if subj is not None and not isinstance(subj, str):
                raise ValueError("فایل حساب‌ها نامعتبر است؛ هیچ نشست یا ارسالی تغییر نکرد.")

    def save(self):
        atomic_json(self.path, self.doc)

    def list(self):
        return [dict(row) for row in self.doc["accounts"]]

    def row(self, account_id=None):
        account_id = account_id or self.current
        row = next((r for r in self.doc["accounts"] if r["id"] == account_id), None)
        if row is None:
            raise ValueError("حساب وجود ندارد.")
        return row

    @property
    def current(self):
        return self.doc["current"]

    def select(self, account_id):
        if account_id not in {r["id"] for r in self.doc["accounts"]}:
            raise ValueError("حساب انتخاب‌شده وجود ندارد.")
        self.doc["current"] = account_id
        self.save()

    def set_license_meta(self, account_id, *, license_id=None, license_status=None, bound_eitaa_subject=None):
        row = self.row(account_id)
        if license_id is not None:
            row["license_id"] = license_id
        if license_status is not None:
            row["license_status"] = license_status
        if bound_eitaa_subject is not None:
            row["bound_eitaa_subject"] = bound_eitaa_subject
        self.save()

    def set_pending_license_token(self, account_id: str, token: str | None) -> None:
        row = self.row(account_id)
        raw = (token or "").strip()
        row["license_pending_token_protected"] = (
            encode_protected(raw.encode("utf-8")) if raw else None
        )
        self.save()

    def get_pending_license_token(self, account_id: str | None = None) -> str | None:
        row = self.row(account_id)
        blob = row.get("license_pending_token_protected")
        if not isinstance(blob, str) or not blob.strip():
            return None
        try:
            return decode_protected(blob.strip()).decode("utf-8")
        except Exception:
            return None

    def clear_pending_license_token(self, account_id: str | None = None) -> None:
        self.set_pending_license_token(account_id or self.current, None)

    def attach_license(self, account_id: str, license_id: str, license_status: str = "pending_bind"):
        if not re.fullmatch(r"[0-9a-f-]{36}", license_id):
            raise ValueError("شناسه لایسنس نامعتبر است.")
        self.set_license_meta(
            account_id,
            license_id=license_id,
            license_status=license_status,
            bound_eitaa_subject=None,
        )

    def add(self, name, license_id: str, license_status: str = "pending_bind"):
        name = (name or "").strip()
        if not name or len(name) > 60:
            raise ValueError("نام حساب باید ۱ تا ۶۰ کاراکتر باشد.")
        if name in {r["name"] for r in self.doc["accounts"]}:
            raise ValueError("نام محلی حساب تکراری است.")
        if not re.fullmatch(r"[0-9a-f-]{36}", license_id):
            raise ValueError("شناسه لایسنس نامعتبر است.")
        account_id = secrets.token_hex(8)
        self.doc["accounts"].append(
            {
                "id": account_id,
                "name": name,
                "send_key": "Enter",
                "license_id": license_id,
                "license_status": license_status,
                "bound_eitaa_subject": None,
            }
        )
        self.select(account_id)
        return account_id

    def paths(self, account_id):
        if account_id not in {r["id"] for r in self.doc["accounts"]}:
            raise ValueError("حساب وجود ندارد.")
        if account_id == "default":
            return self.base, self.default_profile
        return self.base / "accounts" / account_id, self.base.parent / "profiles" / account_id

    def send_key(self, account_id=None):
        account_id = account_id or self.current
        row = next((r for r in self.doc["accounts"] if r["id"] == account_id), None)
        if row is None:
            raise ValueError("حساب وجود ندارد.")
        return row.get("send_key", "Enter")

    def set_send_key(self, key):
        if key not in ("Enter", "Control+Enter"):
            raise ValueError("کلید ارسال نامعتبر است.")
        row = next(r for r in self.doc["accounts"] if r["id"] == self.current)
        row["send_key"] = key
        self.save()

    def engine(
        self,
        account_id=None,
        license_client=None,
        on_license_bound=None,
        license_token_provider=None,
        on_login_finished=None,
    ):
        account_id = account_id or self.current
        row = self.row(account_id)
        data, profile = self.paths(account_id)
        app = Application(
            data,
            profile,
            self.send_key(account_id),
            account_id=account_id,
            license_id=row.get("license_id"),
            bound_eitaa_subject=row.get("bound_eitaa_subject"),
            license_client=license_client,
            on_license_bound=on_license_bound,
            license_token_provider=license_token_provider,
            on_login_finished=on_login_finished,
        )
        return app