# SalesDash

Upload your sales CSVs and get an interactive dashboard, a 30-day revenue forecast, downloadable reports, and an AI assistant that answers questions about your numbers.

**[Open the live demo](https://sales-dashboard-opal-eta.vercel.app/demo/)** (no signup) · Python · Django 5.2 · PostgreSQL · Prophet · Plotly · Vercel

![SalesDash overview: KPIs, insights and charts](docs/dashboard.png)

![30-day revenue forecast with a 95% confidence band](docs/forecast.png)

**Try it:** the [demo](https://sales-dashboard-opal-eta.vercel.app/demo/) opens a read-only dashboard with 78,784 rows of synthetic sales. To test importing, create an account and upload [`sales_data_full_year.csv`](sales_data_full_year.csv) from **Data → Upload CSV**.

---

## Features

- **CSV import** with append or replace. Invalid rows are skipped and counted, not silently accepted.
- **Dashboard** with KPIs, automatic insights, rankings and charts, filtered by date, product and region, with comparison to the previous period.
- **Forecasting** with Prophet, plus growth trends, anomaly detection (z-score) and product performance scores.
- **Reports** in CSV, Excel and PDF that respect the active filters.
- **AI chat** that answers questions from a summary of your data (Groq, or Mistral).
- **One-click demo** in a shared, read-only account.
- **Accounts** with each user's data kept separate, and light and dark themes.

---

## How it works

```mermaid
flowchart LR
    U[Browser] --> V[Django on Vercel]
    V --> DB[(Neon Postgres)]
    V --> P[Prophet forecast]
    V --> R[ReportLab / openpyxl reports]
    V --> A[Groq AI chat]
```

| Layer | Tools |
|-------|-------|
| Backend | Django 5.2 |
| Database | PostgreSQL on Neon (production), SQLite (local) |
| Data and forecasting | Pandas, Prophet |
| Charts | Plotly.js in the browser, ReportLab vector charts in PDFs |
| Reports | ReportLab, openpyxl |
| AI chat | Groq or Mistral API |
| Hosting | Vercel |

### Engineering notes

- **Aggregation happens in SQL.** Dashboard totals, rankings and chart data come from grouped queries, backed by composite indexes that start with the user, instead of loading rows into Python.
- **Imports are chunked.** CSVs are read 5,000 rows at a time, validated with Pandas, and inserted with `bulk_create` inside one transaction, so a failed import changes nothing.
- **PDF reports do not need a browser.** Charts were first rendered through headless Chrome. Drawing them directly with ReportLab cut a 78,784-row report from about 10 s and over 1 GB of memory to about 0.2 s and under 300 MB (measured locally).
- **It runs without a permanent disk.** On Vercel, imports are never written to storage, and rate limits and cached forecasts live in Postgres so all instances share them.
- **Security:** database constraints reject bad values, spreadsheet exports neutralise formula injection, chart data is escaped, and login, signup and chat are rate limited.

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

- `generate_small_dataset.py` → `sales_data_30_days.csv`
- `generate_sales_data.py` → `sales_data_full_year.csv`
- `generate_realistic_sales_data.py` → `sales_data_realistic.csv`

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
├── docs/                # README screenshots
├── media/               # Local uploads (created on first import, gitignored)
├── manage.py
├── requirements.txt
├── vercel.json          # Vercel deploy config
└── .env.example
```

---

## Tests

```bash
python manage.py test
```

Needs `DJANGO_DEBUG=True` in your local `.env`. The suite covers uploads, exports, forecasting, access rules, security and the hosting-specific behaviour.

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

Each deploy runs migrations, creates the cache table and loads the demo account if it is missing (see `buildCommand` in `vercel.json`).

Differences on Vercel: uploads are limited to 4.3 MB, original CSV files are not kept (only the imported rows), and rate limits are stored in Postgres so all instances share them.

---

## Troubleshooting

- **CSRF 403 on login (especially Brave):** Disable Shields for `127.0.0.1`, clear site cookies for `127.0.0.1` / `localhost`, hard-refresh, then try again (or use Chrome/Edge Incognito).
- **Charts do not appear:** an ad or script blocker (such as Brave Shields) may be blocking `cdn.plot.ly`.
- **Forecast empty / error:** Upload more daily history (≥ 10 distinct dates). Confirm `prophet` installed from `requirements.txt`.
- **AI chat disabled:** Set a valid `GROQ_API_KEY` or `MISTRAL_API_KEY` in `.env` and restart the server.

---

## License

Personal portfolio project by [Anuj Srivastava](https://github.com/AufBhau). No open-source license has been granted.
