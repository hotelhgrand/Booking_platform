# HotelHGrand — Hotel Booking & Management Platform

A multi-branch hotel booking and operations platform for **HotelHGrand (HR Grand)**. The project brings public room discovery and booking together with branch-level hotel operations and owner-level business oversight.

> **Project status:** Active development. Features and integrations described below reflect the project scope and implementation history. Before production use, verify each workflow in the current deployment, configure production credentials, and complete the deployment checklist.

## Table of contents

- [Project overview](#project-overview)
- [Branches](#branches)
- [Main capabilities](#main-capabilities)
- [User roles and access](#user-roles-and-access)
- [Booking and business rules](#booking-and-business-rules)
- [Finance and reporting](#finance-and-reporting)
- [Technology](#technology)
- [Project structure](#project-structure)
- [Local development setup](#local-development-setup)
- [Environment configuration](#environment-configuration)
- [Database and migrations](#database-and-migrations)
- [Testing and quality checks](#testing-and-quality-checks)
- [Security notes](#security-notes)
- [Deployment checklist](#deployment-checklist)
- [Known setup dependencies and pending verification](#known-setup-dependencies-and-pending-verification)
- [Repository](#repository)

## Project overview

HotelHGrand is designed to support hotel operations across four branches from one application.

The platform has two main experiences:

1. **Public booking experience** — guests can explore branches, browse room categories and available inventory, and place bookings without creating a customer account.
2. **Management experience** — authorized staff can manage bookings and day-to-day branch operations, while the owner can oversee branches, finance, and company-wide reports.

The application is intended to keep branch operations separated while allowing the owner to view consolidated business information.

## Branches

The platform currently uses these four branch names:

| Branch | Location |
|---|---|
| Hastinapuram | Hyderabad, Telangana, India |
| Panjagutta | Hyderabad, Telangana, India |
| Hayathnagar | Hyderabad, Telangana, India |
| LB Nagar | Hyderabad, Telangana, India |

Branch inventory is intended to be configurable by authorized management. Room counts should not be treated as fixed business constants.

## Main capabilities

### Public website and guest booking

- Browse the available hotel branches.
- View room categories and room-type information.
- See availability counts without exposing individual physical room numbers or floor/room records.
- Select an available booking duration or package.
- Submit guest details without creating a guest login or password.
- Let the backend allocate a physical room after availability validation.
- Use guest-session authentication and idempotency protection for guest booking requests.
- Display branch contact and location information.

### Booking operations

- View and manage bookings from management screens.
- Support online guest bookings and staff-created offline bookings.
- Provide operational queues for arrivals, departures, pending bookings, and no-shows.
- Track booking status and booking history.
- Record cancellation reasons for customer-, staff-, and system-initiated cancellations.
- Preserve cancellation information for later review by the owner and the relevant branch manager.
- Support booking-detail and operational workflows for authorized staff.

### Branch management

- Maintain branch information.
- Manage branch-specific room inventory and room categories.
- Configure branch-specific pricing rules.
- Keep pricing changes auditable through pricing audit records.
- Restrict branch managers to their assigned branch.

### Owner dashboard and reporting

- Provide an owner-level view across branches.
- Support branch-level operational visibility.
- Provide company-wide and consolidated finance views.
- Include operational reporting and profit-and-loss reporting capabilities.
- Keep owner-only finance and company-wide data restricted from branch-manager access.

### Finance and expense analytics

The finance area is designed around three separate scopes:

1. **Branch-wise expenses** — expenses attributable to each individual branch.
2. **Company-wide expenses** — central expenses that do not belong to one branch.
3. **Consolidated expenses** — branch expenses plus company-wide expenses.

Finance reporting includes expense categories, date filtering, summary metrics, and visual analytics. Demo/sample finance data is illustrative only and must remain clearly labelled as demo data. It must not be mistaken for actual transactions or included in actual profit-and-loss figures.

## User roles and access

| Role | Intended access |
|---|---|
| Owner | Company-wide administration, all branches, owner dashboard, consolidated finance and reports, and owner-level settings. |
| Branch manager | Operational management for the manager's assigned branch, subject to role permissions. |
| Customer / guest | Public booking flow and their permitted booking interactions; no staff dashboard access. |

Access control must be enforced by the backend APIs as well as by the frontend. Hiding a page or navigation item is not a substitute for server-side authorization.

## Booking and business rules

The following rules are part of the product requirements and should be preserved when changing the application:

- Guests do **not** need a customer account or password to make a public booking.
- Guest booking details include the guest's name and contact information.
- Public availability must not reveal physical room numbers, floors, or internal room records.
- Physical room allocation is performed by the backend.
- Guest-session tokens are sent in the `X-Guest-Token` request header, not placed in URLs.
- Booking idempotency keys are generated client-side and stored in session storage; do not put guest personal information in the key or URL.
- Application business time zone: `Asia/Kolkata`.
- Online guest bookings require full online payment when online payments are enabled. Pay-at-property and online partial-payment flows are not part of the approved public online-booking rule.
- Unpaid online bookings are subject to automatic cancellation 30 minutes after the scheduled check-in time, according to the configured payment/booking workflow.
- Razorpay is the selected online payment provider. Test/live mode safeguards must be respected; live payments must not be enabled until production credentials, webhook verification, and end-to-end checks are complete.
- Duration changes and stay extensions are offline staff workflows, not guest self-service edits.
- Guest-count and special-request changes may be handled through the permitted booking-edit workflow.
- Maximum occupancy is four guests: two are included in the base occupancy, with an additional-person charge of ₹300 per extra person.
- Standard pricing and promotional rules are business-controlled configuration. Do not replace approved prices with guessed or hard-coded values.

### Approved promotional rules

- Monday offer: ₹99 for one hour, Non-AC rooms only.
- Thursday offer: ₹299 for two hours with chicken biryani and a cool drink, Non-AC rooms only.

Promotions, rates, taxes, and fees should be validated against the authoritative configuration in the application before production use.

## Technology

The project has a separate frontend and backend.

| Area | Technology / service |
|---|---|
| Frontend | React, TypeScript, Node.js, npm |
| Backend | Python |
| Backend serving | Waitress has been used for the Windows development environment |
| Database | PostgreSQL through Supabase for the active cloud database |
| Database migrations | Alembic |
| Earlier/local database tooling | MySQL 8 was used during development and migration work |
| Online payments | Razorpay (test/live guarded integration) |
| Source control | Git and GitHub |

The exact dependency versions and executable entry points should be taken from the current `package.json`, Python dependency files, and backend configuration in the repository.

## Project structure

The repository is organized into frontend and backend applications. The high-level layout is:

```text
HotelHGrand/
├── backend/
│   ├── application code and API routes
│   ├── database models and services
│   ├── migrations/
│   ├── tests/
│   └── environment/configuration files
├── frontend/
│   ├── src/
│   │   ├── public booking and website pages
│   │   ├── management dashboards and views
│   │   ├── components/
│   │   └── services/API integration
│   ├── package.json
│   └── TypeScript/Vite configuration
├── README.md
└── .gitignore
```

This is a conceptual overview. Use the actual directory tree in the checked-out branch as the source of truth if individual folders have been reorganized.

## Local development setup

### Prerequisites

Install the tools required by the current project configuration:

- Git
- Node.js and npm
- Python (use the version supported by the backend dependency set; Python 3.12 was used in the development environment)
- Access to the configured PostgreSQL/Supabase database, or a compatible local development database
- Razorpay test credentials only if testing payment flows

### 1. Clone the repository

```powershell
git clone https://github.com/hotelhgrand/Booking_platform.git
cd Booking_platform
```

### 2. Set up the backend

From the repository root:

```powershell
cd backend
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
```

Install dependencies using the dependency file present in `backend`. For example, if the repository contains `requirements.txt`:

```powershell
pip install -r requirements.txt
```

Configure the backend environment variables using the project's example environment file, if present. Do not copy production secrets into source control.

Apply database migrations using the project's configured Alembic setup:

```powershell
alembic upgrade head
```

Start the backend using the entry point and command defined by the current backend configuration. The development environment has used Waitress; do not assume a particular module name or port without checking the project's startup script/configuration.

### 3. Set up the frontend

Open a second PowerShell terminal:

```powershell
cd frontend
npm install
```

Start the frontend using the script defined in `frontend/package.json`. In a Vite-based setup, the development command is commonly:

```powershell
npm run dev
```

Use the actual scripts in `package.json` if they differ.

### 4. Connect frontend and backend

Set the frontend API base URL to the backend development URL using the environment variable name expected by the current frontend API client. Confirm that:

- The backend is reachable from the browser.
- CORS permits the local frontend origin.
- The frontend does not contain database credentials, payment secrets, or privileged API keys.
- Guest and staff authentication flows work against the intended development database.

## Environment configuration

Environment variable names can differ between branches and deployment environments. Check the backend settings module, frontend API client, and example environment files before creating local configuration.

Typical configuration areas include:

| Configuration area | Purpose |
|---|---|
| Database URL | PostgreSQL/Supabase connection string |
| Application secret | Signing sessions/tokens and other server-side security functions |
| CORS origins | Approved frontend origins |
| Environment mode | Development, test, or production behavior |
| Razorpay key ID | Server-side payment provider configuration |
| Razorpay key secret | Secret used by the backend only |
| Razorpay webhook secret | Verifies incoming payment webhooks |
| Frontend API URL | Backend API base URL used by the frontend |

**Never commit real `.env` files, database passwords, Supabase service-role keys, Razorpay secrets, webhook secrets, access tokens, or customer data.** Keep only safe placeholders in `.env.example` files.

## Database and migrations

The active cloud database has been migrated to Supabase PostgreSQL. Alembic is used to manage schema changes.

Development and migration work has included:

- Branch and room inventory data.
- Room categories.
- Branch-specific pricing rules and pricing audit history.
- Bookings and payment-related records.
- Customer feedback.
- Operational notifications and reporting-related data.

Important database practices:

1. Back up the database before applying production migrations.
2. Review each migration before running it against production.
3. Apply migrations in order using Alembic.
4. Verify the Alembic head after migration.
5. Keep production credentials outside Git.
6. Do not run destructive cleanup scripts against production data.
7. Use a separate QA/test database for destructive or repeatable tests.

## Testing and quality checks

Run tests from the directories and with the commands configured by the project.

### Backend

The backend has used Python `unittest`:

```powershell
cd backend
python -m unittest discover
```

If the project defines a narrower test directory or custom test command, follow that configuration.

### Frontend

```powershell
cd frontend
npm test
npm run typecheck
npm run build
```

The exact script names depend on `frontend/package.json`. Check available scripts with:

```powershell
npm run
```

### Manual acceptance checks

Before considering a release ready, manually verify:

- Guest can browse branches and categories without logging in.
- Public availability never exposes physical room numbers.
- Two guests cannot successfully reserve the same inventory beyond available capacity.
- Repeated booking requests do not create duplicate bookings.
- Guest token handling does not expose tokens in URLs.
- Owner and branch manager can use separate browser tabs/sessions without overwriting each other's authentication.
- Branch managers cannot access another branch's data or owner-only finance data.
- Cancellation reason, initiator, source, and timestamp remain visible in booking history for every cancellation path, including automatic cancellation.
- Payment success, failure, retry, webhook verification, and unpaid-booking cancellation behave correctly in Razorpay test mode.
- Finance filters and charts use the same selected data source and date range.
- Demo finance data is clearly labelled and excluded from actual financial records and P&L.
- Production build and backend startup work in the target hosting environment.

## Security notes

- Enforce authorization on every protected backend endpoint.
- Keep secrets on the server; never expose database or payment secrets to the browser.
- Use HTTPS in production, especially for payment webhooks and authenticated sessions.
- Validate and normalize all user input on the backend.
- Apply rate limiting to sensitive public endpoints and authentication flows.
- Avoid placing guest personal information or authentication tokens in URLs, logs, or analytics.
- Keep audit records for important actions such as pricing changes and booking cancellations.
- Restrict database access using least-privilege credentials.
- Use separate development, QA, and production credentials and databases.
- Review logs and error responses to ensure they do not reveal secrets or personal information.

## Deployment checklist

Before production launch:

- [ ] Confirm the production frontend and backend hosting providers.
- [ ] Configure the production Supabase project and restricted database credentials.
- [ ] Take a database backup and review pending Alembic migrations.
- [ ] Configure production CORS origins and HTTPS.
- [ ] Configure secure application/session secrets.
- [ ] Configure Razorpay live credentials only after test-mode acceptance checks pass.
- [ ] Register and verify the production Razorpay webhook URL and webhook secret.
- [ ] Verify payment signature and webhook processing.
- [ ] Verify automatic cancellation and scheduled/background jobs in the production runtime.
- [ ] Confirm owner and branch-manager permissions using separate accounts.
- [ ] Verify all four branches, inventory, pricing, and contact/location details.
- [ ] Confirm actual finance data is separated from demo data.
- [ ] Run backend tests, frontend tests, type checks, and production builds.
- [ ] Perform end-to-end booking, cancellation, payment, and reporting checks.
- [ ] Confirm backups, monitoring, and an incident recovery process.

## Known setup dependencies and pending verification

The following items must be verified in the current deployment rather than assumed from the presence of code:

- Production Supabase project connection details, network access, database credentials, and migration state.
- Production hosting, domain, HTTPS, and environment-variable configuration.
- Razorpay live activation, webhook endpoint, and end-to-end payment verification.
- Scheduled execution for unpaid-booking auto-cancellation.
- Final browser-level verification of all owner, branch-manager, guest, and finance workflows.
- Exact local startup commands and environment-variable names, which must match the current checked-in configuration.

## Repository

**GitHub:** [https://github.com/hotelhgrand/Booking_platform](https://github.com/hotelhgrand/Booking_platform)

## License

No license is specified here. Add a `LICENSE` file and update this section only after the project owner has selected the intended license.
