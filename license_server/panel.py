# -*- coding: utf-8 -*-
"""Simple Persian admin panel (HTML)."""
from __future__ import annotations

import html
from typing import Any

STATUS_FA = {
    "unused": "آماده",
    "pending_bind": "در انتظار ورود",
    "redeemed": "مصرف‌شده",
    "revoked": "لغو",
}

LIC_STATUS_FA = {
    "pending_bind": "در انتظار ورود",
    "active": "متصل به حساب",
    "identity_mismatch": "ناسازگاری حساب",
    "revoked": "لغو",
}


def _layout(title: str, body: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="fa" dir="rtl">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width, initial-scale=1"/>
  <title>{html.escape(title)}</title>
  <style>
    :root {{ --bg:#edf1f6; --card:#fff; --navy:#17304b; --muted:#64748b; --line:#e2e8f0; --ok:#147d58; }}
    * {{ box-sizing: border-box; }}
    body {{ font-family: Tahoma, Arial, sans-serif; background:var(--bg); margin:0; color:#172231; }}
    .wrap {{ max-width: 1100px; margin: 0 auto; padding: 20px 16px 40px; }}
    .hero {{ background:var(--navy); color:#fff; border-radius:14px; padding:18px 20px; margin-bottom:16px; }}
    .hero h1 {{ margin:0 0 6px; font-size:22px; }}
    .hero p {{ margin:0; color:#b9c9dc; font-size:13px; }}
    .card {{ background:var(--card); border:1px solid var(--line); border-radius:12px; padding:18px; margin-bottom:16px; }}
    label {{ display:block; margin-bottom:6px; font-size:13px; color:var(--muted); }}
    input[type=text], input[type=password], input[type=number], input[type=search] {{
      padding:10px 12px; border:1px solid var(--line); border-radius:8px; font-size:14px;
    }}
    button, .btn {{
      background:var(--navy); color:#fff; border:none; border-radius:8px; padding:10px 16px; font-size:14px; cursor:pointer;
    }}
    button.danger {{ background:#b45309; font-size:12px; padding:6px 10px; }}
    table {{ width:100%; border-collapse:collapse; font-size:12px; }}
    th, td {{ border:1px solid var(--line); padding:7px; text-align:right; }}
    th {{ background:#f8fafc; }}
    .codes {{ background:#f8fafc; border:1px dashed var(--line); border-radius:10px; padding:14px; margin:12px 0; }}
    code.key {{ display:block; font-size:16px; letter-spacing:1px; margin:6px 0; direction:ltr; text-align:left; }}
    .mono {{ font-family: Consolas, monospace; direction:ltr; text-align:left; font-size:11px; }}
    .err {{ color:#b45309; }}
    .ok {{ color:var(--ok); }}
    .warn {{ color:#b45309; }}
    .stats {{ display:flex; flex-wrap:wrap; gap:10px; }}
    .stat {{ flex:1; min-width:100px; background:#f8fafc; border-radius:10px; padding:12px; border:1px solid var(--line); }}
    .stat b {{ display:block; font-size:22px; }}
    .row {{ display:flex; gap:10px; flex-wrap:wrap; align-items:end; margin-top:12px; }}
    a {{ color:var(--navy); }}
    .hint {{ font-size:12px; color:var(--muted); }}
  </style>
</head>
<body><div class="wrap">{body}</div></body></html>"""


def login_page(error: str = "") -> str:
    err = f'<p class="err">{html.escape(error)}</p>' if error else ""
    body = f"""
    <div class="hero"><h1>پنل لایسنس ارسال‌یار ایتا</h1><p>ساخت کلید یکبارمصرف برای هر حساب</p></div>
    <div class="card">
      <h2>ورود</h2>
      {err}
      <form method="post" action="/admin/login">
        <label>رمز مدیریت</label>
        <input type="password" name="password" required autocomplete="current-password" style="width:100%;max-width:360px"/>
        <p style="margin-top:14px"><button type="submit">ورود</button></p>
      </form>
    </div>"""
    return _layout("ورود پنل", body)


def dashboard_page(
    *,
    rows: list[Any],
    stats: dict[str, int],
    bound_count: int = 0,
    search: str = "",
    flash: str = "",
) -> str:
    flash_html = ""
    if flash:
        cls = "err" if "انجام نشد" in flash else "ok"
        flash_html = f'<div class="card"><p class="{cls}">{html.escape(flash)}</p></div>'
    stat_html = "".join(
        f'<div class="stat"><span>{html.escape(label)}</span><b>{value}</b></div>'
        for label, value in (
            ("کل کلیدها", stats.get("total", 0)),
            ("آماده", stats.get("unused", 0)),
            ("در انتظار ورود", stats.get("pending_bind", 0)),
            ("مصرف‌شده", stats.get("redeemed", 0)),
            ("حساب متصل", bound_count),
        )
    )
    table = ""
    for row in rows:
        st = STATUS_FA.get(row["status"], row["status"])
        subject = (row["bound_eitaa_subject"] or "").strip()
        subject_cell = f'<span class="mono">{html.escape(subject)}</span>' if subject else "—"
        lic_st_raw = row["lic_status"] if row["lic_status"] else None
        lic_st = LIC_STATUS_FA.get(lic_st_raw, lic_st_raw or "—")
        if lic_st_raw == "identity_mismatch":
            lic_st = f'<span class="warn">{html.escape(lic_st)}</span>'
        else:
            lic_st = html.escape(str(lic_st))
        bound_at = html.escape(row["bound_at"] or "—")
        install = (row["lic_install_id"] or row["redeemed_by_install_id"] or "").strip()
        install_short = html.escape(install[:8] + "…") if install else "—"
        lid = (row["license_id"] or "").strip()
        lid_cell = (
            f'<span class="mono" title="{html.escape(lid)}">{html.escape(lid[:8])}…</span>'
            if lid
            else "—"
        )
        actions = "—"
        if row["status"] == "pending_bind" and lic_st_raw == "pending_bind" and lid:
            actions = f"""<form method="post" action="/admin/release" style="margin:0"
              onsubmit="return confirm('کلید آزاد شود؟ مشتری باید دوباره در برنامه کلید را وارد کند.');">
              <input type="hidden" name="license_id" value="{html.escape(lid)}"/>
              <button type="submit" class="danger">آزادسازی</button></form>"""
        table += (
            f"<tr><td>{html.escape(st)}</td><td>{lic_st}</td><td>{subject_cell}</td>"
            f"<td dir='ltr'>{bound_at}</td>"
            f"<td>{html.escape(row['note'] or '')}</td>"
            f"<td class='mono'>{install_short}</td>"
            f"<td dir='ltr'>{html.escape(row['created_at'] or '')}</td>"
            f"<td dir='ltr'>{html.escape(row['redeemed_at'] or '—')}</td>"
            f"<td>{lid_cell}</td><td>{actions}</td></tr>"
        )
    search_q = html.escape(search)
    clear = f' <a href="/admin">پاک کردن</a>' if search else ""
    body = f"""
    <div class="hero"><h1>پنل لایسنس</h1><p>پیگیری کلید، حساب ایتا و پشتیبانی</p></div>
    {flash_html}
    <div class="card"><div class="stats">{stat_html}</div></div>
    <div class="card">
      <h2>جست‌وجو</h2>
      <form method="get" action="/admin">
        <input type="search" name="q" value="{search_q}" placeholder="یادداشت، شناسه ایتا، UUID لایسنس" style="width:min(100%,480px)"/>
        <button type="submit">جست‌وجو</button>{clear}
      </form>
    </div>
    <div class="card">
      <h2>ساخت کلید جدید</h2>
      <form method="post" action="/admin/create">
        <div class="row">
          <div><label>تعداد (۱ تا ۱۰۰)</label><input type="number" name="count" min="1" max="100" value="1"/></div>
          <div style="flex:1;min-width:200px"><label>یادداشت (نام مشتری)</label><input type="text" name="note" placeholder="مثلاً علی — یک حساب" style="width:100%"/></div>
        </div>
        <p style="margin-top:14px"><button type="submit">ساخت کلید</button></p>
      </form>
    </div>
    <div class="card">
      <h2>کلیدها و اتصال حساب</h2>
      <p class="hint">شناسه ایتا همان عدد حساب پس از ورود در برنامه است.</p>
      <table>
        <tr><th>کلید</th><th>لایسنس</th><th>شناسه ایتا</th><th>زمان اتصال</th><th>یادداشت</th><th>دستگاه</th><th>ساخته‌شده</th><th>مصرف</th><th>UUID</th><th>عملیات</th></tr>
        {table or '<tr><td colspan="10">هنوز کلیدی ساخته نشده است.</td></tr>'}
      </table>
      <p style="margin-top:12px"><a href="/admin/logout">خروج</a></p>
    </div>"""
    return _layout("پنل لایسنس", body)


def codes_page(codes: list[str], note: str) -> str:
    blocks = "".join(f'<code class="key">{html.escape(c)}</code>' for c in codes)
    body = f"""
    <div class="hero"><h1>کلیدهای ساخته‌شده</h1><p>همین الان کپی کنید؛ بعداً در پنل نمایش داده نمی‌شوند.</p></div>
    <div class="card">
      <p>یادداشت: {html.escape(note or '—')}</p>
      <div class="codes">{blocks}</div>
      <p><a href="/admin">بازگشت به پنل</a></p>
    </div>"""
    return _layout("کلیدهای جدید", body)