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
            bound_eitaa_subject TEXT UNIQUE,
            created_at TEXT NOT NULL,
            bound_at TEXT,
            updated_at TEXT NOT NULL
        );'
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