"""Temporary localhost-only forwarding proxy for Razorpay webhook testing."""

from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
from socket import timeout as SocketTimeout


LISTEN_HOST = "127.0.0.1"
LISTEN_PORT = 8765
WEBHOOK_PATH = "/api/payments/razorpay/webhook/"
UPSTREAM_HOST = "127.0.0.1"
UPSTREAM_PORT = 8000
MAX_REQUEST_BODY_BYTES = 1_048_576
MAX_RESPONSE_BODY_BYTES = 1_048_576
CONNECTION_TIMEOUT_SECONDS = 10
UPSTREAM_CONNECT_TIMEOUT_SECONDS = 5
UPSTREAM_RESPONSE_TIMEOUT_SECONDS = 10

_SAFE_RESPONSE_HEADERS = {"allow", "cache-control", "content-type", "retry-after"}
_ERROR_MESSAGES = {
    400: "Invalid request.",
    404: "Not found.",
    405: "Method not allowed.",
    411: "Content length required.",
    413: "Request body too large.",
    415: "Unsupported media type.",
    417: "Expectation not supported.",
    502: "Webhook service unavailable.",
    504: "Webhook service timed out.",
}


class LocalWebhookProxyServer(HTTPServer):
    """Single-request-at-a-time server that can only bind to loopback."""

    allow_reuse_address = True

    def __init__(self, port=LISTEN_PORT):
        super().__init__((LISTEN_HOST, port), RazorpayWebhookProxyHandler)

    def get_request(self):
        request, client_address = super().get_request()
        request.settimeout(CONNECTION_TIMEOUT_SECONDS)
        return request, client_address

    def handle_error(self, request, client_address):
        # The default server handler prints tracebacks. Keep webhook traffic and
        # request-related details out of console logs.
        return


class RazorpayWebhookProxyHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "IDLWebhookProxy"
    sys_version = ""

    def version_string(self):
        return self.server_version

    def log_message(self, format_string, *args):
        # Never log request lines, bodies, or headers.
        return

    def log_error(self, format_string, *args):
        return

    def handle_expect_100(self):
        self.send_error(417)
        return False

    def _route_matches(self):
        return self.path == WEBHOOK_PATH

    def _discard_rejected_body(self):
        """Drain a safely framed, bounded body before closing a rejected request."""
        transfer_encodings = self.headers.get_all("Transfer-Encoding")
        if transfer_encodings:
            # Reject transfer encoding, but drain a standard bounded chunked
            # body so the rejection response is not followed by a TCP reset.
            if len(transfer_encodings) == 1 and transfer_encodings[0].strip().lower() == "chunked":
                self._discard_chunked_body()
            return

        content_lengths = self.headers.get_all("Content-Length")
        if content_lengths is None or len(content_lengths) != 1:
            return
        value = content_lengths[0]
        if not value.isascii() or not value.isdecimal():
            return
        try:
            length = int(value)
        except ValueError:
            return
        if 0 < length <= MAX_REQUEST_BODY_BYTES:
            try:
                self.rfile.read(length)
            except (OSError, SocketTimeout):
                pass

    def _discard_chunked_body(self):
        """Consume, but never forward, a bounded chunked body on rejected input."""
        consumed = 0
        try:
            while consumed <= MAX_REQUEST_BODY_BYTES:
                size_line = self.rfile.readline(8192)
                if not size_line.endswith(b"\r\n"):
                    return
                size_token = size_line[:-2].split(b";", maxsplit=1)[0]
                if not size_token or any(byte not in b"0123456789abcdefABCDEF" for byte in size_token):
                    return
                chunk_size = int(size_token, 16)
                if chunk_size > MAX_REQUEST_BODY_BYTES - consumed:
                    return
                if chunk_size == 0:
                    trailer_bytes = 0
                    while trailer_bytes <= 65_536:
                        trailer = self.rfile.readline(8192)
                        trailer_bytes += len(trailer)
                        if trailer == b"\r\n":
                            return
                        if not trailer.endswith(b"\r\n"):
                            return
                    return
                chunk = self.rfile.read(chunk_size + 2)
                if len(chunk) != chunk_size + 2 or not chunk.endswith(b"\r\n"):
                    return
                consumed += chunk_size
        except (OSError, SocketTimeout, ValueError):
            return

    def _respond(self, status, body, headers=None):
        self.close_connection = True
        self.send_response(status)
        self.send_header("Connection", "close")
        self.send_header("Content-Length", str(len(body)))
        for name, value in (headers or {}).items():
            if name.lower() in _SAFE_RESPONSE_HEADERS:
                self.send_header(name, value)
        if not any(name.lower() == "content-type" for name in (headers or {})):
            self.send_header("Content-Type", "application/json; charset=utf-8")
        self.end_headers()
        if self.command != "HEAD" and body:
            self.wfile.write(body)

    def send_error(self, code, message=None, explain=None):
        safe_message = _ERROR_MESSAGES.get(code, "Request rejected.")
        body = ('{"success":false,"message":"' + safe_message + '"}').encode("utf-8")
        self._respond(code, body)

    def _reject_method(self):
        self._discard_rejected_body()
        if not self._route_matches():
            self.send_error(404)
            return
        body = b'{"success":false,"message":"Method not allowed."}'
        self._respond(405, body, {"Allow": "POST"})

    def do_GET(self):
        self._reject_method()

    def do_HEAD(self):
        self._reject_method()

    def do_PUT(self):
        self._reject_method()

    def do_PATCH(self):
        self._reject_method()

    def do_DELETE(self):
        self._reject_method()

    def do_OPTIONS(self):
        self._reject_method()

    def do_TRACE(self):
        self._reject_method()

    def do_CONNECT(self):
        self._reject_method()

    def do_POST(self):
        if not self._route_matches():
            self._discard_rejected_body()
            self.send_error(404)
            return

        if self.headers.get_all("Transfer-Encoding"):
            self._discard_rejected_body()
            self.send_error(400)
            return

        content_lengths = self.headers.get_all("Content-Length")
        if content_lengths is None:
            self.send_error(411)
            return
        if len(content_lengths) != 1:
            self.send_error(400)
            return
        content_length_text = content_lengths[0]
        if not content_length_text.isascii() or not content_length_text.isdecimal():
            self.send_error(400)
            return
        try:
            content_length = int(content_length_text)
        except ValueError:
            self.send_error(400)
            return
        if content_length > MAX_REQUEST_BODY_BYTES:
            self.send_error(413)
            return

        try:
            raw_body = self.rfile.read(content_length)
        except (OSError, SocketTimeout):
            self.send_error(400)
            return
        if len(raw_body) != content_length:
            self.send_error(400)
            return

        content_types = self.headers.get_all("Content-Type")
        if (
            content_types is None
            or len(content_types) != 1
            or content_types[0].split(";", maxsplit=1)[0].strip().lower() != "application/json"
        ):
            self.send_error(415)
            return

        signature_values = self.headers.get_all("X-Razorpay-Signature")
        event_id_values = self.headers.get_all("X-Razorpay-Event-Id")
        if (
            signature_values is None
            or len(signature_values) != 1
            or not signature_values[0].strip()
            or event_id_values is None
            or len(event_id_values) != 1
            or not event_id_values[0].strip()
        ):
            self.send_error(400)
            return

        self._forward(raw_body, content_types[0], signature_values[0], event_id_values[0])

    def _forward(self, raw_body, content_type, signature, event_id):
        connection = HTTPConnection(
            UPSTREAM_HOST,
            UPSTREAM_PORT,
            timeout=UPSTREAM_CONNECT_TIMEOUT_SECONDS,
        )
        try:
            connection.request(
                "POST",
                WEBHOOK_PATH,
                body=raw_body,
                headers={
                    "Content-Type": content_type,
                    "Content-Length": str(len(raw_body)),
                    "X-Razorpay-Signature": signature,
                    "X-Razorpay-Event-Id": event_id,
                    "Connection": "close",
                },
            )
            if connection.sock is not None:
                connection.sock.settimeout(UPSTREAM_RESPONSE_TIMEOUT_SECONDS)
            response = connection.getresponse()
            response_body = response.read(MAX_RESPONSE_BODY_BYTES + 1)
            if len(response_body) > MAX_RESPONSE_BODY_BYTES:
                self.send_error(502)
                return
            safe_headers = {
                name: value for name, value in response.getheaders()
                if name.lower() in _SAFE_RESPONSE_HEADERS
            }
            self._respond(response.status, response_body, safe_headers)
        except (SocketTimeout, TimeoutError):
            self.send_error(504)
        except Exception:
            # Do not reveal local host details, exception text, or headers.
            self.send_error(502)
        finally:
            connection.close()


def create_server():
    """Create the proxy on its fixed localhost address and port."""
    return LocalWebhookProxyServer()


def main():
    server = create_server()
    print(f"Razorpay webhook proxy listening on http://{LISTEN_HOST}:{LISTEN_PORT}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
