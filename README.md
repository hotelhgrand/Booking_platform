<div align="center">

# HotelHGrand — Multi-Branch Hotel Booking & Operations Platform

**Full-stack hospitality reservation, front-desk operations, staff payroll, finance, and multi-owner administration platform for HotelHGrand (HR Grand), Hyderabad.**

![CI](https://github.com/hotelhgrand/Booking_platform/actions/workflows/ci.yml/badge.svg)
![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=white)
![TypeScript](https://img.shields.io/badge/TypeScript-5.7-3178C6?logo=typescript&logoColor=white)
![Vite](https://img.shields.io/badge/Vite-6-646CFF?logo=vite&logoColor=white)
![Flask](https://img.shields.io/badge/Flask-3.1-000000?logo=flask&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-Supabase%20%2F%20pg8000-4169E1?logo=postgresql&logoColor=white)
![Vercel](https://img.shields.io/badge/Deploy-Vercel%20Serverless-000000?logo=vercel&logoColor=white)

[Quick Start](#local-development-setup) · [Architecture](#architecture) · [API Reference](#api-overview) · [Vercel Deployment](#deployment) · [Security](#security--observability) · [Checklist](#pre-launch-checklist)

</div>

---

## Overview

**HotelHGrand** unifies the public guest booking experience and internal hotel operations across four Hyderabad branches in a single monorepo:

- **Public Guest Experience** — Account-free browsing and booking for hourly and full-day stays, transparent duration packages, automated backend room allocation, Razorpay online checkout, booking lookup, receipts, and post-stay feedback.
- **Management & Operations Experience** — Dedicated role-based portals for **Receptionists / Branch Managers** (front-desk desk, walk-in/offline bookings, check-in/out queues, room inventory) and **Owners** (multi-owner invitations, staff & payroll, branch/company/consolidated finance, P&L, media, SMTP settings, and audit trails).

> **Status:** Active development. Source code and automated tests are verified locally; live production readiness requires completing the [Pre-Launch Checklist](#pre-launch-checklist) (production Supabase credentials, Razorpay live KYC & webhook verification, SMTP delivery test, and cron scheduling).

---

## Table of Contents

1. [Architecture](#architecture)
2. [Branches](#branches)
3. [Key Features](#key-features)
4. [Roles & Access Control](#roles--access-control)
5. [Business & Booking Rules](#business--booking-rules)
6. [Technology Stack](#technology-stack)
7. [Project Structure](#project-structure)
8. [API Overview](#api-overview)
9. [Local Development Setup](#local-development-setup)
10. [Database Bootstrap & Migrations](#database-bootstrap--migrations)
11. [Environment Configuration](#environment-configuration)
12. [Deployment](#deployment)
13. [Testing & CI/CD](#testing--cicd)
14. [Security & Observability](#security--observability)
15. [Pre-Launch Checklist](#pre-launch-checklist)
16. [Additional Documentation](#additional-documentation)
17. [Repository](#repository)

---

## Architecture

The platform is engineered to run seamlessly as either a **complete Vercel serverless deployment** (static SPA + Python serverless API) or a **containerized Docker / Waitress service**.

```mermaid
flowchart LR
  Guest["Guest Browser / Mobile"] --> Edge["Vercel Edge CDN / Static SPA\n(frontend/dist/)"]
  Staff["Owner / Manager / Receptionist"] --> Edge
  Edge -->|"/api/*"| API["Flask 3.1 API\n(api/index.py or Waitress)"]
  API --> DB["PostgreSQL (Supabase via pg8000)\nTransaction Pooler :6543 / NullPool"]
  API --> RL["Rate Limiter\n(Upstash Redis REST / In-Memory)"]
  API --> RZP["Razorpay REST v1\n& Signed Webhooks"]
  API --> SB["Supabase Storage\n(Public Media & Private Receipts)"]
  API --> SMTP["SMTP Provider\n(Brevo / Resend / Gmail)"]
  Cron["Vercel Cron / QStash\n(CRON_SECRET Bearer)"] -->|"POST /api/internal/cron/..."| API
```

**Design Highlights**
- **Route-level code splitting**: `HomePage` stays eager for fast LCP while all secondary guest routes and management portals load via `React.lazy()` + `Suspense` (initial JS payload reduced from `1,332.44 kB` / `332.82 kB` gzip to `383.88 kB` / `113.38 kB` gzip).
- **Concurrency-safe bookings**: Row-level `FOR UPDATE` locking on rooms, bookings, and payments prevents double-booking under concurrent traffic.
- **Stateless serverless compatibility**: Pure-Python `pg8000` driver, `DB_POOL_USE_NULLPOOL=true` support, encrypted DB-backed SMTP config (no read-only FS writes on Vercel), authenticated Supabase Storage expense receipts (`sb:` keys), and Upstash Redis REST distributed rate limiting.

---

## Branches

| Branch | City / State | Code |
| :--- | :--- | :--- |
| **Hastinapuram** | Hyderabad, Telangana, India | `HGR-HYD-01` |
| **Panjagutta** | Hyderabad, Telangana, India | `HGR-HYD-02` |
| **Hayathnagar** | Hyderabad, Telangana, India | `HGR-HYD-03` |
| **LB Nagar** | Hyderabad, Telangana, India | `HGR-HYD-04` |

Room counts, categories, and inventory allocations are configurable per branch by authorized management and are not hardcoded business constants.

---

## Key Features

| Area | Capabilities |
| :--- | :--- |
| **Public Discovery & Booking** | Browse branches and room categories, view live availability counts without exposing physical room numbers, pick hourly/full-day packages, book without creating an account, retrieve bookings, download PDF receipts, and submit post-stay feedback. |
| **Online Payments (Razorpay)** | Server-calculated INR totals, order creation & retry handling (until check-in + 30 min), raw-body `X-Razorpay-Signature` webhook verification, event deduplication, reconciliation records, and refund tracking. |
| **Front-Desk & Receptionist** | Walk-in and offline booking creation, arrival/departure/pending/no-show queues, room status management (`available`, `cleaning`, `maintenance`, `out_of_service`), permitted guest-count/request edits, and audited check-in/check-out lifecycle actions. |
| **Owner & Multi-Owner Admin** | Company-wide dashboard, multi-owner invitation & acceptance workflow, branch manager lifecycle, encrypted SMTP settings with live test-email action, and administrative audit logs. |
| **Staff & Payroll** | Branch staff records, employment/deactivation tracking, attendance records, salary payment entries, correction/void workflows, and full payroll audit history. |
| **Expenses, Finance & P&L** | Separate **branch-wise**, **company-wide**, and **consolidated** reporting scopes, private receipt attachments (local disk or private Supabase Storage), analytics charts, CSV/Excel/PDF exports, and strict separation of demo data from real P&L records. |
| **Media Management** | Hotel logo, branch covers, room images, and gallery uploads backed by Supabase Storage (`hotel-media` bucket), sorting/cover metadata, and safe replacement cleanup. |
| **Notifications & Email** | Operational dashboard notifications plus transactional email via `SMTP_*` env vars or Owner Settings (stored encrypted in PostgreSQL). |

---

## Roles & Access Control

Backend APIs are the sole source of truth for authorization; frontend navigation guards are strictly UX conveniences.

| Role | Access Scope |
| :--- | :--- |
| **Owner** | Company-wide oversight across all four branches, consolidated finance & P&L, staff/payroll, multi-owner administration, media, branches, owner settings, and audit logs. |
| **Branch Manager / Receptionist** | Front-desk operations, walk-in/offline bookings, operational queues, and room management strictly scoped to their **assigned branch**. Cannot access other branches or owner-only finance/admin data. |
| **Guest / Customer** | Public discovery, account-free booking, guest lookup, and booking-scoped actions authorized via the `X-Guest-Token` header. |

---

## Business & Booking Rules

These approved product rules must be preserved during any modification:

### Guest Booking & Sessions
- Guests do **not** need an account or password to book.
- Public availability hides physical room numbers, floors, and internal room records; physical room allocation happens server-side.
- Guest access tokens are transmitted exclusively via the `X-Guest-Token` header (**never** in URLs).
- Booking creation requires a client-generated RFC 4122 UUID v4 `Idempotency-Key` header (no PII inside keys or URLs), preventing duplicate bookings across retries.
- Authoritative business timezone is **`Asia/Kolkata` (IST)**.

### Payments & Auto-Cancellation
- **Razorpay** is the selected online payment gateway (`ONLINE_PAYMENTS_ENABLED=false` and `RAZORPAY_ENVIRONMENT=test` by default).
- Online guest bookings require full online payment when enabled (no pay-at-property or partial online payment flow).
- Test and live payment credentials are strictly isolated by startup/runtime guards.
- Unpaid online bookings auto-cancel **30 minutes** after their scheduled check-in time, preserving cancellation reason and audit metadata.

### Occupancy, Modifications & Promotions
- **Maximum occupancy:** 4 guests per room (2 guests included in base rate).
- **Extra guest charge:** ₹300 per additional guest (above 2).
- **Duration changes & extensions** are offline staff workflows (not guest self-service).
- **Cancellation history** (customer, staff, and system-initiated) and reasons are permanently retained and never cleared by later status changes.
- **Approved weekday promotions (Non-AC rooms only):**
  - **Monday Offer:** ₹99 for 1 hour.
  - **Thursday Offer:** ₹299 for 2 hours (includes chicken biryani and a cool drink).

### Finance & Demo Data
- Demo finance data (when displayed for preview) must remain explicitly labeled, excluded from real transactions, and excluded from actual profit-and-loss calculations.

---

## Technology Stack

| Layer | Technologies |
| :--- | :--- |
| **Frontend** | React 19, TypeScript 5.7, Vite 6, React Router 7, `lucide-react`, `libphonenumber-js` |
| **Backend** | Python 3.12 / 3.13, Flask 3.1, SQLAlchemy 2.1, Alembic (`Flask-Migrate`), `Flask-JWT-Extended`, `flask-cors`, `openpyxl`, Waitress (WSGI) |
| **Database** | PostgreSQL / Supabase (pure-Python `pg8000` driver); MySQL 8 (`PyMySQL`) fallback; SQLite for unit tests |
| **Payments** | Razorpay REST API v1 + raw-body HMAC webhook verification |
| **Storage & Media** | Supabase Storage (`hotel-media` public bucket & `expense-receipts` private bucket) |
| **Rate Limiting** | Upstash Redis REST (atomic Lua sliding window) / bounded in-memory sliding window |
| **Email (SMTP)** | Python `smtplib` (STARTTLS / SSL) — compatible with Brevo, Resend, Gmail, Zoho, or AWS SES |
| **Hosting & CI** | Vercel Serverless (`api/index.py` + `frontend/dist/`), Docker / Docker Compose, GitHub Actions CI |

---

## Project Structure

```text
Booking_platform/
├── api/
│   └── index.py                     # Vercel Python serverless entrypoint (NullPool + JSON logs)
├── backend/
│   ├── app/
│   │   ├── auth/                    # RBAC decorators, JWT callbacks, guest tokens, validators
│   │   ├── models/                  # SQLAlchemy 2 models (bookings, payments, staff, finance, audit)
│   │   ├── routes/                  # 19 Flask blueprints (public, bookings, payments, webhooks, cron, ...)
│   │   ├── services/                # Business logic, availability/locking, Razorpay, SMTP, receipts, limiter
│   │   ├── cli.py                   # Flask CLI commands (create-owner, cancel-expired-unpaid, audits)
│   │   ├── extensions.py            # Shared db, migrate, jwt instances
│   │   ├── observability.py         # X-Request-ID correlation, JSON logger, PII redaction, optional Sentry
│   │   └── __init__.py              # Application factory (create_app)
│   ├── migrations/                  # Alembic migration history (24 revisions)
│   ├── tests/                       # 300+ Python unittest suites
│   ├── .env.example                 # Safe backend environment variable template
│   ├── Dockerfile                   # Non-root Python 3.13 container (Waitress)
│   ├── requirements.txt             # Pinned backend dependencies (pure-Python pg8000)
│   ├── run.py                       # Local dev & Waitress WSGI entrypoint
│   ├── seed_branches.py             # Legacy dev-only seeder (blocked on production/remote hosts)
│   └── seed_dev_inventory.py        # Manifest-driven local dev inventory seeder
├── documentation/                   # Payment rules, gateway architecture & seeder safety specs
├── frontend/
│   ├── public/assets/               # Verified property photography and brand logo
│   ├── src/
│   │   ├── components/              # Layout, auth guards, common UI, operations, expenses, staff
│   │   ├── context/                 # AuthContext, MediaContext, ThemeContext
│   │   ├── hooks/                   # Custom React hooks (useAsyncData, etc.)
│   │   ├── pages/                   # Lazy-loaded public & management routes
│   │   ├── services/                # Typed API clients + single-flight JWT refresh + media URL helpers
│   │   ├── styles/                  # Design tokens & global styles
│   │   ├── types/                   # TypeScript API contracts
│   │   ├── utils/                   # Booking, availability, pricing, validation, formatting helpers
│   │   └── App.tsx                  # Route definitions with React.lazy() code splitting
│   ├── tests/                       # 226 Node.js test-runner tests
│   ├── .env.example                 # Frontend build-time environment variable template
│   ├── package.json
│   └── vite.config.ts               # Vite proxy + manualChunks bundle splitting
├── .github/workflows/ci.yml         # Automated frontend & backend CI pipeline
├── docker-compose.yml               # Local PostgreSQL 16 + Redis 7 + Backend + unpaid sweep worker
├── requirements.txt                 # Root pointer to -r backend/requirements.txt (Vercel)
├── vercel.json                      # Vercel SPA + Python serverless + cron configuration
├── VERCEL_DEPLOYMENT.md             # Step-by-step Vercel deployment guide
└── README.md
```

---

## API Overview

All API routes are prefixed with `/api`. Protected endpoints enforce server-side JWT or `X-Guest-Token` validation.

| Blueprint | Prefix / Endpoints | Purpose |
| :--- | :--- | :--- |
| Health | `GET /api/health`, `GET /api/db-health` | Liveness and database connectivity probes |
| `public` | `/api/public/*` | Branches, categories, availability, guest bookings, lookup, cancel, PDF receipt, payment order/verify/status, feedback |
| `webhooks` | `POST /api/webhooks/payments/razorpay` | Raw-body HMAC-verified Razorpay webhook handler |
| `auth` | `/api/auth/*` | Login, refresh, logout (blocklist), profile, manager/owner administration |
| `bookings` | `/api/bookings/*` | Staff booking management, walk-ins, offline bookings, edits, lifecycle transitions |
| `branches` / `rooms` / `room_categories` / `pricing` | `/api/branches/*`, `/api/rooms/*`, `/api/room-categories/*`, `/api/pricing/*` | Inventory, categories, AC/Non-AC options, pricing rules & pricing audit logs |
| `payments` / `customers` / `feedback` | `/api/payments/*`, `/api/customers/*`, `/api/feedback/*` | Payment tracking, customer search/export, guest reviews |
| `team` | `/api/team/*` | Branch staff records, attendance, salary payments, voids & corrections |
| `expenses` / `finance` / `reports` | `/api/expenses/*`, `/api/finance/*`, `/api/reports/*` | Expense CRUD, private receipt streaming, branch/company/consolidated finance, P&L & exports |
| `media` / `notifications` / `owner_settings` | `/api/media/*`, `/api/notifications/*`, `/api/owner-settings/*` | Supabase Storage media management, dashboard alerts, encrypted SMTP config & test emails |
| `internal_cron` | `GET/POST /api/internal/cron/cancel-expired-unpaid` | Secret-protected (`CRON_SECRET` Bearer) scheduled unpaid booking cleanup |

---

## Local Development Setup

### Prerequisites
- **Git**
- **Node.js** v18+ (v20/v22 LTS recommended) & npm
- **Python** 3.12 or 3.13
- **PostgreSQL / Supabase** (or local MySQL 8)

### 1. Clone the Repository

```powershell
git clone https://github.com/hotelhgrand/Booking_platform.git
cd Booking_platform
```

### 2. Backend Setup

```powershell
cd backend
py -3.12 -m venv .venv          # or python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
Copy-Item .env.example .env
```

Edit `backend/.env` and set a strong `SECRET_KEY` and either `DATABASE_URL` (PostgreSQL/Supabase) or `DB_*` (MySQL 8).

Run migrations and start the backend:

```powershell
flask --app run db upgrade
python run.py
```

Verify health at `http://127.0.0.1:5000/api/health`. For local production-like serving on Windows:

```powershell
python -m waitress --host=0.0.0.0 --port=5000 run:app
```

### 3. Frontend Setup

Open a second terminal:

```powershell
cd frontend
npm install
npm run dev
```

Vite serves the app at `http://localhost:5173` and proxies `/api/*` requests directly to `http://127.0.0.1:5000` (no `frontend/.env` is needed for local dev).

### Alternative: Local Docker Stack

To spin up PostgreSQL 16, Redis 7, the backend container, and the unpaid-booking sweep worker together:

```powershell
docker compose up --build
```

---

## Database Bootstrap & Migrations

Current Alembic head revision: **`e8a3c1d9f4b2_remove_cloudinary_settings_and_tighten_storage.py`**

```powershell
cd backend
flask --app run db heads
flask --app run db current
flask --app run db upgrade
# Or standalone Alembic:
alembic -c migrations/alembic.ini heads
```

To bootstrap a brand-new database in order:
1. Configure `DATABASE_URL` (or `DB_*`) and `SECRET_KEY` in `backend/.env`.
2. Run `flask --app run db upgrade` and confirm revision `e8a3c1d9f4b2`.
3. Create the four approved branches (`Hastinapuram`, `Panjagutta`, `Hayathnagar`, `LB Nagar`), their `Standard` (`max_occupancy = 4`) categories, and real room inventory. *(Never run `seed_branches.py` or `seed_dev_inventory.py` against production — `seed_branches.py` enforces safety blocks against non-local/production DBs.)*
4. Seed approved production pricing rules (idempotent):
   ```powershell
   python -c "from app import create_app; from app.extensions import db; from app.services.production_pricing_seed import seed_approved_production_pricing; app = create_app(); ctx = app.app_context(); ctx.push(); print(seed_approved_production_pricing(db.session)); db.session.commit()"
   ```
5. Create the initial Owner account interactively:
   ```powershell
   flask --app run create-owner --full-name "Hotel Owner" --email "owner@example.com" --phone "+919876543210"
   ```
6. Configure Supabase Storage buckets (`hotel-media` public, `expense-receipts` private) and SMTP (via env vars or Owner Settings), then verify `GET /api/health` and `GET /api/public/branches`.

### Useful CLI Commands

```powershell
flask --app run cancel-expired-unpaid-bookings --dry-run
flask --app run cancel-expired-unpaid-bookings
flask --app run audit-phone-e164 --default-region IN
flask --app run create-branch-manager
flask --app run migrate-media-supabase --dry-run
```

---

## Environment Configuration

Copy [backend/.env.example](backend/.env.example) → `backend/.env` and (for cross-origin frontend builds) [frontend/.env.example](frontend/.env.example) → `frontend/.env`.

| Group | Key Variables | Notes |
| :--- | :--- | :--- |
| **Core & Security** | `APP_ENV`, `SECRET_KEY`, `CORS_ALLOWED_ORIGINS`, `TRUSTED_PROXY_COUNT`, `AUTH_PUBLIC_REGISTRATION_ENABLED` | In `production`, `DEBUG` is forced off, weak/short `SECRET_KEY` values fail startup, and CORS rejects `*`. Set `AUTH_PUBLIC_REGISTRATION_ENABLED=false` for guest-only public sites. |
| **Database** | `DATABASE_URL`, `DB_POOLER_MODE`, `DB_SSLMODE`, `DB_POOL_USE_NULLPOOL`, `DB_POOL_SIZE`, `DB_MAX_OVERFLOW` | Use Supabase Transaction Pooler (`:6543`) with `DB_POOL_USE_NULLPOOL=true` on serverless. MySQL 8 fallback uses `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`. |
| **Payments** | `ONLINE_PAYMENTS_ENABLED`, `RAZORPAY_ENVIRONMENT`, `RAZORPAY_LIVE_MODE_APPROVED`, `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET` | Keep `ONLINE_PAYMENTS_ENABLED=false`, `RAZORPAY_ENVIRONMENT=test`, and `RAZORPAY_LIVE_MODE_APPROVED=false` until KYC & webhook checks pass. |
| **Media & Receipts** | `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `SUPABASE_MEDIA_BUCKET`, `SUPABASE_RECEIPTS_BUCKET`, `EXPENSE_RECEIPT_STORAGE` | Managed via Supabase Storage (`hotel-media` public bucket, `expense-receipts` private bucket). Keep `SUPABASE_SERVICE_ROLE_KEY` strictly on the backend. |
| **SMTP Email** | `SMTP_HOST`, `SMTP_PORT`, `SMTP_FROM_EMAIL`, `SMTP_FROM_NAME`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_USE_TLS`, `SMTP_USE_SSL` | Works with Brevo, Resend, Gmail (App Password), or Zoho. Can also be managed encrypted inside PostgreSQL via Owner Settings. |
| **Serverless & Cron** | `UPSTASH_REDIS_REST_URL`, `UPSTASH_REDIS_REST_TOKEN`, `CRON_SECRET` | Enables distributed Redis rate limiting across serverless instances and authenticates `/api/internal/cron/cancel-expired-unpaid`. |
| **Observability** | `LOG_FORMAT`, `SENTRY_DSN`, `SENTRY_TRACES_SAMPLE_RATE` | `LOG_FORMAT=json` enables structured JSON logs with automatic secret redaction (default on `production` / Vercel). `SENTRY_DSN` is optional. |
| **Frontend Build** | `VITE_API_BASE_URL` | Set to `/api` for same-origin Vercel rewrites, or `https://api.yourdomain.com/api` for cross-origin SPA hosting. |

---

## Deployment

### Option 1: Complete Vercel Serverless (Configured in Repo)
This repository ships ready-to-deploy Vercel configuration ([vercel.json](vercel.json), [api/index.py](api/index.py), [requirements.txt](requirements.txt)). See **[VERCEL_DEPLOYMENT.md](VERCEL_DEPLOYMENT.md)** for the full step-by-step setup covering:
- Supabase Transaction Pooler (`:6543`) + `NullPool`
- Supabase Storage hotel media & authenticated private expense receipts
- Upstash Redis REST distributed rate limiting
- SMTP email configuration (Brevo / Resend / Gmail)
- Vercel Cron & external 3–5 min scheduler setup for `CRON_SECRET`-protected auto-cancellation
- Razorpay webhook URL (`https://<domain>/api/webhooks/payments/razorpay`)

### Option 2: Docker / Waitress Container
Build and run [backend/Dockerfile](backend/Dockerfile) (non-root Python 3.13 + Waitress + `/api/health` `HEALTHCHECK`) behind Nginx/Caddy with `TRUSTED_PROXY_COUNT=1`, hosting `frontend/dist/` on Cloudflare Pages or the same reverse proxy with SPA fallback (`/* -> /index.html`).

---

## Testing & CI/CD

GitHub Actions ([.github/workflows/ci.yml](.github/workflows/ci.yml)) automatically runs frontend typecheck, tests, build, and the backend `unittest` suite on every push and pull request to `main`.

### Backend Tests
```powershell
cd backend
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```
Set `PG_TEST_DATABASE_URL` to a disposable PostgreSQL database (never production) to also run the 7 PostgreSQL integration tests.

### Frontend Tests, Typecheck & Build
```powershell
cd frontend
npm run typecheck
npm test
npm run build
```

**Verified Baseline**
- Backend: **317 tests** (including observability, Vercel serverless readiness, concurrency, migrations, RBAC, receipts, payroll, and optional 7 PostgreSQL integration tests).
- Frontend: **226 tests** (`node --test tests/*.test.ts`), **0** TypeScript errors, **0** Vite chunk-size warnings.
- Frontend production bundle: **383.88 kB** minified (**113.38 kB** gzip) initial JS on `/` (`index` + `react-vendor` + `ui-icons`); management portals load on demand.

---

## Security & Observability

- **Authentication & Sessions**: Short-lived JWT access tokens (15 min) + refresh tokens (7 days) with `TokenBlocklist` and per-user `token_version` revocation.
- **Guest Privacy**: Guest sessions use signed `X-Guest-Token` headers (never URL query parameters); idempotency keys contain no PII.
- **Payment Integrity**: Server-side pricing computation, raw-body Razorpay HMAC verification, webhook deduplication, and strict test/live key environment guards.
- **HTTP Hardening**: Explicit CORS allowlist (no `*`), `ProxyFix` hop configuration, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy`, CSP `default-src 'none'`, and HSTS in production over HTTPS.
- **Uploads**: Extension, size, and magic-byte validation on both hotel media and expense receipts.
- **Request Tracing & Logging**: Every response includes an `X-Request-ID` header (validated/propagated or auto-generated). Structured JSON logs automatically redact passwords, tokens, API keys, and payment secrets.
- **Never Commit**: Real `.env` files, `DATABASE_URL` credentials, `SECRET_KEY`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET`, `SUPABASE_SERVICE_ROLE_KEY`, `UPSTASH_REDIS_REST_TOKEN`, `SMTP_PASSWORD`, `CRON_SECRET`, or database backups.

---

## Pre-Launch Checklist

- [ ] Provision production Supabase PostgreSQL (`ap-south-1`), run `flask --app run db upgrade`, and verify head `e8a3c1d9f4b2`.
- [ ] Configure the four real branches, room categories, physical room inventory, and approved pricing rules.
- [ ] Create the initial Owner account via `flask --app run create-owner`.
- [ ] Set all production environment variables (`APP_ENV=production`, strong `SECRET_KEY`, `CORS_ALLOWED_ORIGINS`, `TRUSTED_PROXY_COUNT`, `AUTH_PUBLIC_REGISTRATION_ENABLED=false`).
- [ ] Configure Supabase Storage buckets (`hotel-media` & `expense-receipts`) and verify hotel photo + private expense receipt upload/download.
- [ ] Configure Upstash Redis REST credentials (for multi-instance/serverless rate limiting).
- [ ] Configure SMTP and verify test email + owner invitation delivery end-to-end.
- [ ] Complete Razorpay **test-mode** checkout, retry, failure, and duplicate-webhook tests before flipping `RAZORPAY_ENVIRONMENT=live` and `RAZORPAY_LIVE_MODE_APPROVED=true`.
- [ ] Configure `CRON_SECRET` and schedule `/api/internal/cron/cancel-expired-unpaid` every 3–5 minutes.
- [ ] Verify RBAC isolation using separate Owner and Branch Manager accounts in production.
- [ ] Enable HTTPS, custom domain DNS, database backups, and optional `SENTRY_DSN` error tracking.

---

## Additional Documentation

- [VERCEL_DEPLOYMENT.md](VERCEL_DEPLOYMENT.md) — Step-by-step complete Vercel serverless deployment guide.
- [documentation/HotelHGrand_Payment_Business_Rules_Stage_5B_2C_4A.md](documentation/HotelHGrand_Payment_Business_Rules_Stage_5B_2C_4A.md) — Approved payment business rules.
- [documentation/HotelHGrand_Payment_Gateway_Architecture_Stage_5B_2C_4B_1.md](documentation/HotelHGrand_Payment_Gateway_Architecture_Stage_5B_2C_4B_1.md) — Payment gateway architecture specification.
- [documentation/HotelHGrand_Payment_Gateway_Business_Decisions_Stage_5B_2C_4B_2.md](documentation/HotelHGrand_Payment_Gateway_Business_Decisions_Stage_5B_2C_4B_2.md) — Approved payment retry and gateway decisions.
- [documentation/HotelHGrand_Dev_Inventory_Seeder_Safety.md](documentation/HotelHGrand_Dev_Inventory_Seeder_Safety.md) — Safety rules for local dev inventory seeding.

---

## Repository

- **GitHub:** https://github.com/hotelhgrand/Booking_platform
- **Default Branch:** `main`
- **Project:** HotelHGrand (HR Grand)

<div align="center">
  <sub>Built for reliable multi-branch hospitality booking, front-desk operations, and financial governance.</sub>
</div>
