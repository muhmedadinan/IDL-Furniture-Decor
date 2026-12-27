# IDL Furniture & Decor

IDL Furniture & Decor is a single-vendor furniture and home decor e-commerce web application.

Customers can browse products by category, manage accounts (email/OTP and Google Sign-In), saved addresses, carts, wishlists, wallets, orders, pre-shipment cancellations, delivered-order returns, and GST invoices. Administrators manage customers, categories, products, inventory, orders, payments, coupons, offers, returns/refunds, shipping settings, and store configuration.

> **Payment Mode Notice:** Razorpay integration is strictly restricted to **Test Mode** (`RAZORPAY_MODE=test`, `rzp_test_` keys). Live payments are blocked in backend settings, the Razorpay provider client, and frontend checkout validation.

## Technology Stack

- **Backend:** Python, Django `6.1.3`, Django REST Framework `3.18.3`, SimpleJWT `5.5.1` (with token rotation and blacklist), `django-cors-headers` `4.9.0`, `google-auth[requests]` `2.63.4`, `cloudinary` `1.47.0`, `reportlab` `5.2.0`, `pillow` `13.0.0`, `redis` `7.1.0`, `gunicorn` `23.0.0`
- **Database & Cache:** PostgreSQL (`psycopg2-binary` `2.9.13`), Redis (mandatory shared cache in production for DRF throttling; local memory cache by default in development)
- **Media Storage:** Cloudinary (`common.storage.CloudinaryImageStorage`) for profile, product, and store logo images
- **Frontend:** React `19.3.1`, Vite `8.4.0`, React Router `7.18.7`, Axios `1.22.0`, Lucide React, React Toastify, `react-easy-crop`

## Repository Structure

```text
IDL-Furniture-Decor/
├── backend/
│   ├── apps/          # 18 domain Django apps
│   ├── common/        # Shared storage, exceptions, pagination, constants, serializers
│   ├── config/        # Settings, root URL routing, WSGI/ASGI, config tests
│   ├── devtools/      # Local Razorpay webhook forwarding proxy and unit tests
│   ├── manage.py
│   ├── requirements.txt
│   └── .env.example
├── frontend/
│   ├── src/           # Feature-based React app (features, services, components, layouts, utils)
│   ├── index.html
│   ├── vite.config.js
│   ├── eslint.config.js
│   ├── package.json
│   └── .env.example
├── CODEX-README.md    # Detailed architecture and business-rule guidelines
└── GOOGLE_AUTH_SETUP.md
```

### Backend Django Apps (`backend/apps/`)

`addresses`, `auth` (`accounts`), `cart`, `category`, `checkout`, `coupons`, `dashboard`, `inventory`, `invoices`, `offers`, `orders`, `payments`, `products` (`catalog`), `profile`, `returns_refunds`, `settings`, `wallet`, `wishlist`.

## Local Development Setup

### Prerequisites

- Python `3.12+` (verified locally on `3.14.6`; Django `6.1` supports `3.12`–`3.14`)
- PostgreSQL
- Node.js and npm (verified locally on Node `v24.21.0`, npm `11.19.0`)
- Optional in local development: Redis (falls back to `LocMemCache` when `REDIS_URL` is blank)

### Backend

1. Create and activate a virtual environment inside `backend/`.
2. Install dependencies from `backend/requirements.txt`:
   ```bash
   pip install -r requirements.txt
   ```
   *(Note: `gunicorn==23.0.0` targets Linux/Unix production deployments such as Ubuntu 24.04 LTS.)*
3. Copy `backend/.env.example` to `backend/.env` and fill in your local PostgreSQL, SMTP, Cloudinary, Razorpay **Test Mode**, and optional Google OAuth values. Never commit `.env` files.
4. Run system checks and apply migrations to your local development database:
   ```bash
   python manage.py check
   python manage.py migrate
   ```
5. Start the development server:
   ```bash
   python manage.py runserver
   ```

### Frontend

1. Install dependencies from `frontend/`:
   ```bash
   npm ci
   ```
2. Copy `frontend/.env.example` to `frontend/.env` and configure `VITE_API_BASE_URL` (localhost HTTP is allowed only in development) and optional `VITE_GOOGLE_CLIENT_ID`.
3. Start the Vite dev server:
   ```bash
   npm run dev
   ```

## Environment Configuration Reference

Refer to the committed templates for all variable names and placeholders:

- Backend: `backend/.env.example`
- Frontend: `frontend/.env.example`

Key production requirements validated at startup when `DJANGO_ENV=production`:

- `DEBUG=False`, strong `SECRET_KEY`, explicit hostname-only `ALLOWED_HOSTS`, HTTPS-only `CORS_ALLOWED_ORIGINS` and `CSRF_TRUSTED_ORIGINS`
- `SECURE_SSL_REDIRECT=True`, `SESSION_COOKIE_SECURE=True`, `CSRF_COOKIE_SECURE=True`, positive `SECURE_HSTS_SECONDS`
- `REDIS_URL` (`redis://` or `rediss://`)
- `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT`
- `CLOUDINARY_CLOUD_NAME`, `CLOUDINARY_API_KEY`, `CLOUDINARY_API_SECRET`
- `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`
- `RAZORPAY_MODE=test`, `RAZORPAY_KEY_ID` (`rzp_test_...`), `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET`
- Frontend `npm run build` (`mode=production`) requires an absolute HTTPS `VITE_API_BASE_URL`.

## Testing & Verification

### Backend (from `backend/`)

```bash
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test
python -m unittest -v devtools.test_razorpay_webhook_proxy
```

Targeted suites (no database required):

```bash
python manage.py test common.tests config.tests
```

### Frontend (from `frontend/`)

```bash
npm test
npm run lint
npm run build
```

*(Production builds require an HTTPS `VITE_API_BASE_URL` in the build environment.)*

## Deployment Overview

Target environment: **AWS EC2 (Ubuntu 24.04 LTS)** with **Nginx + Gunicorn (`config.wsgi:application`) + PostgreSQL + Redis + Cloudinary**, **Razorpay Test Mode only**, and Google OAuth.

- Health endpoint: `GET /api/health/` returns `{"status": "ok"}`.
- Static root for Django admin assets: `backend/staticfiles/` (via `python manage.py collectstatic --noinput`).
- Frontend production build output: `frontend/dist/` (served with SPA fallback to `index.html`).
- Structured console logging outputs to stdout/stderr for Gunicorn/systemd (`journald`).
- Reverse proxy notes: overwrite `X-Forwarded-Proto` with `$scheme`, forward `X-Razorpay-Signature` and `X-Razorpay-Event-Id` headers on `/api/payments/razorpay/webhook/` (`client_max_body_size 1m`), and allow up to `45m` on `/api/` for multi-image product uploads (`8 × 5 MB`).

See `CODEX-README.md` for detailed domain and business rules, and `GOOGLE_AUTH_SETUP.md` for Google OAuth setup.
