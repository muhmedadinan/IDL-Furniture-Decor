"""Gunicorn production configuration for IDL Furniture & Decor.

Usage (from /srv/idl-furniture-decor/backend):
    venv/bin/gunicorn -c /srv/idl-furniture-decor/deploy/gunicorn/gunicorn.conf.py

Notes:
- Worker and thread defaults (2 x 4 gthread) are conservative starting values.
  Review and tune GUNICORN_WORKERS and GUNICORN_THREADS after selecting the
  final EC2 instance size (vCPU and RAM).
- timeout = 120 seconds is PROVISIONAL and is NOT a hard total request deadline
  for slow trickle uploads or worst-case sequential multi-image Cloudinary
  uploads (up to 8 images x [15s exists + 30s upload] = 360s, or 465s with
  rollback deletes). See deploy/README.md and deploy/nginx/idl-furniture-decor.conf.
- This deployment binds to loopback TCP (127.0.0.1:8000) behind a single
  trusted TLS-terminating Nginx reverse proxy.
"""

import os


def _env_int(name: str, default: int, minimum: int = 1) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw.strip())
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer, got {raw!r}.") from exc
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}, got {value}.")
    return value


# Django WSGI entrypoint.
wsgi_app = "config.wsgi:application"

# Loopback TCP only; Nginx terminates TLS and proxies to this address.
bind = "127.0.0.1:8000"

# Concurrency model (review after selecting final EC2 instance size).
worker_class = "gthread"
workers = _env_int("GUNICORN_WORKERS", 2)
threads = _env_int("GUNICORN_THREADS", 4)

# Provisional worker timeout; must remain below Nginx proxy_read_timeout (135s)
# on scoped product upload routes. Not a hard wall-clock deadline.
timeout = 120
graceful_timeout = 30
keepalive = 5

# Recycle workers periodically to limit long-lived memory growth.
max_requests = 1000
max_requests_jitter = 100

# Stream access, error, and application output to stdout/stderr for journald.
accesslog = "-"
errorlog = "-"
capture_output = True
loglevel = os.getenv("GUNICORN_LOG_LEVEL", "info").strip().lower()
