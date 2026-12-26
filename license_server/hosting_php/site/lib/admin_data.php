<?php

function recent_keys(PDO $pdo, string $q = '', int $limit = 50): array
{
    $limit = max(1, min(100, $limit));
    $sql = 'SELECT k.id AS key_id, k.status, k.note, k.created_at, k.redeemed_at, k.license_id,
            k.redeemed_by_install_id, l.status AS lic_status, l.bound_eitaa_subject, l.bound_at, l.install_id AS lic_install_id
            FROM activation_keys k
            LEFT JOIN licenses l ON l.id = k.license_id';
    $params = [];
    if ($q !== '') {
        $sql .= ' WHERE k.note LIKE ? OR l.bound_eitaa_subject LIKE ? OR k.license_id LIKE ?';
        $like = '%' . $q . '%';
        $params = [$like, $like, $like];
    }
    $sql .= ' ORDER BY k.created_at DESC LIMIT ' . $limit;
    $stmt = $pdo->prepare($sql);
    $stmt->execute($params);
    return $stmt->fetchAll(PDO::FETCH_ASSOC);
}

function binding_count(PDO $pdo): int
{
    return (int) $pdo->query('SELECT COUNT(*) FROM licenses WHERE status = "active"')->fetchColumn();
}

function release_pending_key(PDO $pdo, string $licenseId): bool
{
    if ($licenseId === '') {
        return false;
    }
    $pdo->beginTransaction();
    try {
        $stmt = $pdo->prepare('SELECT status FROM licenses WHERE id = ?');
        $stmt->execute([$licenseId]);
        $lic = $stmt->fetch(PDO::FETCH_ASSOC);
        if (!$lic || $lic['status'] !== 'pending_bind') {
            $pdo->rollBack();
            return false;
        }
        $pdo->prepare(
            'UPDATE activation_keys SET status = "unused", license_id = NULL, redeemed_by_install_id = NULL
             WHERE license_id = ? AND status = "pending_bind"'
        )->execute([$licenseId]);
        $pdo->prepare('DELETE FROM licenses WHERE id = ? AND status = "pending_bind"')->execute([$licenseId]);
        $pdo->commit();
        return true;
    } catch (Throwable $e) {
        $pdo->rollBack();
        return false;
    }
}

function key_stats(PDO $pdo): array
{
    $stats = ['total' => 0, 'unused' => 0, 'pending_bind' => 0, 'redeemed' => 0];
    foreach ($pdo->query('SELECT status, COUNT(*) c FROM activation_keys GROUP BY status') as $row) {
        $stats['total'] += (int) $row['c'];
        if (isset($stats[$row['status']])) {
            $stats[$row['status']] = (int) $row['c'];
        }
    }
    return $stats;
}