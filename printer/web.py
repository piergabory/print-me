"""Private HTTP server, intended to be used behind a TLS reverse proxy."""

import ipaddress
import json
import re
import socket
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import config, geo, preview, raster, submission
from .errors import Problem
from .state import PrintState

ASSETS = {
    "/": (config.ROOT / "static/index.html", "text/html; charset=utf-8"),
    "/style.css": (config.ROOT / "static/style.css", "text/css; charset=utf-8"),
    "/app.js": (
        config.ROOT / "static/app.js",
        "text/javascript; charset=utf-8",
    ),
    "/preview.css": (
        config.ROOT / "static/preview.css",
        "text/css; charset=utf-8",
    ),
    "/fonts/IoskeleyMono-Regular.woff2": (
        config.ROOT / "static/fonts/IoskeleyMono-Regular.woff2",
        "font/woff2",
    ),
    "/fonts/IoskeleyMono-Bold.woff2": (
        config.ROOT / "static/fonts/IoskeleyMono-Bold.woff2",
        "font/woff2",
    ),
    "/fonts/IoskeleyMono-Italic.woff2": (
        config.ROOT / "static/fonts/IoskeleyMono-Italic.woff2",
        "font/woff2",
    ),
}
POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self'; "
    "connect-src 'self'; img-src 'self' blob:; font-src 'self'; "
    "base-uri 'none'; "
    "form-action 'self'; frame-ancestors 'none'"
)
STATE = PrintState()
PRINT_LOCK = threading.Lock()
PRINTER_FAULTED = False


def client_ip(handler):
    peer = str(ipaddress.ip_address(handler.client_address[0]))
    if not config.PROXY or peer != config.PROXY:
        return peer
    # The proxy must overwrite the header; a forwarded chain is not accepted.
    try:
        return str(ipaddress.ip_address(handler.headers.get("X-Real-IP", "")))
    except ValueError:
        raise Problem(400, "Missing or invalid client address.") from None


def validated_length(handler):
    if handler.path not in ("/api/print", "/api/preview"):
        raise Problem(404, "Not found.")
    if handler.headers.get("Origin") != config.ORIGIN:
        raise Problem(403, "Invalid request origin.")
    content_type = handler.headers.get("Content-Type", "").lower()
    if content_type != "application/json" or handler.headers.get(
        "Transfer-Encoding"
    ):
        raise Problem(415, "Expected JSON with a content length.")
    lengths = handler.headers.get_all("Content-Length", [])
    if len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,10}", lengths[0]):
        raise Problem(400, "Invalid content length.")
    length = int(lengths[0])
    if length <= 0 or length > config.MAX_BODY:
        raise Problem(413, "Submission is too large.")
    return length


def read_body(handler, length):
    """Use an absolute deadline, not just an inactivity timeout."""
    deadline = time.monotonic() + 15
    chunks = []
    while length:
        timeout = deadline - time.monotonic()
        if timeout <= 0:
            raise Problem(408, "Upload timed out.")
        handler.connection.settimeout(min(10, timeout))
        chunk = handler.rfile.read1(min(65536, length))
        if not chunk:
            raise Problem(400, "Incomplete submission.")
        chunks.append(chunk)
        length -= len(chunk)
    return b"".join(chunks)


def decode_json(raw):
    try:
        return json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeError, RecursionError):
        raise Problem(400, "Invalid JSON.") from None


def write_receipt(canvas, digest, ip):
    global PRINTER_FAULTED
    try:
        commands = raster.raster_commands(canvas)
        with raster.printer_device() as fd:
            STATE.reserve(ip, digest, time.monotonic())
            raster.write_printer(fd, commands)
    except raster.PrinterBusy:
        raise Problem(503, "Printer is busy. Please try again.") from None
    except (OSError, ValueError):
        # A partial receipt or cut leaves printer state unknown: fail closed.
        PRINTER_FAULTED = True
        raise Problem(
            503, "Printer error. Message will not be retried."
        ) from None


def receipt_for(data, ip, timestamp):
    text, image, digest = submission.parse_submission(data)
    location = geo.location_for(ip)
    metadata = raster.metadata_values(location, timestamp)
    canvas = raster.render(text, image, metadata)
    return canvas, digest, metadata


def preview_submission(handler, length, ip):
    data = decode_json(read_body(handler, length))
    timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    canvas, digest, metadata = receipt_for(data, ip, timestamp)
    result = {
        "image": preview.encoded_image(canvas),
        "metadata": metadata,
        "token": preview.token_for(digest, canvas, timestamp),
    }
    return json.dumps(result).encode()


def preview_timestamp(token):
    pattern = (
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:"
        r"[0-9]{2}:[0-9]{2}\+00:00\|[0-9a-f]{64}"
    )
    if not isinstance(token, str) or not re.fullmatch(pattern, token):
        raise Problem(400, "Please preview your message first.")
    return token.split("|", 1)[0]


def print_submission(handler, length, ip):
    if config.PRINT_ENABLED != "1":
        raise Problem(503, "Printing is disabled.")
    if PRINTER_FAULTED:
        raise Problem(503, "Printer needs operator attention.")
    data = decode_json(read_body(handler, length))
    if not isinstance(data, dict) or set(data) != {"text", "image", "preview"}:
        raise Problem(400, "Please preview your message first.")
    token = data.pop("preview")
    timestamp = preview_timestamp(token)
    canvas, digest, _ = receipt_for(data, ip, timestamp)
    if not preview.matches(token, digest, canvas, timestamp):
        raise Problem(409, "Preview changed. Please preview again.")
    write_receipt(canvas, digest, ip)
    return b'{"ok":true}'


def handle_submission(handler):
    length = validated_length(handler)
    ip = client_ip(handler)
    if handler.path == "/api/print":
        with STATE.lock:
            STATE.check_rate(ip, time.monotonic())
    # At most one request may buffer, decode or print at a time.
    if not PRINT_LOCK.acquire(blocking=False):
        raise Problem(503, "Printer is busy. Please try again.")
    try:
        if handler.path == "/api/preview":
            return preview_submission(handler, length, ip)
        return print_submission(handler, length, ip)
    finally:
        PRINT_LOCK.release()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def log_message(self, *args):
        pass  # No IPs, messages, query strings, or access logs.

    def respond(self, status, body, content_type=None, extra=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type or "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", POLICY)
        self.send_header("Connection", "close")
        if extra:
            for key, value in extra.items():
                self.send_header(key, str(value))
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def do_GET(self):
        item = ASSETS.get(self.path)
        if item is None:
            return self.respond(404, b'{"error":"Not found."}')
        self.respond(200, item[0].read_bytes(), item[1])

    def do_POST(self):
        try:
            self.respond(200, handle_submission(self))
        except Problem as error:
            self.respond_problem(error)
        except (
            BrokenPipeError,
            ConnectionResetError,
            TimeoutError,
            socket.timeout,
        ):
            self.close_connection = True

    def respond_problem(self, error):
        headers = None
        if error.retry is not None:
            headers = {"Retry-After": error.retry}
        body = json.dumps({"error": error.message}).encode()
        self.respond(error.status, body, extra=headers)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 32
    slots = threading.BoundedSemaphore(32)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        pass  # Do not log request data or request-related tracebacks.
