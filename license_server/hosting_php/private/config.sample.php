<?php
/**
 * این فایل را کپی کنید به config.php و مقادیر را عوض کنید.
 */
return [
    // اگر در زیرپوشه نصب می‌کنید مثلاً public_html/license/ → '/license'
    'base_path' => '',

    'admin_secret' => 'رمز-طولانی-ورود-پنل',
    'jwt_secret' => 'رمز-جدا-حداقل-۳۲-کاراکتر-برای-jwt',
    'key_pepper' => 'pepper-جدا-برای-هش-کلید',

    // مسیر فایل SQLite (باید قابل نوشتن باشد)
    'sqlite_path' => __DIR__ . '/data/licenses.sqlite',
];