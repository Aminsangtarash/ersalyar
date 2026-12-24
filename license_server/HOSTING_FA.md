# استقرار پنل لایسنس روی هاست

## چه نوع هاستی لازم است؟

| مورد | حداقل | توصیه |
|------|--------|--------|
| نوع سرویس | **VPS** یا **Cloud** با Python یا Docker | همان |
| هاست اشتراکی فقط PHP (cPanel معمولی) | **مناسب نیست** | — |
| RAM | 512 MB | 1 GB |
| CPU | 1 هسته | 1 هسته |
| دیسک | 2 GB آزاد | 5 GB |
| سیستم‌عامل | Linux (Ubuntu 22.04+) | همان |
| Python | 3.10 تا 3.12 | 3.12 |
| دامنه | یک ساب‌دامنه مثلاً `license.example.com` | + **SSL رایگان** (Let's Encrypt) |
| ترافیک | سبک (validate + گاهی redeem) | — |

سرویس‌هایی که معمولاً بدون دردسر جواب می‌دهند: **VPS ایرانی/خارجی**، **Hetzner**، **DigitalOcean**، **Railway**، **Render**، **Fly.io** (با Docker).

## روی سرور چه نصب شود؟

1. **Docker + Docker Compose** (ساده‌ترین)  
   یا Python 3.12 + `pip install -r requirements.txt`
2. **Nginx** یا **Caddy** جلوی برنامه برای **HTTPS**
3. پوشهٔ پایدار برای دیتابیس SQLite (`license_server/data`)

## متغیرهای محیطی (اجباری در production)

| متغیر | کاربرد |
|--------|--------|
| `LICENSE_ADMIN_SECRET` | رمز ورود پنل (`/admin`) — طولانی و تصادفی |
| `LICENSE_JWT_SECRET` | امضای توکن لایسنس — حداقل ۳۲ کاراکتر |
| `LICENSE_KEY_PEPPER` | هش کلیدهای یکبارمصرف — جدا از دو مورد بالا |
| `LICENSE_HOST` | معمولاً `0.0.0.0` |
| `LICENSE_PORT` | داخل سرور مثلاً `8765` (پشت Nginx) |

## استقرار با Docker (پیشنهادی)

```bash
cd license_server
export LICENSE_ADMIN_SECRET='...'
export LICENSE_JWT_SECRET='...'
export LICENSE_KEY_PEPPER='...'
docker compose up -d --build
```

پنل: `https://license.example.com/admin`  
API سلامت: `GET https://license.example.com/health`

## اتصال برنامه دسکتاپ

قبل از `build_release.cmd` آدرس نهایی را بگذارید:

```powershell
$env:EITAA_LICENSE_API = "https://license.example.com"
```

یا `DEFAULT_API_BASE` در `licensing/config.py` را عوض کنید.

## Nginx (خلاصه)

- پروکسی به `http://127.0.0.1:8765`
- هدرهای `Host` و `X-Forwarded-For`
- گواهی SSL روی پورت 443
- فقط `/admin` را با IP محدود کنید (اختیاری ولی خوب است)

## پشتیبان‌گیری

فایل `license_server/data/licenses.sqlite3` را دوره‌ای کپی کنید؛ همه کلیدها و لایسنس‌ها آنجاست.

## چک‌لیست بعد از بالا آمدن

1. `https://دامنه/health` → `{"ok":true}`
2. ورود به `/admin` با `LICENSE_ADMIN_SECRET`
3. ساخت یک کلید تست و redeem در برنامه دسکتاپ