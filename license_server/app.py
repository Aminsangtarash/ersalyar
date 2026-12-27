# -*- coding: utf-8 -*-
"""License API and minimal admin panel."""
from __future__ import annotations

import os

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, Field
from starlette.middleware.sessions import SessionMiddleware

from db import Database
from panel import codes_page, dashboard_page, login_page
from security import (
    ADMIN_SECRET,
    RateLimiter,
    decode_license_token,
    generate_code,
    hash_code,
    issue_license_token,
)

app = FastAPI(title="Eitaa Sender License API", version="1.0")
app.add_middleware(SessionMiddleware, secret_key=ADMIN_SECRET or "dev-insecure-change-me", max_age=60 * 60 * 12)
db = Database()
redeem_limiter = RateLimiter(limit=30, window=60)
validate_limiter = RateLimiter(limit=120, window=60)


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    if request.client:
        return request.client.host
    return "unknown"


def require_admin(authorization: str | None = Header(default=None)):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Unauthorized")
    token = authorization[7:].strip()
    if token != ADMIN_SECRET:
        raise HTTPException(status_code=401, detail="Unauthorized")
    return True


class RedeemBody(BaseModel):
    code: str
    install_id: str


class BindBody(BaseModel):
    license_token: str = ""
    eitaa_subject: str
    install_id: str
    license_id: str | None = None


class ValidateAccount(BaseModel):
    local_account_id: str
    license_id: str | None = None
    eitaa_subject: str | None = None


class ValidateBody(BaseModel):
    install_id: str
    accounts: list[ValidateAccount] = Field(default_factory=list)


class MismatchBody(BaseModel):
    install_id: str
    license_id: str
    observed_subject: str
    expected_subject: str | None = None


class CreateKeysBody(BaseModel):
    count: int = Field(ge=1, le=100)
    note: str = ""


INVALID_KEY_MSG = "کلید نامعتبر یا قبلاً استفاده شده است."


def admin_session_ok(request: Request) -> bool:
    return bool(request.session.get("admin"))


@app.post("/v1/keys/redeem")
def redeem_key(body: RedeemBody, request: Request):
    ip = client_ip(request)
    if not redeem_limiter.allow(f"redeem:{ip}"):
        raise HTTPException(status_code=429, detail="درخواست زیاد است؛ کمی بعد تلاش کنید.")
    install_id = (body.install_id or "").strip()
    if not install_id:
        raise HTTPException(status_code=400, detail=INVALID_KEY_MSG)
    code_hash = hash_code(body.code)
    with db.transaction() as conn:
        result = db.redeem_key(conn, code_hash, install_id)
        if result is None:
            db.audit(conn, "redeem_failed", {"install_id": install_id, "ip": ip})
            raise HTTPException(status_code=400, detail=INVALID_KEY_MSG)
        license_id, key_id = result
        token = issue_license_token(license_id, install_id, "pending_bind")
        db.audit(conn, "redeem_ok", {"license_id": license_id, "key_id": key_id, "install_id": install_id})
    return {"license_id": license_id, "license_token": token, "status": "pending_bind"}


@app.post("/v1/accounts/bind")
def bind_account(body: BindBody, request: Request):
    ip = client_ip(request)
    install_id = (body.install_id or "").strip()
    subject = (body.eitaa_subject or "").strip()
    if not install_id or not subject:
        raise HTTPException(status_code=400, detail="درخواست نامعتبر است.")
    license_id = ""
    token = (body.license_token or "").strip()
    if token:
        try:
            claims = decode_license_token(token)
            license_id = str(claims.get("sub") or "")
            if claims.get("install_id") != install_id:
                raise HTTPException(status_code=400, detail="توکن با این دستگاه سازگار نیست.")
        except HTTPException:
            raise
        except Exception:
            license_id = ""
    if not license_id:
        license_id = (body.license_id or "").strip()
        if not license_id:
            raise HTTPException(status_code=400, detail="توکن لایسنس نامعتبر یا منقضی شده است.")
        with db.transaction() as conn:
            lic = db.get_license(conn, license_id)
        if lic is None or lic["install_id"] != install_id:
            raise HTTPException(
                status_code=400,
                detail="اتصال لایسنس با این دستگاه ممکن نیست؛ کلید را دوباره فعال کنید.",
            )
        if lic["status"] not in ("pending_bind", "active"):
            raise HTTPException(
                status_code=400,
                detail="اتصال لایسنس با این دستگاه ممکن نیست؛ کلید را دوباره فعال کنید.",
            )
    with db.transaction() as conn:
        status = db.bind_license(conn, license_id, install_id, subject)
        db.audit(
            conn,
            "bind",
            {"license_id": license_id, "status": status, "install_id": install_id, "ip": ip},
        )
    messages = {
        "active": "حساب به لایسنس متصل شد.",
        "subject_taken": "این حساب ایتا قبلاً با لایسنس دیگری ثبت شده است.",
        "identity_mismatch": "این لایسنس به حساب دیگری متصل است.",
        "revoked": "لایسنس لغو شده است.",
        "invalid": "لایسنس نامعتبر است.",
    }
    if status != "active":
        raise HTTPException(status_code=400, detail=messages.get(status, "خطا در اتصال لایسنس."))
    return {"license_id": license_id, "status": "active", "bound_eitaa_subject": subject}


@app.post("/v1/startup/validate")
def startup_validate(body: ValidateBody, request: Request):
    ip = client_ip(request)
    if not validate_limiter.allow(f"validate:{ip}"):
        raise HTTPException(status_code=429, detail="درخواست زیاد است؛ کمی بعد تلاش کنید.")
    install_id = (body.install_id or "").strip()
    if not install_id:
        raise HTTPException(status_code=400, detail="install_id لازم است.")
    states: dict[str, str] = {}
    with db.transaction() as conn:
        for row in body.accounts:
            state = db.validate_account(
                conn,
                (row.license_id or "").strip() or None,
                install_id,
                (row.eitaa_subject or "").strip() or None,
            )
            states[row.local_account_id] = state
        db.audit(conn, "validate", {"install_id": install_id, "states": states, "ip": ip})
    return {"accounts": states, "offline": False}


@app.post("/v1/accounts/mismatch")
def report_mismatch(body: MismatchBody):
    install_id = (body.install_id or "").strip()
    license_id = (body.license_id or "").strip()
    if not install_id or not license_id:
        return {"ok": True}
    with db.transaction() as conn:
        db.set_mismatch(conn, license_id, install_id)
        db.audit(
            conn,
            "mismatch",
            {
                "license_id": license_id,
                "install_id": install_id,
                "observed": body.observed_subject,
                "expected": body.expected_subject,
            },
        )
    return {"ok": True}


@app.post("/admin/keys")
def admin_create_keys(body: CreateKeysBody, _: bool = Depends(require_admin)):
    codes: list[str] = []
    hashes: list[str] = []
    for _ in range(body.count):
        code = generate_code()
        codes.append(code)
        hashes.append(hash_code(code))
    with db.transaction() as conn:
        db.create_keys(conn, hashes, note=(body.note or "").strip())
    return {"codes": codes, "count": len(codes)}


@app.get("/admin", response_class=HTMLResponse)
def admin_panel(request: Request):
    if not admin_session_ok(request):
        return HTMLResponse(login_page())
    search = (request.query_params.get("q") or "").strip()
    flash = ""
    if request.query_params.get("released") == "1":
        flash = "کلید آزاد شد؛ مشتری می‌تواند دوباره همان کلید را وارد کند."
    if request.query_params.get("release_err"):
        flash = "آزادسازی انجام نشد (فقط کلیدهای در انتظار ورود)."
    with db.transaction() as conn:
        rows = list(db.recent_keys(conn, search))
        stats = {"total": 0, "unused": 0, "pending_bind": 0, "redeemed": 0}
        for row in conn.execute("SELECT status, COUNT(*) c FROM activation_keys GROUP BY status"):
            stats["total"] += row["c"]
            if row["status"] in stats:
                stats[row["status"]] = row["c"]
        bound = db.binding_count(conn)
    return HTMLResponse(
        dashboard_page(rows=rows, stats=stats, bound_count=bound, search=search, flash=flash)
    )


@app.post("/admin/release", response_class=HTMLResponse)
async def admin_release(request: Request):
    if not admin_session_ok(request):
        return RedirectResponse(url="/admin", status_code=303)
    form = await request.form()
    license_id = str(form.get("license_id") or "").strip()
    ok = False
    with db.transaction() as conn:
        ok = db.release_pending_key(conn, license_id)
    return RedirectResponse(url=f"/admin?{'released' if ok else 'release_err'}=1", status_code=303)


@app.post("/admin/login")
async def admin_login(request: Request):
    form = await request.form()
    password = str(form.get("password") or "")
    if password != ADMIN_SECRET:
        return HTMLResponse(login_page("رمز نادرست است."))
    request.session["admin"] = True
    return RedirectResponse(url="/admin", status_code=303)


@app.get("/admin/logout")
def admin_logout(request: Request):
    request.session.clear()
    return RedirectResponse(url="/admin", status_code=303)


@app.post("/admin/create", response_class=HTMLResponse)
async def admin_create_form(request: Request):
    if not admin_session_ok(request):
        return RedirectResponse(url="/admin", status_code=303)
    form = await request.form()
    count = max(1, min(100, int(form.get("count") or 1)))
    note = str(form.get("note") or "")
    body = CreateKeysBody(count=count, note=note)
    result = admin_create_keys(body, True)  # type: ignore[arg-type]
    request.session["last_codes"] = result["codes"]
    request.session["last_note"] = note
    return RedirectResponse(url="/admin/codes", status_code=303)


@app.get("/admin/codes", response_class=HTMLResponse)
def admin_codes(request: Request):
    if not admin_session_ok(request):
        return RedirectResponse(url="/admin", status_code=303)
    codes = request.session.pop("last_codes", None) or []
    note = request.session.pop("last_note", "") or ""
    if not codes:
        return RedirectResponse(url="/admin", status_code=303)
    return HTMLResponse(codes_page(codes, note))


@app.get("/")
def home_redirect():
    return RedirectResponse(url="https://kimva.ir", status_code=302)


@app.get("/health")
def health():
    return {"ok": True}


def main():
    import uvicorn

    host = os.environ.get("LICENSE_HOST", "0.0.0.0")
    port = int(os.environ.get("LICENSE_PORT", "8765"))
    uvicorn.run("app:app", host=host, port=port, reload=False)


if __name__ == "__main__":
    main()