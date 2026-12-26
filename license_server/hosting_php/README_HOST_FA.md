# نسخه هاست اشتراکی (PHP) — بدون VPS

برای **هاست معمولی** (cPanel / DirectAdmin / Plesk) با **PHP**؛ نیازی به Python یا Docker نیست.

## ملزومات هاست

| مورد | لازم است |
|------|-----------|
| PHP | **8.0+** (ترجیحاً 8.1 یا 8.2) |
| افزونه SQLite | `pdo_sqlite` (اغلب فعال است) |
| Apache + **mod_rewrite** | برای `.htaccess` |
| SSL | **HTTPS** (Let’s Encrypt در cPanel) |
| MySQL | **لازم نیست** (دیتابیس فایل SQLite است) |
| SSH / VPS | **لازم نیست** |
| Cron | **لازم نیست** |

**هاست اشتراکی ارزان** با PHP برای این کار کافی است. فقط استعلام API سبک + پنل مدیریت کلید.

## نصب (۵ مرحله)

1. در cPanel یک **ساب‌دامنه** بسازید، مثلاً `license.domin.com` (Document Root معمولاً `public_html/license`).

2. محتوای پوشه [`site/`](site/) را با FTP/File Manager آپلود کنید (شامل پوشه **`downloads/`** با فایل‌های نمونه اکسل):
   - `index.php`
   - `.htaccess`
   - `lib/`
   - `data/`
   - `config.sample.php`

3. `config.sample.php` را کپی کنید به **`config.php`** و سه رمز را عوض کنید (`admin_secret`, `jwt_secret`, `key_pepper`).

4. اگر نصب در **زیرپوشه** است (مثلاً `public_html/license/`):
   - در `config.php` بگذارید: `'base_path' => '/license'`
   - در `.htaccess` خط `RewriteBase /license/`

5. تست:
   - `https://license.domin.com/health` → `{"ok":true}`
   - `https://license.domin.com/admin` → صفحه ورود پنل (جدول کلیدها + **شناسه ایتا** پس از bind، جست‌وجو، آزادسازی کلید گیرکرده)

پوشه `data/` باید **قابل نوشتن** باشد (خیلی وقت‌ها 755 یا 775).

## اتصال برنامه دسکتاپ

آدرس API = همان دامنه (بدون /admin):

```text
https://license.domin.com
```

قبل از build:

```powershell
$env:EITAA_LICENSE_API = "https://license.domin.com"
```

## تفاوت با نسخه Python

| | هاست PHP (`hosting_php/site`) | Python (`license_server` روی VPS) |
|--|------------------------------|-----------------------------------|
| محل اجرا | هاست اشتراکی | VPS / Docker |
| پنل | `/admin` | `/admin` |
| API | همان مسیرهای `/v1/...` | همان |

کلیدها یکبارمصرف هستند؛ در پنل تا **اتصال کامل به حساب ایتا** (bind) وضعیت کلید **«در انتظار ورود»** است و فقط بعد از bind به **«مصرف‌شده»** می‌رود. مشتری می‌تواند همان کلید را روی **همان دستگاه** دوباره وارد کند تا توکن bind تازه بگیرد (تا وقتی bind نشده).

اگر قبلاً نسخه قدیمی API را داشتید و بعضی کلیدها زود «مصرف‌شده» شده‌اند ولی هنوز bind نشده‌اند، یک‌بار در phpMyAdmin/SQLite این را اجرا کنید (پشتیبان بگیرید):

```sql
UPDATE activation_keys SET status = 'pending_bind', redeemed_at = NULL
WHERE status = 'redeemed'
  AND license_id IN (SELECT id FROM licenses WHERE status = 'pending_bind');
```

## پشتیبان

فایل `data/licenses.sqlite` را دوره‌ای دانلود کنید.