<?php

function norm_code(string $code): string
{
    return strtoupper(preg_replace('/[^A-Z0-9]/', '', $code));
}

function hash_code(string $code, string $pepper): string
{
    return hash('sha256', norm_code($code) . ':' . $pepper);
}

function generate_code(): string
{
    $raw = strtoupper(bin2hex(random_bytes(6)));
    return substr($raw, 0, 4) . '-' . substr($raw, 4, 4) . '-' . substr($raw, 8, 4);
}

function issue_license_token(string $licenseId, string $installId, string $status, array $cfg): string
{
    $now = time();
    $ttl = 86400;
    return jwt_encode_hs256([
        'iss' => 'eitaa-sender-license',
        'sub' => $licenseId,
        'install_id' => $installId,
        'status' => $status,
        'iat' => $now,
        'exp' => $now + $ttl,
    ], $cfg['jwt_secret']);
}