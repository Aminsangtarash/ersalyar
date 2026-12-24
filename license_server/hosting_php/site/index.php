<?php
declare(strict_types=1);

session_start();

$configPath = __DIR__ . '/config.php';
if (!is_file($configPath)) {
    http_response_code(500);
    header('Content-Type: text/html; charset=utf-8');
    echo '<p dir="rtl">فایل config.php نیست. config.sample.php را کپی و rename کنید.</p>';
    exit;
}
$cfg = require $configPath;

require __DIR__ . '/lib/db.php';
require __DIR__ . '/lib/security.php';
require __DIR__ . '/lib/jwt.php';
require __DIR__ . '/lib/api.php';
require __DIR__ . '/lib/panel.php';

$pdo = db_connect($cfg);

$uri = parse_url($_SERVER['REQUEST_URI'] ?? '/', PHP_URL_PATH) ?: '/';
$base = rtrim((string) ($cfg['base_path'] ?? ''), '/');
if ($base !== '' && str_starts_with($uri, $base)) {
    $uri = substr($uri, strlen($base)) ?: '/';
}
$uri = '/' . trim($uri, '/');
if ($uri === '//') {
    $uri = '/';
}
$method = $_SERVER['REQUEST_METHOD'] ?? 'GET';

$json = [];
if ($method === 'POST' && str_starts_with($uri, '/v1/')) {
    $raw = file_get_contents('php://input') ?: '';
    $json = json_decode($raw, true);
    if (!is_array($json)) {
        $json = [];
    }
}

if ($uri === '/health') {
    api_json(['ok' => true]);
}
if ($method === 'POST' && $uri === '/v1/keys/redeem') {
    api_redeem($pdo, $cfg, $json);
}
if ($method === 'POST' && $uri === '/v1/accounts/bind') {
    api_bind($pdo, $cfg, $json);
}
if ($method === 'POST' && $uri === '/v1/startup/validate') {
    api_validate($pdo, $json);
}
if ($method === 'POST' && $uri === '/v1/accounts/mismatch') {
    api_mismatch($pdo, $json);
}

$base = rtrim((string) ($cfg['base_path'] ?? ''), '/');

if ($uri === '/admin' && $method === 'GET') {
    if (!admin_ok()) {
        html(panel_login($base));
    }
    html(panel_dashboard(recent_keys($pdo), key_stats($pdo), $base));
}
if ($uri === '/admin/login' && $method === 'POST') {
    $pass = (string) ($_POST['password'] ?? '');
    if (!hash_equals((string) $cfg['admin_secret'], $pass)) {
        html(panel_login($base, 'رمز نادرست است.'));
    }
    $_SESSION['admin'] = true;
    redirect('/admin');
}
if ($uri === '/admin/logout') {
    $_SESSION = [];
    session_destroy();
    redirect('/admin');
}
if ($uri === '/admin/create' && $method === 'POST') {
    require_admin();
    $count = max(1, min(100, (int) ($_POST['count'] ?? 1)));
    $note = trim((string) ($_POST['note'] ?? ''));
    $codes = create_keys($pdo, $cfg, $count, $note);
    $_SESSION['last_codes'] = $codes;
    $_SESSION['last_note'] = $note;
    redirect('/admin/codes');
}
if ($uri === '/admin/codes' && $method === 'GET') {
    require_admin();
    $codes = $_SESSION['last_codes'] ?? [];
    $note = (string) ($_SESSION['last_note'] ?? '');
    unset($_SESSION['last_codes'], $_SESSION['last_note']);
    if (!$codes) {
        redirect('/admin');
    }
    html(panel_codes($codes, $note, $base));
}

http_response_code(404);
api_json(['detail' => 'Not found'], 404);

function admin_ok(): bool
{
    return !empty($_SESSION['admin']);
}

function require_admin(): void
{
    if (!admin_ok()) {
        redirect('/admin');
    }
}

function redirect(string $path): void
{
    global $cfg;
    $base = rtrim((string) ($cfg['base_path'] ?? ''), '/');
    header('Location: ' . $base . $path, true, 303);
    exit;
}

function html(string $content): void
{
    header('Content-Type: text/html; charset=utf-8');
    echo $content;
    exit;
}

function recent_keys(PDO $pdo): array
{
    return $pdo->query(
        'SELECT status, note, created_at, redeemed_at, license_id FROM activation_keys ORDER BY created_at DESC LIMIT 40'
    )->fetchAll(PDO::FETCH_ASSOC);
}

function key_stats(PDO $pdo): array
{
    $stats = ['total' => 0, 'unused' => 0, 'redeemed' => 0];
    foreach ($pdo->query('SELECT status, COUNT(*) c FROM activation_keys GROUP BY status') as $row) {
        $stats['total'] += (int) $row['c'];
        if (isset($stats[$row['status']])) {
            $stats[$row['status']] = (int) $row['c'];
        }
    }
    return $stats;
}

function create_keys(PDO $pdo, array $cfg, int $count, string $note): array
{
    $codes = [];
    $now = utc_now();
    $pdo->beginTransaction();
    for ($i = 0; $i < $count; $i++) {
        $code = generate_code();
        $codes[] = $code;
        $pdo->prepare(
            'INSERT INTO activation_keys(id, code_hash, status, note, created_at) VALUES (?, ?, "unused", ?, ?)'
        )->execute([uuid_v4(), hash_code($code, $cfg['key_pepper']), $note, $now]);
    }
    $pdo->commit();
    return $codes;
}