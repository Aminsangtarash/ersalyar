# -*- coding: utf-8 -*-
from __future__ import annotations

import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent / "data" / "licenses.sqlite3"


def _utcnow() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class Database:
    def __init__(self, path: Path | None = None):
        self.path = path or DB_PATH
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init()

    def _connect(self):
        conn = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def _init(self):
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS activation_keys (
                    id TEXT PRIMARY KEY,
                    code_hash TEXT NOT NULL UNIQUE,
                    status TEXT NOT NULL DEFAULT 'unused',
                    note TEXT,
                    created_at TEXT NOT NULL,
                    redeemed_at TEXT,
                    redeemed_by_install_id TEXT,
                    license_id TEXT UNIQUE
                );
                CREATE TABLE IF NOT EXISTS licenses (
                    id TEXT PRIMARY KEY,
                    install_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    bound_eitaa_subject TEXT UNIQUE,
                    created_at TEXT NOT NULL,
                    bound_at TEXT,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event TEXT NOT NULL,
                    payload TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_licenses_install ON licenses(install_id);
                """
            )
            conn.commit()

    @contextmanager
    def transaction(self):
        with self._lock:
            conn = self._connect()
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def audit(self, conn, event: str, payload: dict | None = None):
        import json

        conn.execute(
            "INSERT INTO audit_log(event, payload, created_at) VALUES (?,?,?)",
            (event, json.dumps(payload or {}, ensure_ascii=False), _utcnow()),
        )

    def create_keys(self, conn, hashes: list[str], note: str = "") -> list[str]:
        ids = []
        now = _utcnow()
        for code_hash in hashes:
            kid = str(uuid.uuid4())
            conn.execute(
                "INSERT INTO activation_keys(id, code_hash, status, note, created_at) VALUES (?,?,?,?,?)",
                (kid, code_hash, "unused", note, now),
            )
            ids.append(kid)
        return ids

    def redeem_key(self, conn, code_hash: str, install_id: str) -> tuple[str, str] | None:
        """Atomic redeem. Returns (license_id, key_row_id) or None if not unused."""
        row = conn.execute(
            "SELECT id, status FROM activation_keys WHERE code_hash = ?", (code_hash,)
        ).fetchone()
        if row is None:
            return None
        if row["status"] != "unused":
            return None
        license_id = str(uuid.uuid4())
        now = _utcnow()
        updated = conn.execute(
            """
            UPDATE activation_keys
            SET status = 'redeemed', redeemed_at = ?, redeemed_by_install_id = ?, license_id = ?
            WHERE id = ? AND status = 'unused'
            """,
            (now, install_id, license_id, row["id"]),
        ).rowcount
        if updated != 1:
            return None
        conn.execute(
            """
            INSERT INTO licenses(id, install_id, status, bound_eitaa_subject, created_at, bound_at, updated_at)
            VALUES (?,?,?,?,?,?,?)
            """,
            (license_id, install_id, "pending_bind", None, now, None, now),
        )
        return license_id, row["id"]

    def get_license(self, conn, license_id: str):
        return conn.execute("SELECT * FROM licenses WHERE id = ?", (license_id,)).fetchone()

    def bind_license(self, conn, license_id: str, install_id: str, subject: str) -> str:
        lic = self.get_license(conn, license_id)
        if lic is None:
            return "invalid"
        if lic["install_id"] != install_id:
            return "invalid"
        if lic["status"] == "revoked":
            return "revoked"
        if lic["status"] == "active" and lic["bound_eitaa_subject"] == subject:
            return "active"
        if lic["status"] == "active" and lic["bound_eitaa_subject"] != subject:
            return "identity_mismatch"
        other = conn.execute(
            "SELECT id FROM licenses WHERE bound_eitaa_subject = ? AND status = 'active' AND id != ?",
            (subject, license_id),
        ).fetchone()
        if other is not None:
            return "subject_taken"
        now = _utcnow()
        conn.execute(
            """
            UPDATE licenses
            SET status = 'active', bound_eitaa_subject = ?, bound_at = ?, updated_at = ?
            WHERE id = ? AND status = 'pending_bind'
            """,
            (subject, now, now, license_id),
        )
        if conn.execute("SELECT changes()").fetchone()[0] != 1:
            lic2 = self.get_license(conn, license_id)
            if lic2 and lic2["status"] == "active":
                return "active" if lic2["bound_eitaa_subject"] == subject else "identity_mismatch"
            return "invalid"
        return "active"

    def validate_account(self, conn, license_id: str | None, install_id: str, subject: str | None) -> str:
        if not license_id:
            return "need_key"
        lic = self.get_license(conn, license_id)
        if lic is None:
            return "need_key"
        if lic["install_id"] != install_id:
            return "revoked"
        if lic["status"] == "revoked":
            return "revoked"
        if lic["status"] == "pending_bind":
            return "need_bind"
        if lic["status"] == "identity_mismatch":
            return "identity_mismatch"
        if lic["status"] == "active":
            bound = lic["bound_eitaa_subject"]
            if subject and bound and subject != bound:
                conn.execute(
                    "UPDATE licenses SET status = 'identity_mismatch', updated_at = ? WHERE id = ?",
                    (_utcnow(), license_id),
                )
                return "identity_mismatch"
            return "allowed"
        return "need_key"

    def set_mismatch(self, conn, license_id: str, install_id: str):
        lic = self.get_license(conn, license_id)
        if lic and lic["install_id"] == install_id:
            conn.execute(
                "UPDATE licenses SET status = 'identity_mismatch', updated_at = ? WHERE id = ?",
                (_utcnow(), license_id),
            )

    def recent_keys(self, conn, limit: int = 40):
        return conn.execute(
            """
            SELECT id, status, note, created_at, redeemed_at, redeemed_by_install_id, license_id
            FROM activation_keys ORDER BY created_at DESC LIMIT ?
            """,
            (limit,),
        ).fetchall()