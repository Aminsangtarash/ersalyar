# Eitaa Sender — License API

## Quick start (local)

```bash
cd license_server
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
set LICENSE_ADMIN_SECRET=your-admin-secret
set LICENSE_JWT_SECRET=your-jwt-secret
set LICENSE_KEY_PEPPER=your-pepper
python app.py
```

- Health: `GET http://127.0.0.1:8765/health`
- Admin panel: `http://127.0.0.1:8765/admin?token=your-admin-secret`
- Create keys via API: `POST /admin/keys` with header `Authorization: Bearer your-admin-secret` and JSON `{"count":1,"note":"customer"}`

## Docker

```bash
cd license_server
export LICENSE_ADMIN_SECRET=...
export LICENSE_JWT_SECRET=...
export LICENSE_KEY_PEPPER=...
docker compose up -d --build
```

Point the desktop app at the server with `EITAA_LICENSE_API=https://your-host` before building the release EXE (or set in `licensing/config.py` for production).

## Security notes

- Use HTTPS in production (reverse proxy).
- Change all default secrets.
- Activation keys are one-time: first successful `redeem` consumes the code permanently.