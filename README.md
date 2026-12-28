# SalesDash

Django sales analytics app: upload CSVs, explore metrics with filters and charts, export reports, run Prophet forecasts, and ask optional AI questions about your data.

**Live stack:** Django 5 · Pandas · Plotly · Prophet · ReportLab · WhiteNoise · Vercel + Neon Postgres

---

## Features

- **CSV upload** — Import sales rows (append or replace); download a sample template
- **Interactive dashboard** — Revenue, leads, conversions, rankings, sparklines, and Plotly charts with date / product / region filters
- **ML dashboard** — Prophet revenue forecast, trend analysis, anomaly detection, and product performance
- **Exports** — Filtered CSV, Excel, and PDF reports
- **AI chat** (optional) — Ask natural-language questions about your uploaded data (Groq or Mistral)
- **Auth** — Sign up, login, per-user data isolation
- **Dark / light theme** on the marketing and app UI

---

## Tech stack

| Layer | Tools |
|-------|--------|
| Backend | Django 5.2, SQLite (local) / Postgres (`DATABASE_URL`) |
| Data | Pandas, NumPy |
| Charts | Plotly.js (dashboard), ReportLab vector charts (PDF) |
| Forecasting | Prophet |
| Reports | openpyxl, ReportLab |
| AI | Groq or Mistral API (optional) |
| Deploy | Vercel (`vercel.json`) with Neon Postgres; Railway config also included |

---

## Quick start

### Prerequisites

- Python 3.11+
- (Optional) [Groq API key](https://console.groq.com/keys) (free tier) or Mistral key for dashboard chat

### Setup (Windows / PowerShell)

```powershell
git clone https://github.com/AufBhau/Sales_dashboard.git
cd Sales_dashboard

python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt

copy .env.example .env
# Edit .env — set DJANGO_SECRET_KEY; add GROQ_API_KEY if you want AI chat

python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

Open [http://127.0.0.1:8000/](http://127.0.0.1:8000/)

### Setup (macOS / Linux)

```bash
git clone https://github.com/AufBhau/Sales_dashboard.git
cd Sales_dashboard

python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# Edit .env as above

python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

---

## Environment variables

Copy `.env.example` → `.env`. Never commit `.env`.

| Variable | Purpose |
|----------|---------|
| `DJANGO_DEBUG` | `True` locally, `False` in production |
| `DJANGO_SECRET_KEY` | Required when `DEBUG=False` |
| `DJANGO_ALLOWED_HOSTS` | Comma-separated hosts |
| `CSRF_TRUSTED_ORIGINS` | Full origins, e.g. `https://example.com`. Vercel hostnames are added automatically |
| `GROQ_API_KEY` | Enables AI chat (free tier) |
| `MISTRAL_API_KEY` | Alternative AI chat provider, needs billing |
| `DATABASE_URL` | Postgres URL in production (`dj-database-url`); defaults to SQLite |

---

## CSV format

Required columns:

```text
date, product, region, revenue, leads, conversions
```

| Column | Type | Notes |
|--------|------|--------|
| `date` | date | e.g. `2025-01-15` |
| `product` | string | Product name |
| `region` | string | Region / market |
| `revenue` | number | Sales amount |
| `leads` | integer | Lead count |
| `conversions` | integer | Conversion count |

Sample generators in the repo:

- `generate_small_dataset.py`
- `generate_sales_data.py`
- `generate_realistic_sales_data.py`

Or download a template from **Upload → sample CSV template** (or `/sample-csv/` when logged in).

**Forecasting tip:** Prophet needs at least **10 distinct dates** of history.

---

## Main routes

| Path | Description |
|------|-------------|
| `/` | Marketing home |
| `/signup/`, `/login/`, `/logout/` | Auth |
| `/dashboard/` | Metrics & charts |
| `/ml_dashboard/` | Forecast, trends, anomalies |
| `/upload/` | CSV import |
| `/export/`, `/export-excel/`, `/export-pdf/` | Filtered exports |
| `/delete/` | Clear your sales data |
| `/chat/` | AI chat API endpoint |

---

## Project structure

```text
sales_dashboard/
├── analytics/           # App: models, views, ML, AI, PDF, forms
├── config/              # Django settings, URLs, WSGI/ASGI
├── templates/analytics/ # HTML templates
├── static/              # Static assets
├── media/               # Uploaded files (gitignored)
├── manage.py
├── requirements.txt
├── vercel.json         # Vercel deploy config
├── Procfile             # Gunicorn process
├── railway.json         # Railway deploy config
└── .env.example
```

---

## Tests

```bash
python manage.py test
```

Run with `DJANGO_DEBUG=True` (set in your local `.env`).

---

## Deploy on Vercel (free) with Neon

1. Create a Neon project in **Singapore** (`aws-ap-southeast-1`), next to the app's `sin1` region, and copy its **pooled** connection string.
2. Import the GitHub repo in Vercel. Django is detected automatically.
3. Before the first deploy, add these environment variables:

| Variable | Value |
|----------|-------|
| `DATABASE_URL` | Neon pooled connection string |
| `DJANGO_SECRET_KEY` | Long random string |
| `GROQ_API_KEY` | Optional, enables AI chat |

Each deploy runs migrations and creates the cache table (see `buildCommand` in `vercel.json`).

Differences on Vercel: uploads are limited to 4.3 MB, original CSV files are not kept (only the imported rows), and rate limits are stored in Postgres so all instances share them.

---

## Deploy on Railway

`railway.json` runs migrate, collectstatic, then Gunicorn.

1. Connect the GitHub repo to Railway
2. Add a Postgres plugin (sets `DATABASE_URL`)
3. Set environment variables:

| Variable | Example |
|----------|---------|
| `DJANGO_DEBUG` | `False` |
| `DJANGO_SECRET_KEY` | Long random string |
| `CSRF_TRUSTED_ORIGINS` | `https://YOUR_APP.up.railway.app` |
| `MISTRAL_API_KEY` | (optional) for chat |
| `DATABASE_URL` | From Railway Postgres |

---

## Troubleshooting

- **CSRF 403 on login (especially Brave):** Disable Shields for `127.0.0.1`, clear site cookies for `127.0.0.1` / `localhost`, hard-refresh, then try again (or use Chrome/Edge Incognito).
- **Forecast empty / error:** Upload more daily history (≥ 10 distinct dates). Confirm `prophet` installed from `requirements.txt`.
- **AI chat disabled:** Set a valid `GROQ_API_KEY` or `MISTRAL_API_KEY` in `.env` and restart the server.

---

## License

Private / personal project unless otherwise stated. Add a license file if you open-source it.
