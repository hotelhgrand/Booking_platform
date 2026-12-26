# HotelHGrand — Hotel Booking & Management Platform

A multi-branch hotel booking and operations platform for **HotelHGrand (HR Grand)**. The application combines public room discovery and guest booking with branch-level hotel operations, receptionist workflows, staff management, finance, payroll and owner-level business administration.

> **Project status:** Active development. Features described in this document reflect the current project scope and implementation history. Production readiness requires verification of deployment configuration, database connectivity, payment integrations, security and end-to-end workflows.

---

## Table of Contents

1. [Project Overview](#project-overview)
2. [Branches](#branches)
3. [Main Capabilities](#main-capabilities)
4. [User Roles and Access](#user-roles-and-access)
5. [Booking and Business Rules](#booking-and-business-rules)
6. [Finance and Reporting](#finance-and-reporting)
7. [Technology Stack](#technology-stack)
8. [Project Structure](#project-structure)
9. [Local Development Setup](#local-development-setup)
10. [Environment Configuration](#environment-configuration)
11. [Database and Migrations](#database-and-migrations)
12. [Testing and Quality Checks](#testing-and-quality-checks)
13. [Security and Data Protection](#security-and-data-protection)
14. [Deployment Checklist](#deployment-checklist)
15. [Known Setup Dependencies and Pending Verification](#known-setup-dependencies-and-pending-verification)
16. [Repository](#repository)

---

## Project Overview

HotelHGrand is designed to support hotel operations across four branches through one centralized application.

The platform has two main experiences:

### 1. Public Booking Experience

- Browse available hotel branches.
- Explore room categories and room types.
- View availability and booking packages.
- Submit guest details without creating an account.
- Complete online booking and payment workflows.
- Receive booking confirmation and relevant guest documents.

### 2. Management Experience

- Manage bookings and daily hotel operations.
- Create walk-in bookings through authorized staff workflows.
- Operate receptionist and front-desk workflows.
- Manage branch inventory and room categories.
- Manage staff and employment records.
- Maintain expenses, finance and operational reports.
- Manage hotel media and communication settings.
- Manage owner invitations and administrative access.
- Monitor branch-level and company-wide business performance.

The application is designed to separate branch-level operations while allowing authorized owners to access consolidated company information.

---

## Branches

The platform currently uses four branches:

| Branch | Location |
|---|---|
| Hastinapuram | Hyderabad, Telangana, India |
| Panjagutta | Hyderabad, Telangana, India |
| Hayathnagar | Hyderabad, Telangana, India |
| LB Nagar | Hyderabad, Telangana, India |

Branch inventory is configurable by authorized management.

Room counts, room categories and inventory allocations must not be treated as fixed business constants. Branch managers should be able to manage permitted inventory information for their assigned branch.

---

## Main Capabilities

### 1. Public Website and Guest Booking

- Browse available hotel branches.
- View room categories and room-type information.
- Display available inventory counts.
- Hide individual physical room numbers and internal room records from public customers.
- Select available booking durations and packages.
- Submit guest details without creating a customer login or password.
- Automatically allocate physical rooms through backend availability validation.
- Display branch contact and location information.
- Support guest booking confirmation workflows.
- Provide guest-facing booking documents and receipts.
- Protect booking requests using guest-session authentication and idempotency controls.

### 2. Booking Management

- View and manage bookings through authorized management screens.
- Support online guest bookings.
- Support staff-created offline bookings.
- Support walk-in booking creation.
- Validate availability before booking confirmation.
- Provide booking inspection and detail views.
- Track booking status and booking history.
- Support arrivals, departures, pending bookings and no-show queues.
- Maintain cancellation information and audit history.
- Support booking lifecycle actions.
- Provide authorized booking-edit workflows.
- Preserve relevant booking information for owner and branch-manager review.

### 3. Receptionist and Front-Desk Operations

The platform includes dedicated receptionist-oriented operational workflows.

Capabilities include:

- Receptionist operational panels.
- Walk-in booking creation.
- Staff-assisted booking workflows.
- Booking availability validation.
- Booking inspection and relevant operational details.
- Front-desk booking lifecycle actions.
- Action menus for supported operations.
- Operational queue visibility.
- Clear confirmation flows for sensitive actions.
- Integration with existing booking and staff authorization workflows.

Receptionist operations must respect the permissions assigned to the staff account and the branch to which the staff member belongs.

### 4. Branch Management

- Maintain branch information.
- Manage branch-specific room inventory.
- Manage room categories.
- Configure branch-specific pricing rules.
- Maintain pricing audit records.
- Restrict branch managers to their assigned branch.
- Provide branch-level operational visibility.
- Support configurable branch information and contact details.

### 5. Owner Dashboard and Administration

The owner management area supports company-wide oversight and administrative workflows.

Capabilities include:

- Owner dashboard.
- Company-wide branch visibility.
- Branch-level operational reporting.
- Consolidated finance and expense reporting.
- Profit-and-loss reporting.
- Owner-level settings.
- Multi-owner administration.
- Owner invitation management.
- Owner invitation acceptance workflow.
- Administrative activity auditing.
- Owner-level access controls.

Owner-only data must remain protected from branch-manager and other unauthorized staff access.

### 6. Multi-Owner Management

The platform includes owner administration and invitation workflows.

Supported capabilities include:

- Owner invitation creation.
- Invitation status management.
- Invitation acceptance through a dedicated application page.
- Owner administration interfaces.
- Administrative audit records.
- Backend authorization for protected owner operations.
- Separation of owner administration from ordinary branch operations.

Invitation and administrative workflows must be validated against the configured production email and authentication settings before release.

### 7. Staff Management and Payroll

Staff management supports branch-level employee administration.

Capabilities include:

- Staff management.
- Branch staff records.
- Staff employment status tracking.
- Staff deactivation and termination information.
- Authorized staff-status changes.
- Staff management interfaces.
- Salary payment records.
- Salary payment correction workflows.
- Salary payment void operations.
- Audit history for relevant payroll actions.

Payroll and staff information must be accessible only to authorized users.

### 8. Guest Receipts and Booking Documents

The platform includes guest-facing document and receipt workflows.

Capabilities include:

- Booking confirmation documents.
- Guest receipt generation utilities.
- Guest document management.
- Booking-linked document information.
- Guest confirmation interfaces.
- Reusable frontend document utilities.

Receipt and document information must correspond to the correct booking and payment records. Production document workflows should be checked for accuracy before release.

### 9. Media Management

The media management area supports hotel image and asset administration.

Capabilities include:

- Hotel media asset management.
- Media ordering and sorting.
- Cover-image management.
- Media management interfaces.
- Backend media services.
- Controlled access to media administration.
- Integration with application media context and API services.

### 10. Notifications and Communication

The application includes notification and communication-related services.

Capabilities include:

- Operational notification workflows.
- Booking-related notifications.
- Email service integration.
- SMTP configuration support.
- Owner and administrative communication workflows.
- Server-side handling of communication credentials.

Production email delivery requires valid SMTP configuration and end-to-end verification.

---

## User Roles and Access

The platform uses role-based access control.

| Role | Intended access |
|---|---|
| Owner | Company-wide administration, owner dashboard, branches, consolidated finance, reports, owner settings and authorized administrative workflows. |
| Branch Manager | Operational management for the assigned branch, subject to permissions. |
| Customer / Guest | Public booking and permitted guest-facing booking interactions. |

Receptionist and front-desk workflows are provided through authorized staff operations and must respect the configured staff permissions.

Important access-control requirements:

- Authorization must be enforced by backend APIs.
- Frontend navigation visibility is not a substitute for backend authorization.
- Branch managers must not access unauthorized branches.
- Branch managers must not access owner-only company-wide finance information.
- Guests must not access staff management interfaces.
- Owner administration must be protected.
- Sensitive administrative actions must be auditable.

---

## Booking and Business Rules

The following rules are part of the approved product requirements and must be preserved when modifying the application.

### Public Booking Rules

- Guests do not need a customer account or password.
- Guest details include the guest's name and contact information.
- Public availability must not expose physical room numbers, floors or internal room records.
- Physical room allocation is performed by the backend.
- Guest-session tokens are sent through the `X-Guest-Token` request header.
- Guest tokens must not be placed in URLs.
- Booking idempotency keys are generated client-side and stored in session storage.
- Guest personal information must not be included in idempotency keys or URLs.
- Application business time zone is `Asia/Kolkata`.

### Payment Rules

- Razorpay is the selected online payment provider.
- Online guest bookings require full online payment when online payments are enabled.
- Pay-at-property and online partial-payment flows are not part of the approved public online-booking rule.
- Test and live payment environments must remain separate.
- Live payments must not be enabled until production credentials, webhook verification and end-to-end testing are complete.
- Unpaid online bookings are subject to automatic cancellation 30 minutes after their scheduled check-in time, according to the configured booking workflow.

### Booking Modification Rules

- Duration changes and stay extensions are offline staff workflows.
- Guests must not receive unsupported self-service duration modification controls.
- Guest-count and special-request changes may be handled through the permitted booking-edit workflow.
- Maximum occupancy is four guests.
- Two guests are included in the base occupancy.
- An additional-person charge of ₹300 applies for each additional guest.

### Cancellation and Audit Rules

- Cancellation reasons must be retained for customer-, staff- and system-initiated cancellations.
- Cancellation information must remain available in booking history.
- Owner and relevant branch managers must be able to review cancellation information.
- Automatic cancellations must also preserve their cancellation reason and relevant audit information.
- Status changes must not erase historical cancellation details.

### Pricing and Promotions

Standard rates and promotional rules are business-controlled configuration.

Do not replace approved prices with guessed values or arbitrary hard-coded prices.

Approved promotional rules:

- Monday offer: ₹99 for one hour, Non-AC rooms only.
- Thursday offer: ₹299 for two hours with chicken biryani and a cool drink, Non-AC rooms only.

Taxes, rates, additional-person charges and promotional eligibility must be validated against the authoritative application configuration before production use.

---

## Finance and Reporting

The finance area is designed to support three separate reporting scopes.

### 1. Branch-Wise Expenses

- Expenses attributable to each individual branch.
- Branch-level expense summaries.
- Expense category reporting.
- Date-based filtering.
- Branch finance dashboards.

### 2. Company-Wide Expenses

- Central expenses that do not belong to an individual branch.
- Company-wide expense summaries.
- Central expense reporting.
- Owner-level visibility.

### 3. Consolidated Expenses

Consolidated reporting combines:

- Branch expenses.
- Company-wide expenses.
- Applicable expense categories.
- Selected reporting periods.

Finance reporting includes:

- Expense management.
- Expense analytics.
- Summary metrics.
- Visual charts and graphs.
- Branch finance reporting.
- Company-wide reporting.
- Profit-and-loss reporting.

### Demo Finance Data

Demo or sample finance data may be used to demonstrate dashboards, charts and reporting requirements.

Important rules:

- Demo data must be clearly labelled.
- Demo data must not be presented as actual transactions.
- Demo data must not be included in actual financial records.
- Demo data must not affect actual profit-and-loss calculations.
- Branch-wise and company-wide reporting must remain distinguishable.

---

## Technology Stack

The project uses a separate frontend and backend architecture.

| Area | Technology / Service |
|---|---|
| Frontend | React |
| Frontend language | TypeScript |
| Frontend runtime | Node.js |
| Package manager | npm |
| Backend | Python |
| Backend API | Flask-based application |
| Backend serving | Waitress used in the Windows development environment |
| Database target | PostgreSQL through Supabase |
| Database migrations | Alembic |
| Earlier local database tooling | MySQL 8 |
| Online payments | Razorpay |
| Version control | Git |
| Source hosting | GitHub |

Use the current dependency files and application configuration as the source of truth for exact package versions and startup commands.

---

## Project Structure

The repository is organized into frontend and backend applications.

```text
HotelHGrand/
│
├── backend/
│   ├── app/
│   │   ├── models/
│   │   ├── routes/
│   │   ├── services/
│   │   └── application initialization
│   │
│   ├── migrations/
│   │   └── versions/
│   │
│   ├── tests/
│   │
│   ├── configuration files
│   └── environment examples
│
├── frontend/
│   ├── src/
│   │   ├── components/
│   │   │   ├── common/
│   │   │   ├── expenses/
│   │   │   ├── layout/
│   │   │   ├── operations/
│   │   │   └── staff/
│   │   │
│   │   ├── context/
│   │   ├── pages/
│   │   ├── services/
│   │   ├── styles/
│   │   ├── types/
│   │   └── utils/
│   │
│   ├── tests/
│   ├── package.json
│   └── TypeScript/Vite configuration
│
├── README.md
└── .gitignore
```

This is a high-level representation. Refer to the checked-out branch for the exact current directory structure.

---

## Local Development Setup

### Prerequisites

Install the tools required by the current project configuration:

- Git
- Node.js and npm
- Python 3.12 (used in the development environment)
- Access to the configured PostgreSQL/Supabase database or a compatible local development database
- Razorpay test credentials if testing payment workflows

### 1. Clone the Repository

```powershell
git clone https://github.com/hotelhgrand/Booking_platform.git

cd Booking_platform
```

### 2. Set Up the Backend

From the repository root:

```powershell
cd backend

py -3.12 -m venv .venv

.\.venv\Scripts\Activate.ps1

python -m pip install --upgrade pip
```

Install backend dependencies using the dependency file present in the repository.

For a project containing `requirements.txt`:

```powershell
pip install -r requirements.txt
```

Configure local backend environment variables using the appropriate example environment file.

Do not copy production secrets into source control.

### 3. Configure the Database

Confirm that the backend is configured for the intended development database.

Check:

- Database connection URL.
- Database credentials.
- Database connectivity.
- Alembic configuration.
- Current database migration state.

Apply migrations using the configured Alembic setup:

```powershell
flask db upgrade
```

If the project uses the standalone Alembic entry point, use the configured command instead:

```powershell
alembic upgrade head
```

Verify the migration head before proceeding.

### 4. Start the Backend

Use the backend startup command defined by the current application configuration.

The Windows development environment has used Waitress for backend serving.

Do not assume a particular module name or port without checking the current application startup configuration.

### 5. Set Up the Frontend

Open a second PowerShell terminal:

```powershell
cd frontend

npm install
```

Start the frontend using the script defined in `frontend/package.json`.

For a Vite-based development setup:

```powershell
npm run dev
```

Use the actual scripts in `package.json` if they differ.

### 6. Connect Frontend and Backend

Configure the frontend API base URL using the environment variable expected by the current frontend API client.

Verify:

- Backend is reachable from the browser.
- CORS allows the intended frontend origin.
- API requests use the correct backend URL.
- Database credentials remain server-side.
- Payment secrets are never exposed to the frontend.
- Guest and staff authentication work against the intended development database.

---

## Environment Configuration

Environment variable names may differ between development and production.

Always check:

- Backend configuration and settings modules.
- Backend environment example files.
- Frontend API configuration.
- Payment service configuration.
- Database migration configuration.

Typical configuration areas include:

| Configuration | Purpose |
|---|---|
| Database URL | PostgreSQL/Supabase connection |
| Application secret | Session and token security |
| CORS origins | Approved frontend origins |
| Environment mode | Development, test or production |
| Razorpay key ID | Payment provider configuration |
| Razorpay key secret | Backend payment authentication |
| Razorpay webhook secret | Payment webhook verification |
| Frontend API URL | Backend API base URL |
| SMTP settings | Email delivery configuration |

### Secret Management

Never commit:

- Real `.env` files.
- Database passwords.
- Supabase service-role keys.
- Razorpay key secrets.
- Razorpay webhook secrets.
- SMTP passwords.
- Private keys.
- Access tokens.
- Customer personal information.

Keep only safe placeholder values in example environment files.

---

## Database and Migrations

The application uses Alembic for database schema management.

The project has included local MySQL development and migration work, with Supabase PostgreSQL as the cloud database target.

The current production database connection, credentials and migration state must be verified before production deployment.

### Database Areas

The database supports application areas including:

- Branches.
- Room inventory.
- Room categories.
- Branch pricing rules.
- Pricing audit history.
- Bookings.
- Payments and payment attempts.
- Customers.
- Customer feedback.
- Notifications.
- Expenses.
- Staff records.
- Payroll records.
- Hotel media assets.
- Owner administration.
- Owner invitations.
- Administrative audit logs.
- SMTP settings.

### Latest Migration

The latest documented migration is:

```text
e6f4a9c21b08_add_ops_payroll_media_and_multi_owner_audit.py
```

This migration includes schema updates related to:

- Booking no-show audit information.
- Branch staff employment and deactivation information.
- Salary payment void and correction information.
- Hotel media cover and sorting metadata.
- Owner invitations.
- Administrative audit logs.
- SMTP settings.

The migration is part of the Alembic migration history.

### Migration Commands

Check the current migration heads:

```powershell
flask db heads
```

Check the current database migration revision:

```powershell
flask db current
```

Apply pending migrations:

```powershell
flask db upgrade
```

### Important Database Practices

1. Back up the database before applying production migrations.
2. Review migration scripts before production execution.
3. Apply migrations in the correct order.
4. Verify the Alembic head after migration.
5. Keep production credentials outside Git.
6. Do not run destructive cleanup scripts against production data.
7. Use a separate QA/test database for destructive or repeatable tests.
8. Verify existing business data after schema upgrades.
9. Confirm foreign-key relationships and audit history are preserved.
10. Test migrations against the intended database engine before production deployment.

---

## Testing and Quality Checks

The project includes backend and frontend automated tests.

### Backend Testing

The backend uses Python `unittest`.

Run the complete backend test suite from the backend directory:

```powershell
cd backend

python -m unittest discover -s tests -v
```

The backend test coverage includes workflows such as:

- API hardening.
- Availability validation.
- Guest booking.
- Booking notifications.
- Booking lifecycle.
- Database migrations.
- Operational upgrades.
- Guest receipt documents.
- Owner administration.
- Multi-owner workflows.
- Receptionist portal.
- Walk-in booking.

A previously completed regression run reported:

```text
Ran 299 tests

OK (skipped=7)
```

This is a historical verification result, not a guarantee that all future changes remain passing. Run the suite against the current code before release.

### Frontend Testing

From the frontend directory:

```powershell
cd frontend

npm test
```

Run the TypeScript check:

```powershell
npm run typecheck
```

Run the production build:

```powershell
npm run build
```

Check available scripts if names differ:

```powershell
npm run
```

### Code Quality Checks

From the repository root:

```powershell
git diff --check
```

Before committing:

```powershell
git status
```

Review all staged files and ensure no secrets, database backups, virtual environments or generated build files are included.

### Manual Acceptance Checks

Before release, verify the following:

#### Guest Booking

- [ ] Guests can browse branches and categories without logging in.
- [ ] Public availability never exposes physical room numbers.
- [ ] Backend room allocation works correctly.
- [ ] Two guests cannot reserve the same inventory beyond available capacity.
- [ ] Repeated booking requests do not create duplicate bookings.
- [ ] Guest tokens are not exposed in URLs.
- [ ] Booking confirmation displays the correct details.
- [ ] Guest receipts and booking documents correspond to the correct booking.

#### Receptionist and Walk-In Operations

- [ ] Authorized receptionist workflows are accessible.
- [ ] Walk-in booking creation works.
- [ ] Room availability is validated before confirmation.
- [ ] Booking details are displayed correctly.
- [ ] Operational queues show the correct booking information.
- [ ] Unsupported actions are not available to unauthorized staff.
- [ ] Booking lifecycle actions preserve relevant history.

#### Owner and Staff Administration

- [ ] Owner dashboard displays company-wide information.
- [ ] Owner invitations can be created.
- [ ] Invitation acceptance works correctly.
- [ ] Owner administrative actions are authorized.
- [ ] Administrative audit records are preserved.
- [ ] Branch managers remain restricted to their assigned branch.
- [ ] Staff status changes are recorded correctly.
- [ ] Salary payment corrections and void operations preserve history.

#### Booking and Cancellation

- [ ] Cancellation reasons remain visible in booking history.
- [ ] Customer-, staff- and system-initiated cancellations are recorded.
- [ ] Automatic cancellations preserve their reasons.
- [ ] Owner and relevant branch manager can review cancellation information.
- [ ] Booking history remains accurate after status changes.

#### Payments

- [ ] Razorpay test-mode order creation works.
- [ ] Payment success and failure are handled correctly.
- [ ] Payment retries work as configured.
- [ ] Webhook signatures are verified.
- [ ] Duplicate webhook events are handled safely.
- [ ] Unpaid booking cancellation follows the approved timing rules.
- [ ] Live payment credentials are not used in test environments.

#### Finance and Reporting

- [ ] Branch-wise expenses display correctly.
- [ ] Company-wide expenses display correctly.
- [ ] Consolidated expenses include the appropriate sources.
- [ ] Finance filters and charts use the same selected date range and data source.
- [ ] Demo finance data is clearly labelled.
- [ ] Demo data is excluded from actual financial records and profit-and-loss calculations.

#### Media and Communication

- [ ] Media management is restricted to authorized users.
- [ ] Cover-image and media ordering workflows work correctly.
- [ ] SMTP configuration is handled securely.
- [ ] Email delivery is verified using the intended environment.
- [ ] Communication credentials are not exposed to the browser.

#### Release

- [ ] Backend starts successfully.
- [ ] Frontend production build succeeds.
- [ ] Database migrations are current.
- [ ] All four branches have correct information.
- [ ] Owner and branch-manager permissions are verified using separate accounts.
- [ ] Production hosting and HTTPS work correctly.

---

## Security and Data Protection

Security must be enforced across both frontend and backend.

Important requirements:

- Enforce authorization on every protected backend endpoint.
- Keep database credentials and payment secrets server-side.
- Never expose privileged database credentials to the browser.
- Use HTTPS in production.
- Use secure application and session secrets.
- Validate and normalize user input on the backend.
- Apply rate limiting to sensitive public endpoints and authentication flows.
- Avoid placing guest personal information or authentication tokens in URLs.
- Protect staff and owner authentication workflows.
- Restrict database access using least-privilege credentials.
- Preserve audit records for sensitive administrative operations.
- Maintain cancellation and payroll audit history.
- Separate development, QA and production credentials.
- Avoid logging secrets, authentication tokens or sensitive customer information.
- Verify CORS configuration against approved origins.
- Protect payment webhook endpoints and verify webhook signatures.

---

## Deployment Checklist

Complete the following before production launch.

### Infrastructure and Database

- [ ] Confirm production frontend hosting.
- [ ] Confirm production backend hosting.
- [ ] Confirm the production Supabase project.
- [ ] Obtain and verify production database connection details.
- [ ] Configure restricted database credentials.
- [ ] Confirm database network access.
- [ ] Take a production database backup.
- [ ] Review pending Alembic migrations.
- [ ] Apply migrations in the correct order.
- [ ] Verify the final migration revision.

### Application Configuration

- [ ] Configure production environment variables.
- [ ] Configure secure application/session secrets.
- [ ] Configure approved production CORS origins.
- [ ] Configure HTTPS.
- [ ] Verify frontend and backend API connectivity.
- [ ] Verify production logging and error handling.

### Payments and Communication

- [ ] Complete Razorpay test-mode acceptance checks.
- [ ] Configure Razorpay live credentials only when ready.
- [ ] Register the production webhook URL.
- [ ] Configure the production webhook secret.
- [ ] Verify payment signature handling.
- [ ] Test payment success, failure and retry workflows.
- [ ] Verify automatic unpaid-booking cancellation.
- [ ] Configure production SMTP settings.
- [ ] Test invitation and notification email delivery.

### Business Workflows

- [ ] Verify all four branches.
- [ ] Verify room inventory and categories.
- [ ] Verify approved prices and promotional rules.
- [ ] Verify guest booking and confirmation.
- [ ] Verify walk-in booking and receptionist workflows.
- [ ] Verify owner and multi-owner administration.
- [ ] Verify branch-manager permissions.
- [ ] Verify staff and payroll operations.
- [ ] Verify cancellation history and audit records.
- [ ] Verify guest receipts and booking documents.
- [ ] Verify branch-wise and consolidated finance.
- [ ] Confirm demo finance data is separated from actual transactions.

### Final Release

- [ ] Run backend regression tests.
- [ ] Run frontend tests.
- [ ] Run TypeScript checks.
- [ ] Run frontend production build.
- [ ] Perform end-to-end browser testing.
- [ ] Confirm database backup and recovery procedures.
- [ ] Confirm monitoring and incident response arrangements.

---

## Known Setup Dependencies and Pending Verification

The presence of application code does not automatically confirm that every external integration is production-ready.

The following must be verified in the target deployment:

1. Production Supabase project connection details, credentials, network access and database migration state.
2. Production frontend and backend hosting configuration.
3. Domain, HTTPS and environment-variable configuration.
4. Razorpay live activation, production webhook endpoint and payment verification.
5. Scheduled execution for unpaid-booking automatic cancellation.
6. Production SMTP configuration and email delivery.
7. Final browser-level verification of guest, receptionist, branch-manager, owner and finance workflows.
8. Production database backup and recovery procedures.
9. Exact local startup commands and environment variable names from the checked-in configuration.

Do not assume that a feature is production-ready solely because its source code or automated tests exist.

---

## Repository

**GitHub Repository:**

https://github.com/hotelhgrand/Booking_platform

**Default Branch:** `main`

**Project:** HotelHGrand (HR Grand)

**Development:** Active

---

*HotelHGrand — Hotel Booking, Front-Desk Operations and Business Management Platform.*