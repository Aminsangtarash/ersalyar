<?php

function h(string $s): string
{
    return htmlspecialchars($s, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
}

function panel_layout(string $title, string $body): string
{
    return '<!DOCTYPE html><html lang="fa" dir="rtl"><head><meta charset="utf-8"/><meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>' . h($title) . '</title>
<style>body{font-family:Tahoma,sans-serif;background:#edf1f6;margin:0;color:#172231}.wrap{max-width:920px;margin:0 auto;padding:20px}
.hero{background:#17304b;color:#fff;border-radius:14px;padding:18px 20px;margin-bottom:16px}.card{background:#fff;border:1px solid #e2e8f0;border-radius:12px;padding:18px;margin-bottom:16px}
input,button{padding:10px 12px;font-size:14px;border-radius:8px;border:1px solid #e2e8f0}button{background:#17304b;color:#fff;border:none;cursor:pointer}
table{width:100%;border-collapse:collapse;font-size:13px}th,td{border:1px solid #e2e8f0;padding:8px;text-align:right}th{background:#f8fafc}
.code{display:block;direction:ltr;text-align:left;font-size:16px;letter-spacing:1px;margin:8px 0;padding:8px;background:#f8fafc;border-radius:8px}
.err{color:#b45309}.stats{display:flex;gap:10px;flex-wrap:wrap}.stat{flex:1;min-width:120px;background:#f8fafc;padding:12px;border-radius:10px;border:1px solid #e2e8f0}
</style></head><body><div class="wrap">' . $body . '</div></body></html>';
}

function panel_login(string $base, string $err = ''): string
{
    $e = $err ? '<p class="err">' . h($err) . '</p>' : '';
    return panel_layout('ورود', '<div class="hero"><h1>پنل لایسنس ارسال‌یار</h1><p>ساخت کلید یکبارمصرف</p></div><div class="card"><h2>ورود</h2>' . $e .
        '<form method="post" action="' . h($base) . '/admin/login"><label>رمز مدیریت</label><p><input type="password" name="password" required style="width:100%;max-width:360px"/></p>
        <p><button type="submit">ورود</button></p></form></div>');
}

function panel_dashboard(array $rows, array $stats, string $base): string
{
    $table = '';
    foreach ($rows as $row) {
        $st = $row['status'] === 'unused' ? 'آماده' : ($row['status'] === 'redeemed' ? 'مصرف‌شده' : $row['status']);
        $table .= '<tr><td>' . h($st) . '</td><td>' . h($row['note'] ?? '') . '</td><td dir="ltr">' . h($row['created_at'] ?? '') .
            '</td><td dir="ltr">' . h($row['redeemed_at'] ?? '—') . '</td><td dir="ltr">' . h(substr($row['license_id'] ?? '', 0, 8)) . '</td></tr>';
    }
    if ($table === '') {
        $table = '<tr><td colspan="5">هنوز کلیدی ساخته نشده است.</td></tr>';
    }
    $body = '<div class="hero"><h1>پنل لایسنس</h1></div>
    <div class="card stats"><div class="stat">کل<br/><b>' . (int) $stats['total'] . '</b></div>
    <div class="stat">آماده<br/><b>' . (int) $stats['unused'] . '</b></div>
    <div class="stat">مصرف‌شده<br/><b>' . (int) $stats['redeemed'] . '</b></div></div>
    <div class="card"><h2>ساخت کلید</h2>
    <form method="post" action="' . h($base) . '/admin/create"><p>تعداد <input type="number" name="count" min="1" max="100" value="1"/></p>
    <p>یادداشت <input type="text" name="note" style="width:70%"/></p><p><button type="submit">ساخت کلید</button></p></form></div>
    <div class="card"><h2>کلیدهای اخیر</h2><table><tr><th>وضعیت</th><th>یادداشت</th><th>ساخته‌شده</th><th>مصرف</th><th>لایسنس</th></tr>' .
        $table . '</table><p><a href="' . h($base) . '/admin/logout">خروج</a></p></div>';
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