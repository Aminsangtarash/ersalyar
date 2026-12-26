<?php
declare(strict_types=1);

session_start();

$configPath = dirname(__DIR__) . '/private/config.php';
if (!is_file($configPath)) {
    http_response_code(500);
    header('Content-Type: text/plain; charset=utf-8');
    echo 'config.php یافت نشد. config.sample.php را کپی کنید.';
    exit;
}
$cfg = require $configPath;
require_once dirname(__DIR__) . '/private/lib/db.php';
require_once dirname(__DIR__) . '/private/lib/api.php';
require_once dirname(__DIR__) . '/private/lib/panel.php';
require_once dirname(__DIR__) . '/private/lib/admin_data.php';
require_once dirname(__DIR__) . '/private/lib/security.php';

$pdo = db_connect($cfg);

$uri = parse_url($_SERVER['REQUEST_URI'] ?? '/', PHP_URL_PATH) ?: '/';
$base = rtrim($cfg['base_path'] ?? '', '/');
if ($base !== '' && str_starts_with($uri, $base)) {
    $uri = substr($uri, strlen($base)) ?: '/';
}
$uri = rtrim($uri, '/') ?: '/';
$method = $_SERVER['REQUEST_METHOD'] ?? 'GET';

$raw = file_get_contents('php://input') ?: '';
$json = $raw !== '' ? json_decode($raw, true) : [];
if (!is_array($json)) {
    $json = [];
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

// --- Admin (under /admin via admin/index.php too; here for single entry) ---
if (str_starts_with($uri, '/admin')) {
    $sub = substr($uri, strlen('/admin')) ?: '/';
    handle_admin($pdo, $cfg, $sub, $method);
}

http_response_code(404);
api_json(['detail' => 'Not found'], 404);

function admin_ok(): bool
{
    return !empty($_SESSION['admin']);
}

function handle_admin(PDO $pdo, array $cfg, string $sub, string $method): void
{
    if ($sub === '/login' && $method === 'POST') {
        $pass = $_POST['password'] ?? '';
        if (!hash_equals($cfg['admin_secret'], $pass)) {
            header('Content-Type: text/html; charset=utf-8');
            echo panel_login($cfg['base_path'] ?? '', 'رمز نادرست است.');
            exit;
        }
        $_SESSION['admin'] = true;
        header('Location: ../admin', true, 303);
        exit;
    }
    if ($sub === '/logout') {
        $_SESSION = [];
        session_destroy();
        header('Location: ../admin', true, 303);
        exit;
    }
    if ($sub === '/codes' && $method === 'GET') {
        if (!admin_ok()) {
            header('Location: ../admin', true, 303);
            exit;
        }
        $codes = $_SESSION['last_codes'] ?? [];
        $note = $_SESSION['last_note'] ?? '';
        unset($_SESSION['last_codes'], $_SESSION['last_note']);
        if (!$codes) {
            header('Location: ../admin', true, 303);
            exit;
        }
        header('Content-Type: text/html; charset=utf-8');
        echo panel_codes($codes, $note);
        exit;
    }
    if ($sub === '/create' && $method === 'POST') {
        if (!admin_ok()) {
            header('Location: ../admin', true, 303);
            exit;
        }
        $count = max(1, min(100, (int) ($_POST['count'] ?? 1)));
        $note = trim($_POST['note'] ?? '');
        $codes = [];
        $now = utc_now();
        $pdo->beginTransaction();
        for ($i = 0; $i < $count; $i++) {
            $code = generate_code();
            $codes[] = $code;
            $id = uuid_v4();
            $hash = hash_code($code, $cfg['key_pepper']);
            $pdo->prepare(
                'INSERT INTO activation_keys(id, code_hash, status, note, created_at) VALUES (?, ?, "unused", ?, ?)'
            )->execute([$id, $hash, $note, $now]);
        }
        $pdo->commit();
        $_SESSION['last_codes'] = $codes;
        $_SESSION['last_note'] = $note;
        header('Location: codes', true, 303);
        exit;
    }
    if ($sub === '/release' && $method === 'POST') {
        if (!admin_ok()) {
            header('Location: ../admin', true, 303);
            exit;
        }
        $licenseId = trim((string) ($_POST['license_id'] ?? ''));
        $ok = release_pending_key($pdo, $licenseId);
        header('Location: ../admin?' . ($ok ? 'released=1' : 'release_err=1'), true, 303);
        exit;
    }
    if ($sub === '/' && $method === 'GET') {
        if (!admin_ok()) {
            header('Content-Type: text/html; charset=utf-8');
            echo panel_login($cfg['base_path'] ?? '');
            exit;
        }
        $q = trim((string) ($_GET['q'] ?? ''));
        $flash = '';
        if (isset($_GET['released']) && $_GET['released'] === '1') {
            $flash = 'کلید آزاد شد؛ مشتری می‌تواند دوباره همان کلید را وارد کند.';
        }
        if (isset($_GET['release_err'])) {
            $flash = 'آزادسازی انجام نشد (فقط کلیدهای در انتظار ورود).';
        }
        $base = $cfg['base_path'] ?? '';
        header('Content-Type: text/html; charset=utf-8');
        echo panel_dashboard(recent_keys($pdo, $q), key_stats($pdo), binding_count($pdo), $base, $q, $flash);
        exit;
    }
    http_response_code(404);
    echo 'Not found';
    exit;
}