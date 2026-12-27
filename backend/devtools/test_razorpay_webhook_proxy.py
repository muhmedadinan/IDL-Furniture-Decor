import http.client
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from socket import create_connection

from devtools import razorpay_webhook_proxy as proxy


class RecordingUpstreamHandler(BaseHTTPRequestHandler):
    records = []

    def log_message(self, format_string, *args):
        return

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        type(self).records.append((self.path, body, dict(self.headers.items())))
        response_body = b'{"success":true,"status":"processed"}'
        self.send_response(202)
        self.send_header("Content-Type", "application/json")
        self.send_header("Set-Cookie", "must-not-be-forwarded=yes")
        self.send_header("X-Internal-Header", "must-not-be-forwarded")
        self.send_header("Content-Length", str(len(response_body)))
        self.end_headers()
        self.wfile.write(response_body)


class RazorpayWebhookProxyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        RecordingUpstreamHandler.records = []
        cls.upstream = HTTPServer(("127.0.0.1", 0), RecordingUpstreamHandler)
        cls.upstream_thread = threading.Thread(target=cls.upstream.serve_forever, daemon=True)
        cls.upstream_thread.start()
        cls.original_upstream_host = proxy.UPSTREAM_HOST
        cls.original_upstream_port = proxy.UPSTREAM_PORT
        proxy.UPSTREAM_HOST = "127.0.0.1"
        proxy.UPSTREAM_PORT = cls.upstream.server_address[1]
        cls.proxy_server = proxy.LocalWebhookProxyServer(port=0)
        cls.proxy_thread = threading.Thread(target=cls.proxy_server.serve_forever, daemon=True)
        cls.proxy_thread.start()
        cls.proxy_address = cls.proxy_server.server_address

    @classmethod
    def tearDownClass(cls):
        cls.proxy_server.shutdown()
        cls.proxy_server.server_close()
        cls.proxy_thread.join(timeout=2)
        cls.upstream.shutdown()
        cls.upstream.server_close()
        cls.upstream_thread.join(timeout=2)
        proxy.UPSTREAM_HOST = cls.original_upstream_host
        proxy.UPSTREAM_PORT = cls.original_upstream_port

    def setUp(self):
        RecordingUpstreamHandler.records.clear()

    def _request(self, method, path, *, body=b"", headers=None):
        connection = http.client.HTTPConnection(*self.proxy_address, timeout=2)
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        result = response.status, dict(response.getheaders()), response.read()
        connection.close()
        return result

    def _raw_request(self, header_lines, body=b""):
        request = (
            f"POST {proxy.WEBHOOK_PATH} HTTP/1.1\r\n"
            "Host: 127.0.0.1\r\n"
            f"{header_lines}\r\n\r\n"
        ).encode("ascii") + body
        with create_connection(self.proxy_address, timeout=2) as client:
            client.sendall(request)
            response = bytearray()
            while True:
                chunk = client.recv(4096)
                if not chunk:
                    break
                response.extend(chunk)
        return bytes(response).split(b" ", maxsplit=2)[1]

    def _valid_headers(self, **overrides):
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "X-Razorpay-Signature": "a" * 64,
            "X-Razorpay-Event-Id": "evt-local-test-1",
        }
        headers.update(overrides)
        return headers

    def test_proxy_listener_is_bound_to_loopback_only(self):
        self.assertEqual(self.proxy_address[0], "127.0.0.1")
        self.assertEqual(proxy.LISTEN_HOST, "127.0.0.1")
        self.assertEqual(proxy.LISTEN_PORT, 8765)
        self.assertGreater(proxy.CONNECTION_TIMEOUT_SECONDS, 0)
        self.assertGreater(proxy.UPSTREAM_CONNECT_TIMEOUT_SECONDS, 0)
        self.assertGreater(proxy.UPSTREAM_RESPONSE_TIMEOUT_SECONDS, 0)

    def test_allowed_post_forwards_exact_body_and_only_required_request_headers(self):
        raw_body = b'{ "event" : "payment.captured", "value" : "\xe2\x82\xac" }'
        status, response_headers, response_body = self._request(
            "POST",
            proxy.WEBHOOK_PATH,
            body=raw_body,
            headers=self._valid_headers(
                Authorization="Bearer must-not-be-forwarded",
                Cookie="session=must-not-be-forwarded",
                **{"X-Ignored-Header": "must-not-be-forwarded"},
            ),
        )

        self.assertEqual(status, 202)
        self.assertEqual(response_body, b'{"success":true,"status":"processed"}')
        self.assertEqual(response_headers.get("Connection"), "close")
        self.assertNotIn("Set-Cookie", response_headers)
        self.assertNotIn("X-Internal-Header", response_headers)
        self.assertEqual(len(RecordingUpstreamHandler.records), 1)
        path, forwarded_body, forwarded_headers = RecordingUpstreamHandler.records[0]
        self.assertEqual(path, proxy.WEBHOOK_PATH)
        self.assertEqual(forwarded_body, raw_body)
        self.assertEqual(forwarded_headers.get("Content-Type"), "application/json; charset=utf-8")
        self.assertEqual(forwarded_headers.get("Content-Length"), str(len(raw_body)))
        self.assertEqual(forwarded_headers.get("X-Razorpay-Signature"), "a" * 64)
        self.assertEqual(forwarded_headers.get("X-Razorpay-Event-Id"), "evt-local-test-1")
        self.assertNotIn("Authorization", forwarded_headers)
        self.assertNotIn("Cookie", forwarded_headers)
        self.assertNotIn("X-Ignored-Header", forwarded_headers)

    def test_non_webhook_paths_and_query_strings_are_rejected(self):
        for path in ("/", "/api/payments/razorpay/webhook", f"{proxy.WEBHOOK_PATH}?x=1", f"http://example.test{proxy.WEBHOOK_PATH}"):
            with self.subTest(path=path):
                status, _, _ = self._request(
                    "POST", path, body=b"{}", headers=self._valid_headers(),
                )
                self.assertEqual(status, 404)
        self.assertEqual(RecordingUpstreamHandler.records, [])

    def test_rejected_path_with_body_closes_connection_cleanly(self):
        status, headers, body = self._request(
            "POST", "/", body=b'{"ignored":true}', headers=self._valid_headers(),
        )
        self.assertEqual(status, 404)
        self.assertEqual(headers.get("Connection"), "close")
        self.assertEqual(body, b'{"success":false,"message":"Not found."}')
        self.assertEqual(RecordingUpstreamHandler.records, [])

    def test_unsupported_methods_are_rejected_without_forwarding(self):
        for method in ("GET", "HEAD", "PUT", "PATCH", "DELETE", "OPTIONS"):
            with self.subTest(method=method):
                status, headers, _ = self._request(method, proxy.WEBHOOK_PATH)
                self.assertEqual(status, 405)
                self.assertEqual(headers.get("Allow"), "POST")
        self.assertEqual(RecordingUpstreamHandler.records, [])

    def test_required_headers_and_json_content_type_are_validated(self):
        cases = (
            (self._valid_headers(**{"X-Razorpay-Signature": ""}), 400),
            (self._valid_headers(**{"X-Razorpay-Event-Id": ""}), 400),
            ({"Content-Type": "application/json", "X-Razorpay-Event-Id": "evt-1"}, 400),
            ({"Content-Type": "application/json", "X-Razorpay-Signature": "sig"}, 400),
            (self._valid_headers(**{"Content-Type": "text/plain"}), 415),
        )
        for headers, expected_status in cases:
            with self.subTest(headers=headers):
                status, _, _ = self._request(
                    "POST", proxy.WEBHOOK_PATH, body=b"{}", headers=headers,
                )
                self.assertEqual(status, expected_status)
        self.assertEqual(RecordingUpstreamHandler.records, [])

    def test_missing_malformed_negative_and_oversized_content_lengths_are_rejected(self):
        cases = (
            ("Content-Type: application/json\r\nX-Razorpay-Signature: sig\r\nX-Razorpay-Event-Id: evt-1", b"", b"411"),
            ("Content-Length: invalid\r\nContent-Type: application/json\r\nX-Razorpay-Signature: sig\r\nX-Razorpay-Event-Id: evt-1", b"", b"400"),
            ("Content-Length: -1\r\nContent-Type: application/json\r\nX-Razorpay-Signature: sig\r\nX-Razorpay-Event-Id: evt-1", b"", b"400"),
            ("Content-Length: 1\r\nContent-Length: 1\r\nContent-Type: application/json\r\nX-Razorpay-Signature: sig\r\nX-Razorpay-Event-Id: evt-1", b"", b"400"),
            (f"Content-Length: {proxy.MAX_REQUEST_BODY_BYTES + 1}\r\nContent-Type: application/json\r\nX-Razorpay-Signature: sig\r\nX-Razorpay-Event-Id: evt-1", b"", b"413"),
        )
        for header_lines, body, expected_status in cases:
            with self.subTest(header_lines=header_lines):
                self.assertEqual(self._raw_request(header_lines, body), expected_status)
        self.assertEqual(RecordingUpstreamHandler.records, [])

    def test_transfer_encoding_is_rejected_before_forwarding(self):
        headers = (
            "Transfer-Encoding: chunked\r\n"
            "Content-Type: application/json\r\n"
            "X-Razorpay-Signature: sig\r\n"
            "X-Razorpay-Event-Id: evt-1"
        )
        self.assertEqual(self._raw_request(headers, b"2\r\n{}\r\n0\r\n\r\n"), b"400")
        self.assertEqual(RecordingUpstreamHandler.records, [])

    def test_upstream_errors_are_generic_and_do_not_leak_exception_text(self):
        original_port = proxy.UPSTREAM_PORT
        proxy.UPSTREAM_PORT = 0
        try:
            status, _, body = self._request(
                "POST", proxy.WEBHOOK_PATH, body=b"{}", headers=self._valid_headers(),
            )
        finally:
            proxy.UPSTREAM_PORT = original_port
        self.assertEqual(status, 502)
        self.assertEqual(body, b'{"success":false,"message":"Webhook service unavailable."}')
        self.assertNotIn(b"ConnectionRefused", body)


if __name__ == "__main__":
    unittest.main()
