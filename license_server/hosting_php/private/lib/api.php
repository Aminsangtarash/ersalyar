<?php

require_once __DIR__ . '/security.php';
require_once __DIR__ . '/jwt.php';
require_once __DIR__ . '/db.php';

const INVALID_KEY_MSG = 'کلید نامعتبر یا قبلاً استفاده شده است.';

function api_json($data, int $code = 200): void
{
    http_response_code($code);
    header('Content-Type: application/json; charset=utf-8');
    echo json_encode($data, JSON_UNESCAPED_UNICODE);
    exit;
}

function api_error(string $message, int $code = 400): void
{
    api_json(['detail' => $message], $code);
}

function redeem_resume_license(PDO $pdo, array $row, string $installId): ?string
{
    $licenseId = trim($row['license_id'] ?? '');
    if ($licenseId === '') {
        return null;
    }
    if (($row['redeemed_by_install_id'] ?? '') !== $installId) {
        return null;
    }
    $lic = $pdo->prepare('SELECT status, install_id FROM licenses WHERE id = ?');
    $lic->execute([$licenseId]);
    $licRow = $lic->fetch(PDO::FETCH_ASSOC);
    if (!$licRow || $licRow['install_id'] !== $installId || $licRow['status'] !== 'pending_bind') {
        return null;
    }
    return $licenseId;
}

function api_redeem(PDO $pdo, array $cfg, array $body): void
{
    $installId = trim($body['install_id'] ?? '');
    if ($installId === '') {
        api_error(INVALID_KEY_MSG);
    }
    $hash = hash_code($body['code'] ?? '', $cfg['key_pepper']);
    $pdo->beginTransaction();
    try {
        $stmt = $pdo->prepare(
            'SELECT id, status, redeemed_by_install_id, license_id FROM activation_keys WHERE code_hash = ?'
        );
        $stmt->execute([$hash]);
        $row = $stmt->fetch(PDO::FETCH_ASSOC);
        if (!$row) {
            $pdo->rollBack();
            api_error(INVALID_KEY_MSG);
        }
        $status = $row['status'];
        if ($status === 'redeemed') {
            $licenseId = redeem_resume_license($pdo, $row, $installId);
            if ($licenseId) {
                $pdo->commit();
                $token = issue_license_token($licenseId, $installId, 'pending_bind', $cfg);
                api_json(['license_id' => $licenseId, 'license_token' => $token, 'status' => 'pending_bind']);
            }
            $pdo->rollBack();
            api_error(INVALID_KEY_MSG);
        }
        if ($status === 'pending_bind') {
            $licenseId = redeem_resume_license($pdo, $row, $installId);
            if (!$licenseId) {
                $pdo->rollBack();
                api_error(INVALID_KEY_MSG);
            }
            $pdo->commit();
            $token = issue_license_token($licenseId, $installId, 'pending_bind', $cfg);
            api_json(['license_id' => $licenseId, 'license_token' => $token, 'status' => 'pending_bind']);
        }
        if ($status !== 'unused') {
            $pdo->rollBack();
            api_error(INVALID_KEY_MSG);
        }
        $licenseId = uuid_v4();
        $now = utc_now();
        $upd = $pdo->prepare(
            'UPDATE activation_keys SET status = "pending_bind", redeemed_by_install_id = ?, license_id = ?
             WHERE id = ? AND status = "unused"'
        );
        $upd->execute([$installId, $licenseId, $row['id']]);
        if ($upd->rowCount() !== 1) {
            $pdo->rollBack();
            api_error(INVALID_KEY_MSG);
        }
        $ins = $pdo->prepare(
            'INSERT INTO licenses(id, install_id, status, bound_eitaa_subject, created_at, bound_at, updated_at)
             VALUES (?, ?, "pending_bind", NULL, ?, NULL, ?)'
        );
        $ins->execute([$licenseId, $installId, $now, $now]);
        $pdo->commit();
        $token = issue_license_token($licenseId, $installId, 'pending_bind', $cfg);
        api_json(['license_id' => $licenseId, 'license_token' => $token, 'status' => 'pending_bind']);
    } catch (Throwable $e) {
        $pdo->rollBack();
        api_error(INVALID_KEY_MSG, 500);
    }
}

function mark_key_redeemed_after_bind(PDO $pdo, string $licenseId): void
{
    $now = utc_now();
    $pdo->prepare(
        'UPDATE activation_keys SET status = "redeemed", redeemed_at = COALESCE(redeemed_at, ?)
         WHERE license_id = ? AND status IN ("pending_bind", "unused")'
    )->execute([$now, $licenseId]);
}

function resolve_bind_license_id(PDO $pdo, array $cfg, array $body, string $installId): string
{
    $token = trim($body['license_token'] ?? '');
    if ($token !== '') {
        try {
            $claims = jwt_decode_hs256($token, $cfg['jwt_secret'], 'eitaa-sender-license');
            $licenseId = (string) ($claims['sub'] ?? '');
            if ($licenseId === '' || ($claims['install_id'] ?? '') !== $installId) {
                api_error('توکن با این دستگاه سازگار نیست.');
            }
            return $licenseId;
        } catch (Throwable $e) {
            // ادامه با license_id برای لایسنس‌های pending_bind همین دستگاه
        }
    }
    $licenseId = trim($body['license_id'] ?? '');
    if ($licenseId === '') {
        api_error('توکن لایسنس نامعتبر یا منقضی شده است؛ کلید را دوباره فعال کنید یا اتصال را تکرار کنید.');
    }
    $stmt = $pdo->prepare('SELECT install_id, status FROM licenses WHERE id = ?');
    $stmt->execute([$licenseId]);
    $lic = $stmt->fetch(PDO::FETCH_ASSOC);
    if (!$lic || $lic['install_id'] !== $installId) {
        api_error('اتصال لایسنس با این دستگاه ممکن نیست؛ کلید را دوباره فعال کنید.');
    }
    if ($lic['status'] === 'pending_bind' || $lic['status'] === 'active') {
        return $licenseId;
    }
    api_error('اتصال لایسنس با این دستگاه ممکن نیست؛ کلید را دوباره فعال کنید.');
    return $licenseId;
}

function api_bind(PDO $pdo, array $cfg, array $body): void
{
    $installId = trim($body['install_id'] ?? '');
    $subject = trim($body['eitaa_subject'] ?? '');
    if ($installId === '' || $subject === '') {
        api_error('درخواست نامعتبر است.');
    }
    $licenseId = resolve_bind_license_id($pdo, $cfg, $body, $installId);
    $status = bind_license($pdo, $licenseId, $installId, $subject);
    $messages = [
        'active' => 'حساب به لایسنس متصل شد.',
        'subject_taken' => 'این حساب ایتا قبلاً با لایسنس دیگری ثبت شده است.',
        'identity_mismatch' => 'این لایسنس به حساب دیگری متصل است.',
        'revoked' => 'لایسنس لغو شده است.',
        'invalid' => 'لایسنس نامعتبر است.',
    ];
    if ($status !== 'active') {
        api_error($messages[$status] ?? 'خطا در اتصال لایسنس.');
    }
    api_json(['license_id' => $licenseId, 'status' => 'active', 'bound_eitaa_subject' => $subject]);
}

function bind_license(PDO $pdo, string $licenseId, string $installId, string $subject): string
{
    $stmt = $pdo->prepare('SELECT * FROM licenses WHERE id = ?');
    $stmt->execute([$licenseId]);
    $lic = $stmt->fetch(PDO::FETCH_ASSOC);
    if (!$lic) {
        return 'invalid';
    }
    if ($lic['install_id'] !== $installId) {
        return 'invalid';
    }
    if ($lic['status'] === 'revoked') {
        return 'revoked';
    }
    if ($lic['status'] === 'active') {
        return $lic['bound_eitaa_subject'] === $subject ? 'active' : 'identity_mismatch';
    }
    $other = $pdo->prepare('SELECT id FROM licenses WHERE bound_eitaa_subject = ? AND status = "active" AND id != ?');
    $other->execute([$subject, $licenseId]);
    if ($other->fetch()) {
        return 'subject_taken';
    }
    $now = utc_now();
    $upd = $pdo->prepare(
        'UPDATE licenses SET status = "active", bound_eitaa_subject = ?, bound_at = ?, updated_at = ?
         WHERE id = ? AND status = "pending_bind"'
    );
    $upd->execute([$subject, $now, $now, $licenseId]);
    if ($upd->rowCount() === 1) {
        mark_key_redeemed_after_bind($pdo, $licenseId);
        return 'active';
    }
    $stmt->execute([$licenseId]);
    $lic2 = $stmt->fetch(PDO::FETCH_ASSOC);
    if ($lic2 && $lic2['status'] === 'active') {
        return $lic2['bound_eitaa_subject'] === $subject ? 'active' : 'identity_mismatch';
    }
    return 'invalid';
}

function validate_account(PDO $pdo, ?string $licenseId, string $installId, ?string $subject): string
{
    if (!$licenseId) {
        return 'need_key';
    }
    $stmt = $pdo->prepare('SELECT * FROM licenses WHERE id = ?');
    $stmt->execute([$licenseId]);
    $lic = $stmt->fetch(PDO::FETCH_ASSOC);
    if (!$lic) {
        return 'need_key';
    }
    if ($lic['install_id'] !== $installId) {
        return 'revoked';
    }
    if ($lic['status'] === 'revoked') {
        return 'revoked';
    }
    if ($lic['status'] === 'pending_bind') {
        return 'need_bind';
    }
    if ($lic['status'] === 'identity_mismatch') {
        return 'identity_mismatch';
    }
    if ($lic['status'] === 'active') {
        $bound = $lic['bound_eitaa_subject'];
        if ($subject && $bound && $subject !== $bound) {
            $pdo->prepare('UPDATE licenses SET status = "identity_mismatch", updated_at = ? WHERE id = ?')
                ->execute([utc_now(), $licenseId]);
            return 'identity_mismatch';
        }
        return 'allowed';
    }
    return 'need_key';
}

function api_validate(PDO $pdo, array $body): void
{
    $installId = trim($body['install_id'] ?? '');
    if ($installId === '') {
        api_error('install_id لازم است.');
    }
    $states = [];
    foreach ($body['accounts'] ?? [] as $row) {
        if (!is_array($row)) {
            continue;
        }
        $states[$row['local_account_id']] = validate_account(
            $pdo,
            trim($row['license_id'] ?? '') ?: null,
            $installId,
            trim($row['eitaa_subject'] ?? '') ?: null
        );
    }
    api_json(['accounts' => $states, 'offline' => false]);
}

function api_mismatch(PDO $pdo, array $body): void
{
    $installId = trim($body['install_id'] ?? '');
    $licenseId = trim($body['license_id'] ?? '');
    if ($installId && $licenseId) {
        $pdo->prepare('UPDATE licenses SET status = "identity_mismatch", updated_at = ? WHERE id = ? AND install_id = ?')
            ->execute([utc_now(), $licenseId, $installId]);
    }
    api_json(['ok' => true]);
}