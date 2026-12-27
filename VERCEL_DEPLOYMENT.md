# HotelHGrand — Complete Vercel Serverless Deployment Guide

This setup deploys **both** the React/Vite frontend and the Python Flask backend API on **Vercel** using:
- **Vercel Static Hosting** → `frontend/dist/` (SPA rewrite)
- **Vercel Python Serverless Function** → `api/index.py` (serves `/api/*` using pure-Python `pg8000`)
- **Supabase PostgreSQL** → Transaction Pooler (`:6543`) with `DB_POOL_USE_NULLPOOL=true`
- **SMTP Email** → Built-in `smtplib` (via env vars **or** encrypted in PostgreSQL via Owner Settings)
- **Cloudinary** → Both hotel media **and** authenticated private expense receipts (`cld:` keys), manageable dynamically via Owner Settings + Supabase Vault (with env var fallback)
- **Upstash Redis (REST)** → Shared sliding-window rate limiting across serverless instances (free tier)
- **Vercel Cron / External Cron** → `/api/internal/cron/cancel-expired-unpaid` (protected by `CRON_SECRET`)

---

## 1. Prerequisites
1. **Supabase PostgreSQL** project (`ap-south-1` Mumbai recommended). Run migrations once from your laptop:
   ```powershell
   cd backend
   flask --app run db upgrade
   ```
   Use the **Transaction Pooler URL** (port `6543`) for Vercel `DATABASE_URL`.
2. **Cloudinary** account (Free tier) — copy `CLOUDINARY_CLOUD_NAME`, `CLOUDINARY_API_KEY`, `CLOUDINARY_API_SECRET`.
3. **Upstash Redis** database (Free tier, Mumbai/Singapore region) — copy `UPSTASH_REDIS_REST_URL` and `UPSTASH_REDIS_REST_TOKEN`.
4. **SMTP Provider** (choose any one):
   - **Brevo SMTP** (recommended free tier: 300 emails/day, reliable deliverability): `smtp-relay.brevo.com`, port `587`, `SMTP_USE_TLS=true`
   - **Resend SMTP**: `smtp.resend.com`, port `465`, `SMTP_USE_SSL=true`, username `resend`, password `<API_KEY>`
   - **Gmail SMTP** (small volume / testing): `smtp.gmail.com`, port `587`, `SMTP_USE_TLS=true`, **App Password** required
   *(You can configure SMTP either via Vercel env vars below OR inside the Owner Settings dashboard — on Vercel it is stored encrypted in PostgreSQL, never on disk.)*

---

## 2. Import Repo in Vercel
1. Go to Vercel → **Add New Project** → import `hotelhgrand/Booking_platform`.
2. Leave **Root Directory** as `.` (repo root). Vercel will automatically detect `vercel.json` and `api/index.py`.
3. Add **all Environment Variables** below (for Production & Preview as needed):

### Required Vercel Environment Variables

| Variable | Value / Example |
| :--- | :--- |
| `APP_ENV` | `production` |
| `SECRET_KEY` | Random 48-byte string (`python -c "import secrets; print(secrets.token_urlsafe(48))"`) |
| `DATABASE_URL` | Supabase **Transaction Pooler** (`postgresql+pg8000://USER:PASS@HOST:6543/postgres?sslmode=require`) |
| `DB_POOL_USE_NULLPOOL` | `true` *(auto-defaulted on Vercel, explicit is best)* |
| `DB_POOLER_MODE` | `transaction` |
| `DB_SSLMODE` | `require` |
| `CORS_ALLOWED_ORIGINS` | `https://your-project.vercel.app,https://yourdomain.com` |
| `TRUSTED_PROXY_COUNT` | `1` |
| `AUTH_PUBLIC_REGISTRATION_ENABLED` | `false` |
| `VITE_API_BASE_URL` | `/api` *(same-origin Vercel rewrite — zero CORS issues!)* |
| `CRON_SECRET` | Strong random secret (used by Vercel Cron as `Authorization: Bearer <CRON_SECRET>`) |
| `LOG_FORMAT` | `json` |

### Cloud Storage, Rate Limiting & Payments

| Variable | Value / Example |
| :--- | :--- |
| `CLOUDINARY_CLOUD_NAME` | Your Cloudinary cloud name |
| `CLOUDINARY_API_KEY` | Your Cloudinary API key |
| `CLOUDINARY_API_SECRET` | Your Cloudinary API secret |
| `EXPENSE_RECEIPT_STORAGE` | `cloudinary` *(auto-enabled on Vercel when Cloudinary is set)* |
| `UPSTASH_REDIS_REST_URL` | `https://xxxx.upstash.io` |
| `UPSTASH_REDIS_REST_TOKEN` | Your Upstash REST token |
| `ONLINE_PAYMENTS_ENABLED` | `false` *(flip to `true` only after verifying Razorpay webhook)* |
| `RAZORPAY_ENVIRONMENT` | `test` *(keep `test` until live KYC approved)* |
| `RAZORPAY_LIVE_MODE_APPROVED` | `false` |
| `RAZORPAY_KEY_ID` | `rzp_test_...` |
| `RAZORPAY_KEY_SECRET` | Your Razorpay key secret |
| `RAZORPAY_WEBHOOK_SECRET` | Your Razorpay webhook secret |

### SMTP Email Variables

| Variable | Value / Example |
| :--- | :--- |
| `SMTP_HOST` | `smtp-relay.brevo.com` (or `smtp.resend.com` / `smtp.gmail.com`) |
| `SMTP_PORT` | `587` (STARTTLS) or `465` (SSL) |
| `SMTP_FROM_EMAIL` | `contact@hotelhgrand.in` (verified sender in your SMTP provider) |
| `SMTP_FROM_NAME` | `HotelHGrand` |
| `SMTP_USERNAME` | Your SMTP login username |
| `SMTP_PASSWORD` | Your SMTP password / API key / Gmail App Password |
| `SMTP_USE_TLS` | `true` (for port `587`) |
| `SMTP_USE_SSL` | `false` (`true` for port `465`) |

---

## 3. Razorpay Webhook URL
Register this endpoint in your Razorpay Dashboard:
```text
https://yourdomain.com/api/webhooks/payments/razorpay
```

---

## 4. Cron Schedule for Unpaid Booking Cancellation
- `vercel.json` includes a Hobby-compatible **daily** cron (`0 0 * * *`) hitting `/api/internal/cron/cancel-expired-unpaid` with `Authorization: Bearer <CRON_SECRET>`.
- **Important for live 30-minute auto-cancellation**:
  - On **Vercel Pro**, change the schedule in `vercel.json` to `"*/5 * * * *"`.
  - On **Vercel Hobby (Free)**, keep `"0 0 * * *"` in `vercel.json` and trigger `POST https://yourdomain.com/api/internal/cron/cancel-expired-unpaid` with header `Authorization: Bearer <CRON_SECRET>` every **3–5 minutes** using **Upstash QStash** (free tier) or **cron-job.org** (free).

---

## 5. Known Serverless Limits to Keep in Mind
- **Vercel request body limit is `4.5 MB`**: Media/receipt uploads via the API exceeding 4.5 MB are rejected by Vercel's edge before reaching Flask. Keep uploaded images/PDFs under ~4 MB (or migrate to direct browser-to-Cloudinary signed uploads later).
- **Cold starts**: The first request after idle may take ~1–3 s. Monitor Razorpay webhook delivery logs after enabling live payments.
- **Database migrations**: Run `flask --app run db upgrade` against Supabase manually or via CI before deploying schema changes — never run migrations inside a serverless cold start.
