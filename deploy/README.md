# IDL Furniture & Decor — Ubuntu 24.04 EC2 Deployment & Rollback Runbook

This is a **reference runbook** for deploying IDL Furniture & Decor to an Ubuntu 24.04 LTS AWS EC2 instance using Nginx, Gunicorn, systemd, PostgreSQL, Redis, Cloudinary, Google OAuth, and **Razorpay Test Mode only**.

> **Important:** All shell commands in this document are **documented commands to run during an approved deployment**, NOT commands already executed by the repository tooling.
>
> **Placeholders used throughout:**
> - `<DOMAIN>` — public HTTPS hostname (e.g., `shop.example.com`)
> - `/srv/idl-furniture-decor` — application checkout root
> - `/etc/idl-furniture/backend.env` — production secrets file (outside the repo)
> - `<DB_NAME>`, `<DB_USER>` — PostgreSQL database and role names
> - `<TLS_CERT_PATH>`, `<TLS_KEY_PATH>` — TLS certificate and private key paths
> - `<GOOGLE_WEB_CLIENT_ID>` — Google OAuth 2.0 Web Client ID
> - `<RELEASE_REF>` — Git tag or commit SHA to deploy

---

## Key Deployment Contracts

- **Single trusted proxy:** `REST_FRAMEWORK['NUM_PROXIES'] = 1` in production matches the single Nginx proxy overwriting `X-Forwarded-For` with `$remote_addr`. If you later add an AWS ALB, CloudFront, or another proxy in front of Nginx, **both** `X-Forwarded-For` handling and `NUM_PROXIES` must be revisited.
- **Razorpay Test Mode only:** Production startup rejects any mode other than `RAZORPAY_MODE=test` or any key not starting with `rzp_test_`.
- **No secrets in the repo:** Keep secrets solely in `/etc/idl-furniture/backend.env` (`chmod 640`, `root:idl`). Do **not** leave a `.env` file inside `/srv/idl-furniture-decor/backend/`.
- **Cloudinary media storage:** All user/product/store image uploads go to Cloudinary (`idl-furniture/profile-images`, `idl-furniture/product-images`, `idl-furniture/store-images`). Do **not** expose `/srv/idl-furniture-decor/backend/media/` publicly in Nginx.
- **Private Redis & PostgreSQL:** Neither service may be exposed to the public internet.
- **Synchronous upload timeout caveat:** Gunicorn's `timeout = 120` seconds is provisional and is **not** a hard total wall-clock deadline. Product creation and image batch uploads currently run Pillow encoding and sequential Cloudinary network calls (`exists` 15s + `upload` 30s per image, up to 8 images, plus `destroy` 15s each on rollback) inside `transaction.atomic()`. Theoretical worst-case exposure is `360s` (`465s` with rollback deletes). Plan to move uploads outside `transaction.atomic()` or adopt signed direct browser-to-Cloudinary uploads in a future release.

---

## 1. Ubuntu 24.04 Host Prerequisites

Install system packages:

```bash
sudo apt update
sudo apt install -y \
  git curl ca-certificates \
  python3 python3-venv python3-dev build-essential libpq-dev \
  postgresql postgresql-client \
  redis-server \
  nginx certbot python3-certbot-nginx
```

Install a supported Node.js LTS release (needed only if building `frontend/dist` on EC2; alternatively build in CI or locally and upload `dist/`).

Ensure `/tmp` has adequate free disk space for concurrent large multipart uploads (Django spills uploaded files larger than `2.5 MB` to `/tmp` via `TemporaryUploadedFile`, and admin product uploads can reach `45 MB` per request while `PrivateTmp=true` is enabled in `idl-backend.service`).

---

## 2. DNS, Domain, TLS, Security Group & Firewall

- **DNS:** Point an `A` record (and optional `AAAA` record) for `<DOMAIN>` to the EC2 instance's Elastic IP.
- **AWS EC2 Security Group (inbound):**
  - `80/tcp` from `0.0.0.0/0` (ACME challenge + HTTP→HTTPS redirect)
  - `443/tcp` from `0.0.0.0/0` (HTTPS traffic)
  - `22/tcp` from **your admin IP only**
  - Do **not** open `5432/tcp` (PostgreSQL), `6379/tcp` (Redis), or `8000/tcp` (Gunicorn) publicly.
- **Host firewall (optional UFW defense-in-depth):**
  ```bash
  sudo ufw allow OpenSSH
  sudo ufw allow 'Nginx Full'
  sudo ufw enable
  ```
- **ACME challenge directory:**
  ```bash
  sudo mkdir -p /var/www/certbot
  ```
  *(Issue the TLS certificate in **Section 8** — **after** a port-80 Nginx block is serving `/.well-known/acme-challenge/` from `/var/www/certbot`.)*

---

## 3. Service User & Directory Permissions

Create the dedicated non-root `idl` user and directories:

```bash
sudo useradd --system --home-dir /srv/idl-furniture-decor --shell /usr/sbin/nologin idl
sudo mkdir -p /srv/idl-furniture-decor /etc/idl-furniture /var/backups/idl-furniture
sudo chown idl:idl /srv/idl-furniture-decor
sudo chmod 750 /etc/idl-furniture
sudo chown root:idl /var/backups/idl-furniture
sudo chmod 750 /var/backups/idl-furniture
```

Clone the repository as `idl` (or transfer files and fix ownership):

```bash
sudo -u idl git clone <REPO_URL> /srv/idl-furniture-decor
sudo -u idl git -C /srv/idl-furniture-decor checkout <RELEASE_REF>
```

*(Ensure parent directories `/srv` and `/srv/idl-furniture-decor` allow traverse `o+x` for `www-data`, or grant group read access to `www-data`. Permissions on `backend/staticfiles` and `frontend/dist` are applied in Sections 9 and 10 after those directories are created.)*

---

## 4. PostgreSQL & Redis Prerequisites

- **PostgreSQL (local EC2 option):**
  - Confirm PostgreSQL listens on `127.0.0.1` only (default on Ubuntu).
  - Create a dedicated database `<DB_NAME>` and role `<DB_USER>` with a strong password (never reuse a superuser).
  - If using AWS RDS PostgreSQL instead, set `DB_SSLMODE=verify-full` (with the RDS CA bundle) or `require`, and remove `postgresql.service` from `After=` in `idl-backend.service`.
- **Redis (local EC2 option):**
  - Verify `/etc/redis/redis.conf` binds to `127.0.0.1 ::1` (`protected-mode yes`) and configure authentication if required by your environment.
  - Restart and verify:
    ```bash
    sudo systemctl enable --now postgresql redis-server
    redis-cli ping
    ```
  - If using AWS ElastiCache instead, use a `rediss://` URL in `REDIS_URL` and remove `redis-server.service` from `After=` in `idl-backend.service`.

---

## 5. Python Virtual Environment & Dependencies

`backend/requirements.txt` is UTF-8 encoded (no BOM) and includes `gunicorn==23.0.0`.

```bash
sudo -u idl python3 -m venv /srv/idl-furniture-decor/backend/venv
sudo -u idl /srv/idl-furniture-decor/backend/venv/bin/pip install --upgrade pip
sudo -u idl /srv/idl-furniture-decor/backend/venv/bin/pip install -r /srv/idl-furniture-decor/backend/requirements.txt
```

---

## 6. Backend Environment Variable Contract

Create `/etc/idl-furniture/backend.env` outside the repository (names only below — see `backend/.env.example` for format examples; **never commit real values**):

```bash
sudo touch /etc/idl-furniture/backend.env
sudo chown root:idl /etc/idl-furniture/backend.env
sudo chmod 640 /etc/idl-furniture/backend.env
```

Required and optional keys verified in `backend/config/settings.py`:

| Category | Variable Names | Production Notes |
|---|---|---|
| Core / Django | `DJANGO_ENV`, `DEBUG`, `SECRET_KEY`, `ALLOWED_HOSTS` | `DJANGO_ENV=production`, `DEBUG=False`, fresh random `SECRET_KEY` (≥50 chars), exact `<DOMAIN>` in `ALLOWED_HOSTS` (no scheme/path). |
| Origins & Proxy | `CORS_ALLOWED_ORIGINS`, `CSRF_TRUSTED_ORIGINS`, `TRUSTED_PROXY_SSL_HEADER` | HTTPS origins only (`https://<DOMAIN>`). Set `TRUSTED_PROXY_SSL_HEADER=HTTP_X_FORWARDED_PROTO=https` behind Nginx. |
| Transport Security | `SECURE_SSL_REDIRECT`, `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE`, `SECURE_HSTS_SECONDS`, `SECURE_HSTS_INCLUDE_SUBDOMAINS`, `SECURE_HSTS_PRELOAD` | First three must be `True`. Start `SECURE_HSTS_SECONDS` positive only after verifying HTTPS (preload requires `include_subdomains=True` and `>= 31536000`). |
| Cache (Redis) | `REDIS_URL` | Required in production (`redis://...` or `rediss://...`). |
| Database | `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT`, `DB_CONN_MAX_AGE`, `DB_CONN_HEALTH_CHECKS`, `DB_CONNECT_TIMEOUT`, `DB_SSLMODE` | `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST` required; defaults in production: `DB_PORT=5432`, `DB_CONN_MAX_AGE=60`, `DB_CONN_HEALTH_CHECKS=True`, `DB_CONNECT_TIMEOUT=10`. |
| Email (SMTP) | `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_USE_TLS`, `EMAIL_USE_SSL`, `EMAIL_TIMEOUT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `DEFAULT_FROM_EMAIL` | `EMAIL_HOST_USER` and `EMAIL_HOST_PASSWORD` required. Default timeout `15s`. Do not enable both TLS and SSL. |
| Logging | `DJANGO_LOG_LEVEL` | Optional (`DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`; default `INFO`). |
| Cloudinary | `CLOUDINARY_CLOUD_NAME`, `CLOUDINARY_API_KEY`, `CLOUDINARY_API_SECRET` | All three required. Stores `profile_images/`, `product_images/`, and `store/`. |
| Razorpay (Test Mode) | `RAZORPAY_MODE`, `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET` | `RAZORPAY_MODE=test` and `rzp_test_...` prefix strictly enforced. |
| Google OAuth | `GOOGLE_OAUTH_CLIENT_ID` | Not checked at startup, but required for Google Sign-In. Must match frontend `VITE_GOOGLE_CLIENT_ID`. |
| Gunicorn (optional) | `GUNICORN_WORKERS`, `GUNICORN_THREADS`, `GUNICORN_LOG_LEVEL` | Defaults: `2` workers, `4` threads, `info`. Tune to EC2 vCPU/RAM. |

Note: `backend/config/settings.py` calls `load_dotenv(BASE_DIR / '.env')` with `override=False`, so systemd `EnvironmentFile` values take precedence. Keep no `.env` file inside the repo directory on EC2.

---

## 7. Gunicorn & Systemd Setup

Install the unit file with explicit `root:root` ownership and non-executable `0644` permissions, then enable and start the service:

```bash
sudo install -o root -g root -m 0644 /srv/idl-furniture-decor/deploy/systemd/idl-backend.service /etc/systemd/system/idl-backend.service
sudo systemd-analyze verify /etc/systemd/system/idl-backend.service
sudo systemctl daemon-reload
sudo systemctl enable --now idl-backend
sudo systemctl status idl-backend
sudo journalctl -u idl-backend -n 50 --no-pager
```

Before starting Gunicorn on a fresh database or new release, run checks, migrations, and `collectstatic` (see Sections 9 and 14).

---

## 8. TLS Certificate & Nginx Setup

**Step 8a — Bootstrap HTTP ACME challenge and issue the TLS certificate:**

Before enabling the full HTTPS config (which references `<TLS_CERT_PATH>` and `<TLS_KEY_PATH>`), enable a minimal port-80 Nginx block so Certbot can complete HTTP-01 verification:

```bash
sudo tee /etc/nginx/sites-available/idl-acme-bootstrap > /dev/null <<'EOF'
server {
    listen 80;
    listen [::]:80;
    server_name <DOMAIN>;

    location ^~ /.well-known/acme-challenge/ {
        root /var/www/certbot;
        default_type "text/plain";
        try_files $uri =404;
    }

    location / {
        return 404;
    }
}
EOF
# Replace <DOMAIN> in /etc/nginx/sites-available/idl-acme-bootstrap before enabling.
sudo ln -sf /etc/nginx/sites-available/idl-acme-bootstrap /etc/nginx/sites-enabled/idl-furniture-decor
sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t && sudo systemctl reload nginx

sudo certbot certonly --webroot -w /var/www/certbot -d <DOMAIN>
```

**Step 8b — Enable the full HTTPS Nginx configuration:**

Copy the template, replace `<DOMAIN>`, `<TLS_CERT_PATH>`, and `<TLS_KEY_PATH>`, remove the temporary bootstrap file, then validate and reload:

```bash
sudo cp /srv/idl-furniture-decor/deploy/nginx/idl-furniture-decor.conf /etc/nginx/sites-available/idl-furniture-decor
sudo nano /etc/nginx/sites-available/idl-furniture-decor
sudo ln -sf /etc/nginx/sites-available/idl-furniture-decor /etc/nginx/sites-enabled/idl-furniture-decor
sudo rm -f /etc/nginx/sites-available/idl-acme-bootstrap
sudo nginx -t
sudo systemctl reload nginx
```

Verify placeholders were replaced:

```bash
grep -n '<DOMAIN>\|<TLS_CERT_PATH>\|<TLS_KEY_PATH>' /etc/nginx/sites-available/idl-furniture-decor || echo "All placeholders replaced"
```

*Notes:*
- The template includes catch-all `default_server` blocks on ports `80` (`return 444;`) and `443` (`ssl_reject_handshake on;`), and redirects HTTP strictly to `https://<DOMAIN>$request_uri`.
- Static and SPA locations set `Strict-Transport-Security "max-age=31536000" always;` without `includeSubDomains` or `preload`. Enable those flags only after verifying HTTPS across all affected subdomains.
- `listen 443 ssl http2;` matches Ubuntu 24.04's default Nginx `1.24.0`; on Nginx `1.25.1+`, use `listen 443 ssl;` with `http2 on;`.
- If running Nginx behind `upstream idl_backend`, `keepalive 8` matches the default `2 × 4 = 8` Gunicorn threads. Adjust alongside `GUNICORN_WORKERS * GUNICORN_THREADS`.

---

## 9. Static Collection & Django Checks

Run one-off `manage.py` commands via `systemd-run` so `/etc/idl-furniture/backend.env` is parsed by systemd's native `EnvironmentFile` reader — **never** `source` the env file in Bash (secrets containing `$`, quotes, spaces, `#`, `;`, `\`, or backticks can break parsing or trigger shell expansion). Note that `--pty` is intended for interactive SSH sessions; in non-interactive automation/CI without a TTY, replace `--pty` with `--pipe`.

```bash
sudo systemd-run --wait --pty --uid=idl --gid=idl \
  --property=EnvironmentFile=/etc/idl-furniture/backend.env \
  --property=WorkingDirectory=/srv/idl-furniture-decor/backend \
  /srv/idl-furniture-decor/backend/venv/bin/python manage.py check --deploy

sudo systemd-run --wait --pty --uid=idl --gid=idl \
  --property=EnvironmentFile=/etc/idl-furniture/backend.env \
  --property=WorkingDirectory=/srv/idl-furniture-decor/backend \
  /srv/idl-furniture-decor/backend/venv/bin/python manage.py collectstatic --noinput

sudo chmod -R a+rX /srv/idl-furniture-decor/backend/staticfiles
```

*(Apply pending database migrations only after taking and verifying a backup — see Section 14.)*

---

## 10. Frontend Production Build

`frontend/vite.config.js` enforces that `VITE_API_BASE_URL` is a valid **HTTPS** URL during production builds (HTTP builds fail intentionally). `frontend/src/services/api.js` expects the URL to end with `/api`.

Build as the `idl` service user (using a dedicated `idl`-owned npm cache outside the repository and `/tmp`) into a timestamped release directory, then atomically repoint the `frontend/dist` symlink so previous releases remain intact and are never nested or blindly deleted:

```bash
sudo mkdir -p /var/cache/idl-furniture-npm
sudo chown idl:idl /var/cache/idl-furniture-npm
sudo chmod 700 /var/cache/idl-furniture-npm

RELEASE_ID="$(date -u +%Y%m%d_%H%M%S)"
RELEASE_DIR="/srv/idl-furniture-decor/frontend/releases/${RELEASE_ID}"
sudo -u idl mkdir -p "$RELEASE_DIR"

# Build directly into the new release directory (--outDir) so Vite never
# modifies the live frontend/dist symlink target or a prior release.
sudo -u idl env HOME=/srv/idl-furniture-decor npm_config_cache=/var/cache/idl-furniture-npm \
  sh -c "cd /srv/idl-furniture-decor/frontend && npm ci && VITE_API_BASE_URL='https://<DOMAIN>/api' VITE_GOOGLE_CLIENT_ID='<GOOGLE_WEB_CLIENT_ID>' npm run build -- --outDir '$RELEASE_DIR'"

sudo chmod -R a+rX "$RELEASE_DIR"
```

> **First deploy only (real directory → symlink conversion):** If `/srv/idl-furniture-decor/frontend/dist` already exists as a real directory (not yet a symlink), `mv -Tf` will safely refuse to overwrite it (`Is a directory`). Move the existing directory into `releases/` first — never delete or overwrite a known-good release:
>
> ```bash
> sudo -u idl mv /srv/idl-furniture-decor/frontend/dist /srv/idl-furniture-decor/frontend/releases/initial_backup
> ```

Once `frontend/dist` is either absent or already a symlink, perform the atomic swap:

```bash
sudo -u idl ln -sfn "$RELEASE_DIR" /srv/idl-furniture-decor/frontend/dist.next
sudo -u idl mv -Tf /srv/idl-furniture-decor/frontend/dist.next /srv/idl-furniture-decor/frontend/dist
```

If building off-box, upload the built bundle directly into a new timestamped `/srv/idl-furniture-decor/frontend/releases/<RELEASE_ID>/` folder (owned by `idl:idl`, readable via `a+rX`) and perform the same atomic symlink swap. Keep the previous known-good release directory until post-deploy verification succeeds.

---

## 11. Razorpay Test Mode Configuration & Webhook Registration

- Confirm `RAZORPAY_MODE=test` and `RAZORPAY_KEY_ID` starts with `rzp_test_`. **Do not switch to Live Mode in this phase.**
- In the **Razorpay Dashboard (Test Mode) → Webhooks**, register:
  - **Webhook URL:** `https://<DOMAIN>/api/payments/razorpay/webhook/`
  - **Secret:** exact same value stored in `RAZORPAY_WEBHOOK_SECRET`
  - **Events:** `payment.captured`, `payment.failed`, `refund.processed`, `refund.failed`
- The Nginx config preserves the exact raw request body, caps webhook size at `1m` (matching the app's `1_048_576`-byte check), sets `proxy_read_timeout 30s`, and forwards `X-Razorpay-Signature` and `X-Razorpay-Event-Id`.

---

## 12. Google OAuth Production Configuration

- In **Google Cloud Console → APIs & Services → Credentials → OAuth 2.0 Web Client**:
  - Add `https://<DOMAIN>` under **Authorized JavaScript origins**.
- Confirm backend `GOOGLE_OAUTH_CLIENT_ID` and frontend build-time `VITE_GOOGLE_CLIENT_ID` match the exact same client ID.

---

## 13. Health Endpoint & Smoke Tests

```bash
# Local HTTP loopback probe (allowed by SECURE_REDIRECT_EXEMPT for /api/health/ only)
curl -fsS http://127.0.0.1:8000/api/health/

# Public HTTPS health check
curl -fsS https://<DOMAIN>/api/health/

# Verify HTTP redirects to HTTPS
curl -sI http://<DOMAIN>/api/health/ | head -n 5

# Verify React SPA deep link returns index.html (200)
curl -sI https://<DOMAIN>/products | head -n 5

# Verify Django admin static assets load (not 404)
curl -sI https://<DOMAIN>/static/admin/css/base.css | head -n 5

# Verify /media/ is blocked (404)
curl -sI https://<DOMAIN>/media/test.jpg | head -n 5

# Service health & recent logs
sudo systemctl status idl-backend nginx postgresql redis-server --no-pager
sudo journalctl -u idl-backend -n 100 --no-pager
```

Also perform manual end-to-end smoke checks:
1. Customer email OTP registration/login and password reset email delivery.
2. Google Sign-In button renders and completes login on `https://<DOMAIN>`.
3. Admin login, `/admin/` CSS rendering, and Cloudinary upload (store logo / profile image / product image).
4. Checkout intent + Razorpay **Test Mode** payment + webhook delivery reflected in Django/Admin.

---

## 14. Database Backup Verification & Rollback Precautions

**Always create and verify a PostgreSQL custom-format backup before running migrations.** Because `/var/backups/idl-furniture` is `root:idl` mode `750` (group `idl` is read/traverse only), invoke `pg_dump` with `sudo` and `umask 077`, then set backup permissions to `root:idl` mode `640` and verify with `sudo`:

```bash
BACKUP="/var/backups/idl-furniture/<DB_NAME>_pre_deploy_$(date -u +%Y%m%d_%H%M%S).dump"
sudo sh -c 'umask 077 && exec pg_dump -Fc -h 127.0.0.1 -U "$1" -d "$2" -f "$3"' _ "<DB_USER>" "<DB_NAME>" "$BACKUP"
sudo chown root:idl "$BACKUP"
sudo chmod 640 "$BACKUP"
sudo pg_restore --list "$BACKUP" | head -n 20
sudo sha256sum "$BACKUP"
```

*PostgreSQL authentication:* TCP connections to `127.0.0.1` may prompt interactively for `<DB_USER>`'s password. Because `pg_dump` and the restore-drill `pg_restore` run as `root` via `sudo`, store non-interactive credentials in **`/root/.pgpass`** (`root:root`, mode **`0600`** — `libpq` ignores files with group/other permissions), containing `127.0.0.1:5432:<DB_NAME>:<DB_USER>:<PASSWORD>` (plus a matching entry for `<TEMP_DB>`, or `*` for the database field). Escape literal `:` or `\` in passwords as `\:` / `\\`. Note that `sudo` ignores `/home/<user>/.pgpass` and strips caller-side `PGPASSFILE` under default `env_reset`; if using a custom path instead of `/root/.pgpass`, keep it `root:root` mode `0600` and pass it inside `sudo` (e.g., `sudo env PGPASSFILE=/etc/idl-furniture/pgpass ...`). Never pass database passwords on the command line or store them in Git-tracked files.

Then run migrations via `systemd-run` (avoiding Bash `source` on `/etc/idl-furniture/backend.env`; use `--pipe` instead of `--pty` for non-interactive automation):

```bash
sudo systemd-run --wait --pty --uid=idl --gid=idl \
  --property=EnvironmentFile=/etc/idl-furniture/backend.env \
  --property=WorkingDirectory=/srv/idl-furniture-decor/backend \
  /srv/idl-furniture-decor/backend/venv/bin/python manage.py migrate --plan

sudo systemd-run --wait --pty --uid=idl --gid=idl \
  --property=EnvironmentFile=/etc/idl-furniture/backend.env \
  --property=WorkingDirectory=/srv/idl-furniture-decor/backend \
  /srv/idl-furniture-decor/backend/venv/bin/python manage.py migrate
```

**Database rollback precautions:**
- Prefer forward-compatible migrations. Do **not** restore a backup unless a migration caused unrecoverable data/schema failure, because restoring overwrites all writes made after the backup timestamp.
- Test restore procedures periodically into a **separate temporary database** (`<TEMP_DB>`), never blindly over the live database:
  ```bash
  sudo pg_restore --clean --if-exists --no-owner --no-privileges \
    -h 127.0.0.1 -U "<DB_USER>" -d "<TEMP_DB>" "$BACKUP"
  ```

---

## 15. Application & Frontend Rollback Procedure

1. **Rollback frontend bundle (atomic symlink repoint to a known-good release):**
   ```bash
   ls -la /srv/idl-furniture-decor/frontend/releases
   PREV_RELEASE="/srv/idl-furniture-decor/frontend/releases/<PREVIOUS_RELEASE_ID>"
   sudo -u idl ln -sfn "$PREV_RELEASE" /srv/idl-furniture-decor/frontend/dist.next
   sudo -u idl mv -Tf /srv/idl-furniture-decor/frontend/dist.next /srv/idl-furniture-decor/frontend/dist
   ```
   *(This preserves both the failed and previous release directories; never delete the only known-good release.)*
2. **Rollback backend code:**
   ```bash
   sudo -u idl git -C /srv/idl-furniture-decor checkout <PREVIOUS_RELEASE_REF>
   sudo -u idl /srv/idl-furniture-decor/backend/venv/bin/pip install -r /srv/idl-furniture-decor/backend/requirements.txt
   sudo systemd-run --wait --pty --uid=idl --gid=idl \
     --property=EnvironmentFile=/etc/idl-furniture/backend.env \
     --property=WorkingDirectory=/srv/idl-furniture-decor/backend \
     /srv/idl-furniture-decor/backend/venv/bin/python manage.py collectstatic --noinput
   sudo systemctl restart idl-backend
   ```
3. **Reload Nginx (only if Nginx config changed; revert config file first):**
   ```bash
   sudo nginx -t && sudo systemctl reload nginx
   ```
4. **Re-verify:**
   ```bash
   curl -fsS https://<DOMAIN>/api/health/
   sudo journalctl -u idl-backend -n 50 --no-pager
   ```

---

## Validation Limits on Windows Development Host

When authored locally on Windows, `deploy/gunicorn/gunicorn.conf.py` can be syntax-checked with `python -m py_compile`. The following validations **must be executed on Ubuntu 24.04** before cutover:

- `sudo nginx -t` (Nginx directives, SSL syntax, location precedence)
- `sudo systemd-analyze verify /etc/systemd/system/idl-backend.service`
- `pip install -r backend/requirements.txt` on Linux (including `psycopg2-binary` and `gunicorn==23.0.0`)
- Live `curl` probes for redirects, headers, upload limits, webhook raw body, SPA fallback, and `/static/` assets
