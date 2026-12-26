"""Minimal Razorpay Test Mode API client using Python's standard library."""

import base64
import json
from dataclasses import dataclass
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from django.conf import settings

API_BASE = 'https://api.razorpay.com/v1'
REQUEST_TIMEOUT_SECONDS = 12


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class RazorpayConfigurationError(Exception):
    pass


class RazorpayTransportError(Exception):
    pass


class RazorpayAPIError(Exception):
    def __init__(self, status_code):
        self.status_code = status_code
        super().__init__('provider_request_failed')


@dataclass(frozen=True)
class RazorpayConfig:
    key_id: str
    key_secret: str
    webhook_secret: str


def get_razorpay_config(*, webhook=False):
    mode = getattr(settings, 'RAZORPAY_MODE', '').strip().lower()
    key_id = getattr(settings, 'RAZORPAY_KEY_ID', '').strip()
    key_secret = getattr(settings, 'RAZORPAY_KEY_SECRET', '').strip()
    webhook_secret = getattr(settings, 'RAZORPAY_WEBHOOK_SECRET', '').strip()
    if mode != 'test' or not key_id.startswith('rzp_test_') or not key_secret:
        raise RazorpayConfigurationError
    if webhook and not webhook_secret:
        raise RazorpayConfigurationError
    return RazorpayConfig(key_id, key_secret, webhook_secret)


class RazorpayClient:
    def __init__(self, config=None):
        self.config = config or get_razorpay_config()

    def request(self, method, path, *, body=None, extra_headers=None):
        content = None if body is None else json.dumps(
            body, sort_keys=True, separators=(',', ':'),
        ).encode('utf-8')
        token = base64.b64encode(
            f'{self.config.key_id}:{self.config.key_secret}'.encode('utf-8'),
        ).decode('ascii')
        headers = {'Accept': 'application/json', 'Authorization': f'Basic {token}'}
        if content is not None:
            headers['Content-Type'] = 'application/json'
        headers.update(extra_headers or {})
        req = Request(f'{API_BASE}{path}', data=content, headers=headers, method=method)
        try:
            with build_opener(_NoRedirect()).open(req, timeout=REQUEST_TIMEOUT_SECONDS) as response:
                raw = response.read(1_048_577)
            if len(raw) > 1_048_576:
                raise RazorpayTransportError
            result = json.loads(raw.decode('utf-8'))
            if not isinstance(result, dict):
                raise RazorpayTransportError
            return result
        except HTTPError as exc:
            raise RazorpayAPIError(exc.code) from None
        except (URLError, TimeoutError, OSError, UnicodeDecodeError, json.JSONDecodeError):
            raise RazorpayTransportError from None

    def create_order(self, amount_paise, currency, receipt):
        return self.request('POST', '/orders', body={
            'amount': amount_paise,
            'currency': currency,
            'receipt': receipt,
            'partial_payment': False,
        })

    def find_order_by_receipt(self, receipt):
        query = urlencode({'receipt': receipt, 'count': 100})
        return self.request('GET', f'/orders?{query}')

    def fetch_payment(self, payment_id):
        return self.request('GET', f'/payments/{quote(payment_id, safe="")}')

    def create_refund(self, payment_id, amount_paise, receipt, idempotency_key):
        return self.request(
            'POST', f'/payments/{quote(payment_id, safe="")}/refund',
            body={'amount': amount_paise, 'receipt': receipt},
            extra_headers={'X-Refund-Idempotency': idempotency_key},
        )

    def fetch_refund(self, refund_id):
        return self.request('GET', f'/refunds/{quote(refund_id, safe="")}')
