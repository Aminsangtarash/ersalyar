<?php
return [
    // خالی = ریشه دامنه. اگر در public_html/license/ نصب کردید → '/license'
    'base_path' => '',

    'admin_secret' => 'رمز-ورود-پنل-را-عوض-کنید',
    'jwt_secret' => 'حداقل-۳۲-کاراکتر-رمز-jwt-عوض-کنید',
    'key_pepper' => 'pepper-جدا-عوض-کنید',

    'sqlite_path' => __DIR__ . '/data/licenses.sqlite',
];