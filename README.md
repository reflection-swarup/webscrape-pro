# WebScrape Pro

[![CI](https://github.com/reflection-swarup/webscrape-pro/actions/workflows/ci.yml/badge.svg)](https://github.com/reflection-swarup/webscrape-pro/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.12](https://img.shields.io/badge/python-3.12-blue.svg)](https://www.python.org/)

**Turn websites into structured data.** A production-oriented web data extraction
platform built with Python and FastAPI for extracting, validating, cleaning and
exporting structured data from publicly accessible websites.

Submit a URL and an extraction configuration; the job runs in the background,
and the cleaned dataset comes back as CSV, Excel or JSON.

---

## Contents

- [What it does](#what-it-does)
- [What makes it different](#what-makes-it-different)
- [Architecture](#architecture)
- [Quick start](#quick-start)
- [Local development](#local-development)
- [Deployment](#deployment)
- [API reference](#api-reference)
- [Extraction configuration](#extraction-configuration)
- [The data pipeline](#the-data-pipeline)
- [Security](#security)
- [Responsible scraping](#responsible-scraping)
- [Testing](#testing)
- [Limitations](#limitations)
- [Project structure](#project-structure)
- [License](#license)

---

## What it does

| Capability | Detail |
|---|---|
| **Static scraping** | HTTPX + BeautifulSoup for server-rendered HTML |
| **JavaScript rendering** | Playwright (Chromium) for client-rendered pages |
| **Automatic mode** | Tries static first, re-renders only when the HTML comes back empty |
| **Pagination** | URL patterns (`?p={page}`), query parameters, or following a "next" link |
| **Typed fields** | `text`, `price`, `number`, `integer`, `rating`, `boolean`, `date`, `url`, `image`, `email` |
| **Cleaning** | Whitespace, Unicode normalisation, currency and separator handling, type conversion |
| **Validation** | Required fields, range checks, per-record error messages |
| **Deduplication** | By a stable URL, chosen keys, or every field |
| **Async jobs** | `QUEUED → RUNNING → COMPLETED / FAILED / CANCELLED`, with live progress |
| **Exports** | CSV (Excel-safe UTF-8), `.xlsx`, and JSON with run metadata |
| **Job history** | Status, counts, timings, errors, and a per-job activity timeline |

## What makes it different

Most scraping tools stop at "give us a CSS selector and we will fetch it".
These are the parts that go further:

### 1. Auto-detect — no CSS knowledge required

`POST /tools/autodetect` takes a bare URL, finds the largest repeating structure
on the page, and proposes a complete configuration: item selector, field names,
selectors and inferred types. Verified against real sites:

```
http://books.toscrape.com/   →  20 items, confidence 0.88
    title          h3                  text
    thumbnail      img                 image
    price_color    p.price_color       price
```

Wrapper elements that merely swallow every other field are filtered out, so you
get `£51.77` rather than `"Book Title £51.77 In stock Add to basket"`.

### 2. Dry-run preview

`POST /tools/preview` fetches one page and returns ~5 cleaned records *plus a
per-field hit rate*, in about a second. You confirm your selectors before
committing to a 50-page job — and before sending 50 requests at someone's site.

### 3. Selector drift detection

Sites change their markup, and a scraper's usual failure mode is to keep
"succeeding" while quietly returning empty columns. Every job records how often
each selector matched:

```json
{ "field": "price", "selector": ".price-was-renamed", "hit_rate": 0.0, "status": "broken" }
```

`healthy` / `degraded` / `broken` per field, surfaced in the UI and the API.

### 4. Data quality scorecard

Every job produces a 0–100 score from completeness, validity and uniqueness,
with plain-language warnings:

> Field 'price' matched on 0% of records. Its selector is probably out of date.

### 5. robots.txt compliance report

Not just obeyed — *shown*. `POST /tools/robots-check` reports whether a URL is
allowed, whether the site publishes rules at all, and any `Crawl-delay` (which
the crawler then honours). Behaviour follows RFC 9309, including refusing to
crawl when robots.txt is unreachable rather than assuming consent.

### 6. Template library

Ready configurations for common site shapes (e-commerce grid, job board, news
index, directory). Two are flagged `verified` because they run as written
against public scraping-practice sites — those are the ones used in the demo.

---

## Architecture

```
                    ┌──────────────┐
   Browser ────────▶│   Frontend   │  React + TypeScript (nginx)
                    └──────┬───────┘
                           │ /api/v1
                    ┌──────▼───────┐
                    │  FastAPI API │  validates, queues, reads, exports
                    └──┬────────┬──┘
           queue job   │        │  read/write
                    ┌──▼───┐ ┌──▼────────┐
                    │Redis │ │ PostgreSQL│
                    └──┬───┘ └──▲────────┘
                       │        │
                    ┌──▼────────┴──┐
                    │Celery worker │  fetch → extract → clean →
                    └──────┬───────┘  validate → dedupe → store
                           │
                    ┌──────▼───────┐
                    │ Target site  │  HTTPX or Playwright
                    └──────────────┘
```

`POST /scrape` returns a job ID in milliseconds. The crawl itself happens in the
worker, because holding an HTTP request open for a multi-minute scrape times out
behind any reverse proxy.

The API and worker are built from **the same image** and differ only in their
command — a worker running different code from the API that queued its job is an
unpleasant class of bug.

---

## Quick start

```bash
git clone https://github.com/reflection-swarup/webscrape-pro.git
cd webscrape-pro
cp .env.example .env          # set API_KEYS, SECRET_KEY and the Postgres password
docker compose up --build
```

| Service | URL |
|---|---|
| Frontend | <http://localhost:3000> |
| API docs (Swagger) | <http://localhost:8000/docs> |
| API docs (ReDoc) | <http://localhost:8000/redoc> |
| Health check | <http://localhost:8000/health> |

Postgres and Redis are intentionally **not** published to the host. A service
that accepts user-submitted URLs should not also expose a datastore on a host
port — that is precisely the target its SSRF guard exists to protect.

### Try it in 30 seconds

1. Open <http://localhost:3000>.
2. Click the **Demo: Book catalogue** template (it fills in the URL too).
3. Press **Preview 5 records** to see the extraction before running it.
4. Set *Maximum pages* to `3` and press **Start scraping job**.
5. Watch the live progress, then download the Excel file.

Or via the API:

```bash
# If the server has API_KEYS set, add:  -H "X-API-Key: $WEBSCRAPE_KEY"
curl -X POST http://localhost:8000/api/v1/scrape \
  -H 'Content-Type: application/json' \
  -d '{
    "target_url": "http://books.toscrape.com/catalogue/page-1.html",
    "max_pages": 3,
    "max_records": 60,
    "config": {
      "name": "Books",
      "item_selector": "article.product_pod",
      "fields": [
        {"name": "title",  "selector": "h3 a",          "type": "text",
         "extract": "attribute", "attribute": "title"},
        {"name": "price",  "selector": "p.price_color", "type": "price"},
        {"name": "url",    "selector": "h3 a",          "type": "url"}
      ],
      "pagination": {
        "mode": "url_pattern",
        "url_pattern": "http://books.toscrape.com/catalogue/page-{page}.html"
      }
    }
  }'
```

```bash
# then poll and download
curl http://localhost:8000/api/v1/scrape/<job_id>
curl -OJ "http://localhost:8000/api/v1/scrape/<job_id>/export?format=xlsx"
```

---

## Local development

### Backend

```bash
cd backend
python -m venv .venv                       # Python 3.11+
.venv/Scripts/activate                     # Windows
# source .venv/bin/activate                # macOS / Linux

pip install -r requirements-dev.txt
playwright install chromium                # only needed for JS rendering

# Postgres and Redis (or run your own)
docker compose up -d postgres redis

export POSTGRES_HOST=localhost
export REDIS_URL=redis://localhost:6379/0

alembic upgrade head
uvicorn app.main:app --reload
```

In a second terminal:

```bash
celery -A app.workers.celery_app.celery_app worker --loglevel=info --concurrency=2
```

### Frontend

```bash
cd frontend
npm install
npm run dev        # http://localhost:5173, proxies /api to localhost:8000
```

### Database migrations

```bash
alembic revision --autogenerate -m "describe the change"
alembic upgrade head
alembic check                  # fails if the models and migrations have drifted
```

`init_db()` creates tables directly on startup in development. Staging and
production use Alembic, so schema changes get reviewed rather than applied
implicitly.

---

## Deployment

[`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) walks through a free always-on
deployment on Oracle Cloud's Ampere tier, fronted by a Cloudflare Tunnel.

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

The production overlay publishes **no host ports** — ingress arrives through a
tunnel that dials outward, so the server needs no open inbound port and its IP
stays out of DNS. It also sets `ENVIRONMENT=production`, which makes the API
refuse to start unless `API_KEYS` is set.

---

## API reference

Base path: `/api/v1`. Full interactive documentation at `/docs`.

### Jobs

| Method | Endpoint | Purpose |
|---|---|---|
| `POST` | `/scrape` | Create a job. Returns `202` with a job ID. |
| `GET` | `/scrape/{job_id}` | Status, progress, timeline, quality and health reports |
| `GET` | `/scrape/{job_id}/results` | Extracted records (`limit`, `offset`, `valid_only`) |
| `GET` | `/scrape/{job_id}/export?format=csv\|xlsx\|json` | Download the dataset |
| `POST` | `/scrape/{job_id}/cancel` | Cancel a queued or running job |
| `DELETE` | `/scrape/{job_id}` | Delete a job and its records |
| `GET` | `/jobs` | Job history (`limit`, `offset`, `status`) |

### Tools

| Method | Endpoint | Purpose |
|---|---|---|
| `POST` | `/tools/autodetect` | Propose a configuration from a URL alone |
| `POST` | `/tools/preview` | Dry-run a configuration against one page |
| `POST` | `/tools/robots-check` | Check a URL against its site's robots.txt |

All three take `target_url`; `preview` also takes a `config`:

```bash
curl -X POST http://localhost:8000/api/v1/tools/autodetect   -H 'Content-Type: application/json'   -d '{"target_url": "http://books.toscrape.com/"}'
```

```bash
curl -X POST http://localhost:8000/api/v1/tools/preview   -H 'Content-Type: application/json'   -d '{
    "target_url": "http://books.toscrape.com/catalogue/page-1.html",
    "config": {
      "name": "Books",
      "item_selector": "article.product_pod",
      "fields": [{"name": "price", "selector": "p.price_color", "type": "price"}]
    }
  }'
```

`autodetect` returns a `suggested_config` ready to paste into `/scrape`, plus
sample records. `preview` returns ~5 cleaned records and a `field_hit_rate` per
field, so you can confirm selectors before committing to a full run.

### Configurations

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/configs/templates` | Built-in templates |
| `GET` `POST` | `/configs` | List / save configurations |
| `GET` `PATCH` `DELETE` | `/configs/{id}` | Read / update / delete |
| `POST` | `/configs/from-template/{key}` | Clone a template into an editable copy |

### Errors

Every failure returns the same shape. Tracebacks, SQL and internal hostnames are
logged server-side and never serialised into a response.

```json
{ "code": "blocked_url", "message": "The submitted URL points to a network location that is not allowed." }
```

| Code | Status | Meaning |
|---|---|---|
| `invalid_url` | 400 | Malformed URL, unsupported scheme, or unresolvable host |
| `blocked_url` | 400 | Private, loopback, link-local target, or a non-web port |
| `robots_disallowed` | 403 | robots.txt disallows this path for our user agent |
| `job_not_found` | 404 | No such job |
| `job_not_exportable` | 409 | The job has not produced any records yet |
| `validation_error` | 422 | Request body failed validation (includes a `problems` list) |
| `rate_limited` | 429 | Too many requests |
| `fetch_failed` / `fetch_timeout` | 502 / 504 | The target site failed or timed out |

---

## Extraction configuration

The minimal form works as written:

```json
{
  "name": "Product Scraper",
  "fields": [
    {"name": "product_name", "selector": ".product-title"},
    {"name": "price",        "selector": ".price"}
  ]
}
```

`item_selector` is optional — when omitted it is inferred from the field
selectors. Everything else has a sensible default.

### Full schema

```jsonc
{
  "name": "Product Scraper",
  "item_selector": ".product",       // repeating container; inferred if omitted
  "render": "auto",                  // "static" | "dynamic" | "auto"
  "wait_for_selector": ".loaded",    // dynamic mode only
  "delay_seconds": 1.0,              // politeness delay between pages
  "dedupe_keys": ["product_url"],    // empty = a URL field, else every field

  "fields": [
    {
      "name": "price",               // output column name
      "selector": ".price",          // CSS, relative to the item container
      "type": "price",               // drives cleaning and validation
      "extract": "text",             // "text" | "html" | "attribute"
      "attribute": null,             // required when extract = "attribute"
      "required": false,             // missing value fails the record
      "default": null,               // used when nothing matches
      "regex": "\\$([0-9.]+)",       // optional narrowing; group 1 wins
      "multiple": false,             // collect every match
      "separator": " | "             // join string when multiple = true
    }
  ],

  "pagination": {
    "mode": "url_pattern",           // "none" | "url_pattern" | "query_param" | "next_selector"
    "url_pattern": "https://site.com/p?page={page}",
    "next_selector": "li.next a",
    "query_param": "page",
    "start_page": 1,
    "step": 1
  }
}
```

Use `:scope` as a selector to read an attribute from the item element itself:

```json
{"name": "sku", "selector": ":scope", "extract": "attribute", "attribute": "data-sku"}
```

Image fields look past lazy-loading placeholders (`data-src`, `srcset`) rather
than returning a base64 spacer GIF.

---

## The data pipeline

```
RAW HTML → EXTRACTION → NORMALISATION → VALIDATION → DEDUPLICATION → FINAL DATA
```

Normalisation examples, all covered by tests:

| Raw | Type | Cleaned |
|---|---|---|
| `"$1,299.99"` | `price` | `1299.99` |
| `"1.299,99 EUR"` | `price` | `1299.99` |
| `"  Product   Name  "` | `text` | `"Product Name"` |
| `"4.8 stars"` | `rating` | `4.8` |
| `"star-rating Three"` | `rating` | `3.0` |
| `"85%"` | `rating` | `4.25` |
| `"In stock (22 available)"` | `boolean` | `true` |
| `"15 March 2024"` | `date` | `"2024-03-15"` |
| `"MailTo:Foo@Example.COM"` | `email` | `"foo@example.com"` |

**Invalid records are kept, not dropped.** If a selector breaks halfway through
a site you see 40 valid rows and 60 rows explaining what went wrong, rather than
a silently short export. Exports contain only valid records by default;
`?include_invalid=true` returns everything.

---

## Security

Users submit arbitrary URLs, which makes SSRF the primary threat. The guard
([`app/core/security.py`](backend/app/core/security.py)) enforces:

- **`http`/`https` only** — no `file://`, `gopher://`, `ftp://`.
- **No embedded credentials** (`http://user:pass@host`).
- **Standard web ports only** (80, 443, 8080, 8443), so the scraper cannot be
  used to probe Redis on 6379 or Postgres on 5432.
- **Every resolved address must be public.** Loopback, RFC1918, link-local
  (including the cloud metadata address `169.254.169.254`), CGNAT, IPv4-mapped
  IPv6, 6to4, Teredo, multicast and reserved ranges are refused. A hostname with
  one public and one private A-record is refused entirely.
- **Connections are pinned to the verified IP**, with the original hostname sent
  as SNI and `Host`. Certificate verification still happens against the real
  hostname, which closes the DNS-rebinding window between validation and connect.
- **Redirects are followed manually**, re-validating every hop. A public URL that
  302s to `http://169.254.169.254/` is stopped at the second hop.
- **In-browser requests are intercepted too** — a rendered page cannot use
  `fetch()` to reach an internal address.

### Authentication

Every endpoint except `/health` requires an API key in the `X-API-Key` header.

```bash
curl -H "X-API-Key: $WEBSCRAPE_KEY" http://localhost:8000/api/v1/jobs
```

Keys are configured as comma-separated `label:secret` pairs:

```bash
API_KEYS=alice:Zx9...,demo:Qp4...
# generate one:
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

- **The label is the owner.** It is written to `user_id` on every job and saved
  configuration, so each key sees only its own work. Another key's job returns
  `404`, not `403` — `403` would confirm the ID exists.
- **Comparison is constant-time** (`hmac.compare_digest`), and every configured
  key is checked even after a match, so response timing reveals neither which
  key matched nor how many exist.
- **A missing key and a wrong key return an identical body.** The difference is
  useful only to someone guessing.
- **Unset `API_KEYS` leaves the API open**, which is convenient locally and
  refused outright in production: `ENVIRONMENT=production` with no keys raises
  at startup rather than serving an anonymous scraping proxy to the internet.

Other controls:

| Control | Default |
|---|---|
| Max pages / records per job | 50 / 5,000 |
| Max response size | 5 MB, enforced while streaming |
| Request timeout / job duration | 20 s / 15 min |
| Rate limit on `POST /scrape` | 10 per minute per client |
| CSV formula injection | Cells starting `=`, `+`, `-`, `@` are prefixed so spreadsheets never execute scraped text |
| Authentication | API key per caller; required in production |
| Container user | Non-root (`uid 10001`) |
| Error responses | `{code, message}` only — never a traceback |

---

## Responsible scraping

This tool is built for **publicly accessible data on sites where automated
access is permitted**. It is your responsibility to confirm that before you run
a job.

What the platform does:

- Checks `robots.txt` before every job and refuses disallowed paths.
- Honours `Crawl-delay` when a site publishes one.
- Refuses to crawl when `robots.txt` is unreachable (5xx), rather than assuming
  consent — RFC 9309 behaviour.
- Identifies itself honestly as `WebScrapePro/1.0` with a link to the project.
  It does **not** impersonate a browser.
- Rate-limits itself and delays between page requests by default.

What it deliberately does **not** do:

- No CAPTCHA solving or evasion.
- No bypassing logins, paywalls or anti-bot protections.
- No proxy rotation, header spoofing or fingerprint evasion.

Before scraping, check the site's Terms of Service, `robots.txt`, and any
applicable privacy, copyright or database-rights obligations. Personal data
carries obligations under GDPR and similar laws even when it is publicly
visible — collect it only with a lawful basis.

---

## Testing

```bash
cd backend
pytest                              # 230 tests, no network or containers needed
pytest --cov=app --cov-report=term-missing
ruff check .
```

```bash
cd frontend
npm run lint                        # tsc --noEmit
npm run build
```

The suite runs fully offline: SQLite in memory, HTTP mocked with `respx`, and
HTML fixtures for the extraction tests. Coverage focuses on the parts where bugs
are expensive:

- **`test_security.py`** — 41 SSRF cases: metadata endpoints, CGNAT, IPv4-mapped
  IPv6, DNS rebinding, mixed public/private records, internal ports.
- **`test_auth.py`** — 41 cases: key parsing, the production startup guard,
  that every v1 route is gated, and that one key cannot read, export, cancel
  or delete another key's job.
- **`test_pipeline.py`** — end-to-end runs: pagination, deduplication across
  pages, all three robots.txt outcomes, drift detection, cancellation, and that
  failures never leak internals.
- **`test_cleaner.py`** — every normalisation example above.
- **`test_api.py`** — the full endpoint contract, including that error bodies
  contain only `{code, message}`.
- **`test_extractor.py`**, **`test_units.py`** — extraction, inference,
  auto-detect, validation, pagination edge cases, export sanitisation.

---

## Limitations

Worth stating plainly:

- **Auto-detect is a heuristic.** It works well on conventional list markup and
  poorly on unusual layouts. It reports a confidence score and is always a
  suggestion — always confirm with preview.
- **Non-verified templates are starting points, not working configurations.**
  Every site names its classes differently.
- **Authentication is a shared-key scheme, not user accounts.** Keys are issued
  by editing `API_KEYS` and restarting; there is no self-service sign-up,
  password reset or role model. That is the right size for a single-operator
  service, and the wrong size for a multi-tenant product.
- **Sites behind login walls, CAPTCHAs or anti-bot services are out of scope**
  by design, not by omission.
- **Exports are generated on demand** and held in memory. A 5,000-row export is
  comfortable; much larger would want streaming.
- **The politeness delay is per job, not per domain.** Two concurrent jobs
  against the same site do not currently coordinate.

---

## Project structure

```
webscrape-pro/
├── backend/
│   ├── app/
│   │   ├── api/routes/     scrape.py  jobs.py  exports.py  configs.py  tools.py
│   │   ├── core/           config.py  security.py  errors.py  logging.py
│   │   ├── db/             base.py  session.py
│   │   ├── models/         job.py  record.py  scraping_config.py
│   │   ├── schemas/        extraction.py  scrape.py  job.py  common.py
│   │   ├── services/       fetcher.py  browser.py  robots.py  extractor.py
│   │   │                   autodetect.py  cleaner.py  validator.py  dedupe.py
│   │   │                   paginator.py  quality.py  exporter.py  pipeline.py
│   │   ├── workers/        celery_app.py  tasks.py
│   │   └── main.py
│   ├── migrations/         Alembic
│   ├── tests/              230 tests + HTML fixtures
│   └── Dockerfile
├── frontend/
│   ├── src/
│   │   ├── components/     ConfigBuilder.tsx  common.tsx
│   │   ├── pages/          NewJobPage.tsx  JobDetailPage.tsx  HistoryPage.tsx
│   │   ├── services/       api.ts
│   │   └── types/          index.ts
│   ├── nginx.conf
│   └── Dockerfile
├── docs/
├── docker-compose.yml
├── .env.example
└── README.md
```

## Tech stack

**Backend** — Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2.0, Celery, Redis,
PostgreSQL, HTTPX, BeautifulSoup + lxml, Playwright, pandas, openpyxl.
**Frontend** — React 18, TypeScript, Vite, React Router.
**Infrastructure** — Docker, docker compose, nginx, Alembic.

## License

MIT — see [LICENSE](LICENSE).
