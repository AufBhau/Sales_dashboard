# Sales Analytics Dashboard

Django app for uploading sales CSVs, filtering metrics, exporting reports, ML forecasts (Prophet), and an optional Mistral AI chat assistant.

## Quick start (local)

```powershell
cd sales_dashboard
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
# Edit .env — set DJANGO_SECRET_KEY and MISTRAL_API_KEY (optional for chat)
.\venv\Scripts\python.exe manage.py migrate
.\venv\Scripts\python.exe manage.py createsuperuser
.\venv\Scripts\python.exe manage.py runserver
```

Open http://127.0.0.1:8000/

### Environment variables

See `.env.example`. Important ones:

| Variable | Purpose |
|----------|---------|
| `DJANGO_DEBUG` | `True` locally, `False` in production |
| `DJANGO_SECRET_KEY` | Required when `DEBUG=False` |
| `DJANGO_ALLOWED_HOSTS` | Comma-separated hosts |
| `CSRF_TRUSTED_ORIGINS` | Full origins, e.g. `https://your-app.up.railway.app` |
| `MISTRAL_API_KEY` | Enables dashboard AI chat |
| `DATABASE_URL` | Postgres URL in production (`dj-database-url`); defaults to SQLite |

### CSV format

Required columns:

`date, product, region, revenue, leads, conversions`

Download a template from **Upload → sample CSV template** (or `/sample-csv/` when logged in).

## Main URLs

- `/` — marketing home  
- `/signup/`, `/login/` — auth  
- `/dashboard/` — metrics & charts  
- `/ml_dashboard/` — Prophet forecast / trends / anomalies  
- `/upload/` — CSV import (append or replace)  
- `/export/`, `/export-excel/` — filtered exports  

## Railway deploy

`railway.json` runs migrate, collectstatic, then Gunicorn.

Set at least:

- `DJANGO_DEBUG=False`
- `DJANGO_SECRET_KEY` (long random string)
- `MISTRAL_API_KEY` (if using chat)
- `CSRF_TRUSTED_ORIGINS=https://YOUR_APP.up.railway.app`
- `DATABASE_URL` (Railway Postgres)

## Notes

- If login shows CSRF 403 in Brave, disable Shields for `127.0.0.1` and clear site cookies, then hard-refresh.
- Prophet needs enough **distinct dates** (10+) for forecasting.
