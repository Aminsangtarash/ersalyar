<?php

function db_connect(array $cfg): PDO
{
    $path = $cfg['sqlite_path'];
    $dir = dirname($path);
    if (!is_dir($dir)) {
        mkdir($dir, 0750, true);
    }
    $pdo = new PDO('sqlite:' . $path);
    $pdo->setAttribute(PDO::ATTR_ERRMODE, PDO::ERRMODE_EXCEPTION);
    $pdo->exec('PRAGMA foreign_keys = ON');
    db_init($pdo);
    return $pdo;
}

function db_init(PDO $pdo): void
{
    $pdo->exec(
        'CREATE TABLE IF NOT EXISTS activation_keys (
            id TEXT PRIMARY KEY,
            code_hash TEXT NOT NULL UNIQUE,
            status TEXT NOT NULL DEFAULT "unused",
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
            bound_eitaa_subject TEXT,
            created_at TEXT NOT NULL,
            bound_at TEXT,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_licenses_install ON licenses(install_id);
        CREATE INDEX IF NOT EXISTS idx_licenses_subject ON licenses(bound_eitaa_subject);'
    );
    db_migrate_allow_multi_subject($pdo);
}

function db_migrate_allow_multi_subject(PDO $pdo): void
{
    $row = $pdo->query(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='licenses'"
    )->fetch(PDO::FETCH_ASSOC);
    $ddl = strtoupper((string) ($row['sql'] ?? ''));
    if (strpos($ddl, 'BOUND_EITAA_SUBJECT TEXT UNIQUE') === false) {
        return;
    }
    $pdo->exec(
        'CREATE TABLE licenses_multi_subject (
            id TEXT PRIMARY KEY,
            install_id TEXT NOT NULL,
            status TEXT NOT NULL,
            bound_eitaa_subject TEXT,
            created_at TEXT NOT NULL,
            bound_at TEXT,
            updated_at TEXT NOT NULL
        );
        INSERT INTO licenses_multi_subject
            SELECT id, install_id, status, bound_eitaa_subject, created_at, bound_at, updated_at FROM licenses;
        DROP TABLE licenses;
        ALTER TABLE licenses_multi_subject RENAME TO licenses;
        CREATE INDEX IF NOT EXISTS idx_licenses_install ON licenses(install_id);
        CREATE INDEX IF NOT EXISTS idx_licenses_subject ON licenses(bound_eitaa_subject);'
    );
}

function utc_now(): string
{
    return gmdate('Y-m-d\TH:i:s\Z');
}

function uuid_v4(): string
{
    $data = random_bytes(16);
    $data[6] = chr((ord($data[6]) & 0x0f) | 0x40);
    $data[8] = chr((ord($data[8]) & 0x3f) | 0x80);
    return vsprintf('%s%s-%s-%s-%s-%s%s%s', str_split(bin2hex($data), 4));
}