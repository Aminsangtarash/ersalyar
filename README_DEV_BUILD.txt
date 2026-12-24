ارسال‌یار ایتا — راهنمای ساخت (فقط توسعه‌دهنده)

مشتری فقط فایل EitaaSenderDesktop.exe (+ README_FA.txt) دریافت می‌کند؛ هیچ فایل .py داخل بسته فروش نیست.

ساخت release:
1. Windows 64-bit، Python 3.10+
2. از ریشه پروژه: build_release.cmd
3. خروجی: dist\EitaaSenderDesktop.exe

پیش‌نیاز اجرای EXE روی سیستم کاربر:
- Google Chrome نصب‌شده
- برای لایسنس: سرور license_server در دسترس (پیش‌فرض http://127.0.0.1:8765)
- متغیر EITAA_LICENSE_API برای آدرس سرور production هنگام ساخت یا در licensing/config.py

نصب‌کننده قدیمی (ساخت روی PC مشتری):
- devtools\installer\Setup.cmd
- devtools\installer\SetupGUI.cs / Setup.vbs
این مسیر فقط داخلی است و داخل بسته فروش قرار نگیرد.

غیرفعال کردن لایسنس در توسعه:
set LICENSE_ENFORCE=0

اجرای سرور لایسنس:
cd license_server && python app.py
(جزئیات در license_server\README.md)