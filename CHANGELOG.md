# Changelog

All notable repository milestones below are recorded from the verified Git history on `feature/admin-user-main`. Release version numbers have not been assigned.

## Implemented History

### 2026-12-28
- **`4067307`** — Hardened production deployment configuration: added Cloudinary `store/` support (`idl-furniture/store-images`) and unit tests, pinned `gunicorn==23.0.0`, added console `LOGGING`, DB pooling/health-check/timeout/SSL options, SMTP timeout and env configuration, `GET /api/health/`, production environment validation, updated `backend/.env.example`, added HTTPS build validation for `VITE_API_BASE_URL`, hardened `api.js` endpoint normalization against external origins, and updated `frontend/index.html` title to `IDL Furniture & Decor`.
- **`0bf054c`** — Repaired 12 stale relative paths across 5 frontend test files, registered `"test": "node --test"` in `frontend/package.json`, moved `parseWalletContributionPaise` and `isActiveCheckoutIntent` into `frontend/src/utils/checkout.js`, and resolved all frontend ESLint errors and warnings.

### 2026-12-27
- **`3126dbc`** — Added `*.dump` ignore rule to `.gitignore`.
- **`9c97d27`** — Updated `CODEX-README.md` to reflect the reorganized backend architecture and implemented features.
- **`061cb8f`** — Completed backend app and shipping ownership reorganization (moved `CommerceConfiguration` to `apps.orders`, relocated URLs/helpers/constants/tests).
- **`61e96ae`** — Completed remaining admin and customer application features.

### 2026-12-19
- **`8ee8fb5`** — Refactored commerce apps and improved checkout and payment flows.

### 2026-12-16
- **`c5d0301`** — Completed Razorpay interface and payment method integration.
- **`b8a7c77`** — Completed admin payment reconciliation interface.

### 2026-12-15
- **`06fc457`** — Added customer read-only shipping configuration API.
- **`c25785e`** — Completed Razorpay backend integration safeguards and inventory backend integration.

### 2026-12-12
- **`bcfe0d2`** — Added logout confirmation dialogs for customer and admin interfaces.
- **`06bf48e`** — Implemented Google authentication registration and login for customers.
- **`7cef0eb`** — Updated theme, categories, and profile features.

### 2026-12-11
- **`7d89f9c`** — Updated custom zoom on product detail view, cart page, wishlist page, and admin category features.

### 2026-12-08
- **`910a794`** — Implemented customer product listing, cart, and wishlist.

### 2026-12-07
- **`2e7a1bf`** — Implemented Cloudinary integration on admin side.
- **`946eaa3`** — Implemented admin category management and product management.

### 2026-12-04
- **`6e2794e`** — Merged pull request `#1` from `muhmedadinan/auth/adminpage` (GitHub PGP-signed merge commit; current `main` base).
- **`802bec1`** — Updated admin dashboard, customer management, block/unblock, and search.

### 2026-12-02
- **`0d9e6aa`** — Updated frontend components, pages, and context.
- **`5bb46ef`** — Initial commit: IDL Furniture & Decor project.

## Planned / Upcoming (Not Yet Executed)

- Root documentation cleanup completed: replaced unrelated zrok README and CHANGELOG content and removed the unrelated LICENSE. No project license has been selected.
- Open and merge the pull request from `feature/admin-user-main` into `main`.
- Provision AWS EC2 (Ubuntu 24.04 LTS), Nginx, Gunicorn systemd service, PostgreSQL, Redis, DNS, and TLS certificates.
- Execute production `manage.py check --deploy`, `collectstatic`, migrations, and rebuild `frontend/dist/` with the production HTTPS `VITE_API_BASE_URL`.
- Register the production HTTPS Razorpay **Test Mode** webhook endpoint and Google OAuth authorized JavaScript origin.
- Normalize `backend/requirements.txt` encoding from UTF-16 LE BOM to UTF-8 (optional cleanup).
