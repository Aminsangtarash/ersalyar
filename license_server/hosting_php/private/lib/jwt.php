<?php

function jwt_encode_hs256(array $payload, string $secret): string
{
    $header = ['typ' => 'JWT', 'alg' => 'HS256'];
    $segments = [
        rtrim(strtr(base64_encode(json_encode($header)), '+/', '-_'), '='),
        rtrim(strtr(base64_encode(json_encode($payload)), '+/', '-_'), '='),
    ];
    $signing = implode('.', $segments);
    $sig = hash_hmac('sha256', $signing, $secret, true);
    $segments[] = rtrim(strtr(base64_encode($sig), '+/', '-_'), '=');
    return implode('.', $segments);
}

function jwt_decode_hs256(string $token, string $secret, string $issuer): array
{
    $parts = explode('.', $token);
    if (count($parts) !== 3) {
        throw new InvalidArgumentException('bad token');
    }
    [$h64, $p64, $s64] = $parts;
    $signing = $h64 . '.' . $p64;
    $expected = rtrim(strtr(base64_encode(hash_hmac('sha256', $signing, $secret, true)), '+/', '-_'), '=');
    if (!hash_equals($expected, $s64)) {
        throw new InvalidArgumentException('bad signature');
    }
    $payload = json_decode(base64_decode(strtr($p64, '-_', '+/')), true);
    if (!is_array($payload)) {
        throw new InvalidArgumentException('bad payload');
    }
    if (($payload['iss'] ?? '') !== $issuer) {
        throw new InvalidArgumentException('bad iss');
    }
    if (($payload['exp'] ?? 0) < time()) {
        throw new InvalidArgumentException('expired');
    }
    return $payload;
}