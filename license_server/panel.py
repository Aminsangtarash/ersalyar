# -*- coding: utf-8 -*-
"""Simple Persian admin panel (HTML)."""
from __future__ import annotations

import html
from typing import Any

STATUS_FA = {
    "unused": "آماده",
    "redeemed": "مصرف‌شده",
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
    .wrap {{ max-width: 960px; margin: 0 auto; padding: 20px 16px 40px; }}
    .hero {{ background:var(--navy); color:#fff; border-radius:14px; padding:18px 20px; margin-bottom:16px; }}
    .hero h1 {{ margin:0 0 6px; font-size:22px; }}
    .hero p {{ margin:0; color:#b9c9dc; font-size:13px; }}
    .card {{ background:var(--card); border:1px solid var(--line); border-radius:12px; padding:18px; margin-bottom:16px; }}
    label {{ display:block; margin-bottom:6px; font-size:13px; color:var(--muted); }}
    input[type=text], input[type=password], input[type=number] {{
      width:100%; max-width:420px; padding:10px 12px; border:1px solid var(--line); border-radius:8px; font-size:14px;
    }}
    button, .btn {{
      background:var(--navy); color:#fff; border:none; border-radius:8px; padding:10px 16px; font-size:14px; cursor:pointer;
    }}
    button.secondary {{ background:#e2e8f0; color:#172231; }}
    table {{ width:100%; border-collapse:collapse; font-size:13px; }}
    th, td {{ border:1px solid var(--line); padding:8px; text-align:right; }}
    th {{ background:#f8fafc; }}
    .codes {{ background:#f8fafc; border:1px dashed var(--line); border-radius:10px; padding:14px; margin:12px 0; }}
    code.key {{ display:block; font-size:16px; letter-spacing:1px; margin:6px 0; direction:ltr; text-align:left; }}
    .err {{ color:#b45309; }}
    .ok {{ color:var(--ok); }}
    .stats {{ display:flex; flex-wrap:wrap; gap:10px; }}
    .stat {{ flex:1; min-width:140px; background:#f8fafc; border-radius:10px; padding:12px; border:1px solid var(--line); }}
    .stat b {{ display:block; font-size:22px; }}
    .row {{ display:flex; gap:10px; flex-wrap:wrap; align-items:end; margin-top:12px; }}
    a {{ color:var(--navy); }}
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
        <input type="password" name="password" required autocomplete="current-password"/>
        <p style="margin-top:14px"><button type="submit">ورود</button></p>
      </form>
    </div>"""
    return _layout("ورود پنل", body)


def dashboard_page(
    *,
    rows: list[Any],
    stats: dict[str, int],
    flash: str = "",
) -> str:
    flash_html = f'<p class="ok">{html.escape(flash)}</p>' if flash else ""
    stat_html = "".join(
        f'<div class="stat"><span>{html.escape(label)}</span><b>{value}</b></div>'
        for label, value in (
            ("کل کلیدها", stats.get("total", 0)),
            ("آماده", stats.get("unused", 0)),
            ("مصرف‌شده", stats.get("redeemed", 0)),
        )
    )
    table = ""
    for row in rows:
        st = STATUS_FA.get(row["status"], row["status"])
        table += (
            f"<tr><td>{html.escape(st)}</td>"
            f"<td>{html.escape(row['note'] or '')}</td>"
            f"<td dir='ltr'>{html.escape(row['created_at'] or '')}</td>"
            f"<td dir='ltr'>{html.escape(row['redeemed_at'] or '—')}</td>"
            f"<td dir='ltr'>{html.escape((row['license_id'] or '')[:8])}</td></tr>"
        )
    body = f"""
    <div class="hero"><h1>پنل لایسنس</h1><p>کلیدها پس از اولین استفاده در برنامه دیگر کار نمی‌کنند.</p></div>
    {flash_html}
    <div class="card"><div class="stats">{stat_html}</div></div>
    <div class="card">
      <h2>ساخت کلید جدید</h2>
      <form method="post" action="/admin/create">
        <div class="row">
          <div><label>تعداد (۱ تا ۱۰۰)</label><input type="number" name="count" min="1" max="100" value="1"/></div>
          <div style="flex:1;min-width:200px"><label>یادداشت (نام مشتری)</label><input type="text" name="note" placeholder="مثلاً علی — یک حساب"/></div>
        </div>
        <p style="margin-top:14px"><button type="submit">ساخت کلید</button></p>
      </form>
    </div>
    <div class="card">
      <h2>کلیدهای اخیر</h2>
      <table>
        <tr><th>وضعیت</th><th>یادداشت</th><th>ساخته‌شده</th><th>مصرف</th><th>لایسنس</th></tr>
        {table or '<tr><td colspan="5">هنوز کلیدی ساخته نشده است.</td></tr>'}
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