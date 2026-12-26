<?php

function h(string $s): string
{
    return htmlspecialchars($s, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
}

function panel_layout(string $title, string $body): string
{
    return '<!DOCTYPE html><html lang="fa" dir="rtl"><head><meta charset="utf-8"/><meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>' . h($title) . '</title>
<style>body{font-family:Tahoma,sans-serif;background:#edf1f6;margin:0;color:#172231}.wrap{max-width:1100px;margin:0 auto;padding:20px}
.hero{background:#17304b;color:#fff;border-radius:14px;padding:18px 20px;margin-bottom:16px}.card{background:#fff;border:1px solid #e2e8f0;border-radius:12px;padding:18px;margin-bottom:16px}
input,button{padding:10px 12px;font-size:14px;border-radius:8px;border:1px solid #e2e8f0}button{background:#17304b;color:#fff;border:none;cursor:pointer}
button.danger{background:#b45309;font-size:12px;padding:6px 10px}
table{width:100%;border-collapse:collapse;font-size:12px}th,td{border:1px solid #e2e8f0;padding:7px;text-align:right}th{background:#f8fafc}
.code{display:block;direction:ltr;text-align:left;font-size:16px;letter-spacing:1px;margin:8px 0;padding:8px;background:#f8fafc;border-radius:8px}
.err{color:#b45309}.ok{color:#147d58}.stats{display:flex;gap:10px;flex-wrap:wrap}.stat{flex:1;min-width:100px;background:#f8fafc;padding:12px;border-radius:10px;border:1px solid #e2e8f0}
.mono{font-family:Consolas,monospace;direction:ltr;text-align:left;font-size:11px}
.warn{color:#b45309}
</style></head><body><div class="wrap">' . $body . '</div></body></html>';
}

function panel_login(string $base, string $err = ''): string
{
    $e = $err ? '<p class="err">' . h($err) . '</p>' : '';
    return panel_layout('ورود', '<div class="hero"><h1>پنل لایسنس ارسال‌یار</h1><p>ساخت کلید یکبارمصرف</p></div><div class="card"><h2>ورود</h2>' . $e .
        '<form method="post" action="' . h($base) . '/admin/login"><label>رمز مدیریت</label><p><input type="password" name="password" required style="width:100%;max-width:360px"/></p>
        <p><button type="submit">ورود</button></p></form></div>');
}

function lic_status_label(?string $st): string
{
    $labels = [
        'pending_bind' => 'در انتظار ورود',
        'active' => 'متصل به حساب',
        'identity_mismatch' => 'ناسازگاری حساب',
        'revoked' => 'لغو',
    ];
    if ($st === null || $st === '') {
        return '—';
    }
    return $labels[$st] ?? $st;
}

function panel_dashboard(array $rows, array $stats, int $boundCount, string $base, string $search = '', string $flash = ''): string
{
    $flashHtml = '';
    if ($flash !== '') {
        $cls = str_contains($flash, 'انجام نشد') ? 'err' : 'ok';
        $flashHtml = '<div class="card"><p class="' . $cls . '">' . h($flash) . '</p></div>';
    }
    $table = '';
    $keyLabels = ['unused' => 'آماده', 'pending_bind' => 'در انتظار ورود', 'redeemed' => 'مصرف‌شده'];
    foreach ($rows as $row) {
        $st = $keyLabels[$row['status']] ?? $row['status'];
        $subject = trim((string) ($row['bound_eitaa_subject'] ?? ''));
        $subjectCell = $subject !== '' ? '<span class="mono">' . h($subject) . '</span>' : '—';
        $licSt = lic_status_label($row['lic_status'] ?? null);
        if (($row['lic_status'] ?? '') === 'identity_mismatch') {
            $licSt = '<span class="warn">' . h($licSt) . '</span>';
        }
        $boundAt = h($row['bound_at'] ?? '—');
        $install = trim((string) ($row['lic_install_id'] ?? $row['redeemed_by_install_id'] ?? ''));
        $installShort = $install !== '' ? h(substr($install, 0, 8)) . '…' : '—';
        $lid = trim((string) ($row['license_id'] ?? ''));
        $lidCell = $lid !== '' ? '<span class="mono" title="' . h($lid) . '">' . h(substr($lid, 0, 8)) . '…</span>' : '—';
        $actions = '—';
        if (($row['status'] ?? '') === 'pending_bind' && ($row['lic_status'] ?? '') === 'pending_bind' && $lid !== '') {
            $actions = '<form method="post" action="' . h($base) . '/admin/release" style="margin:0" onsubmit="return confirm(\'کلید آزاد شود؟ مشتری باید دوباره در برنامه کلید را وارد کند.\');">'
                . '<input type="hidden" name="license_id" value="' . h($lid) . '"/>'
                . '<button type="submit" class="danger">آزادسازی</button></form>';
        }
        $table .= '<tr><td>' . h($st) . '</td><td>' . $licSt . '</td><td>' . $subjectCell . '</td><td dir="ltr">' . $boundAt
            . '</td><td>' . h($row['note'] ?? '') . '</td><td class="mono">' . $installShort
            . '</td><td dir="ltr">' . h($row['created_at'] ?? '') . '</td><td dir="ltr">' . h($row['redeemed_at'] ?? '—')
            . '</td><td>' . $lidCell . '</td><td>' . $actions . '</td></tr>';
    }
    if ($table === '') {
        $table = '<tr><td colspan="10">موردی نیست.</td></tr>';
    }
    $body = '<div class="hero"><h1>پنل لایسنس</h1><p>پیگیری کلید، حساب ایتا و پشتیبانی</p></div>'
        . $flashHtml
        . '<div class="card stats"><div class="stat">کل کلید<br/><b>' . (int) $stats['total'] . '</b></div>
    <div class="stat">آماده<br/><b>' . (int) $stats['unused'] . '</b></div>
    <div class="stat">در انتظار ورود<br/><b>' . (int) ($stats['pending_bind'] ?? 0) . '</b></div>
    <div class="stat">مصرف‌شده<br/><b>' . (int) $stats['redeemed'] . '</b></div>
    <div class="stat">حساب متصل<br/><b>' . (int) $boundCount . '</b></div></div>
    <div class="card"><h2>جست‌وجو</h2>
    <form method="get" action="' . h($base) . '/admin"><p>
    <input type="search" name="q" value="' . h($search) . '" placeholder="یادداشت مشتری، شناسه ایتا، یا بخشی از UUID لایسنس" style="width:min(100%,480px)"/>
    <button type="submit">جست‌وجو</button>'
        . ($search !== '' ? ' <a href="' . h($base) . '/admin">پاک کردن</a>' : '')
        . '</p></form></div>
    <div class="card"><h2>ساخت کلید</h2>
    <form method="post" action="' . h($base) . '/admin/create"><p>تعداد <input type="number" name="count" min="1" max="100" value="1"/></p>
    <p>یادداشت <input type="text" name="note" placeholder="نام مشتری / شماره سفارش" style="width:70%"/></p><p><button type="submit">ساخت کلید</button></p></form></div>
    <div class="card"><h2>کلیدها و اتصال حساب</h2>
    <p style="font-size:12px;color:#64748b">ستون «شناسه ایتا» همان عدد حساب پس از ورود در برنامه است. آزادسازی فقط برای کلیدی است که هنوز به ایتا وصل نشده.</p>
    <table><tr><th>کلید</th><th>لایسنس</th><th>شناسه ایتا</th><th>زمان اتصال</th><th>یادداشت</th><th>دستگاه</th><th>ساخته‌شده</th><th>مصرف کلید</th><th>UUID</th><th>عملیات</th></tr>'
        . $table . '</table><p><a href="' . h($base) . '/admin/logout">خروج</a></p></div>';
    return panel_layout('پنل', $body);
}

function panel_codes(array $codes, string $note, string $base): string
{
    $block = '';
    foreach ($codes as $c) {
        $block .= '<span class="code">' . h($c) . '</span>';
    }
    return panel_layout('کلیدها', '<div class="hero"><h1>کلیدهای ساخته‌شده</h1><p>همین الان کپی کنید.</p></div>
    <div class="card"><p>یادداشت: ' . h($note) . '</p>' . $block . '<p><a href="' . h($base) . '/admin">بازگشت</a></p></div>');
}