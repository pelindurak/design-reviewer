"""HTTP service the ASI:One agent calls to export a chat.

POST /export          JSON in, download links out (needs the shared key)
GET  /d/<token>/<file> the PDF or zip, until it expires
GET  /health          liveness check

Run:  EXPORT_API_KEY=... PUBLIC_BASE_URL=... python server.py
"""
import hmac
import json
import re
import sys
import threading
import time
from collections import OrderedDict, deque
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import config
import exporter
from store import FILES, Store


class RateLimiter:
    """Sliding one-hour window per key. In memory: it resets when the service restarts."""

    def __init__(self, max_keys: int = 5000, clock=time.monotonic):
        self.calls: "OrderedDict[str, deque[float]]" = OrderedDict()
        self.max_keys = max_keys
        self.clock = clock
        self.lock = threading.Lock()

    def allow(self, key: str, limit: int) -> bool:
        with self.lock:
            now = self.clock()
            calls = self.calls.pop(key, None) or deque()
            while calls and now - calls[0] > 3600:
                calls.popleft()
            allowed = len(calls) < limit
            if allowed:
                calls.append(now)
            self.calls[key] = calls
            while len(self.calls) > self.max_keys:
                self.calls.popitem(last=False)
            return allowed


def make_server(host, port, api_key, store: Store, base_url="", fetch=exporter.fetch_preview):
    """Build the server. fetch downloads a preview image (replaced in tests)."""
    if not api_key:
        raise ValueError("An API key is required")
    limiter = RateLimiter()
    slots = threading.BoundedSemaphore(config.MAX_CONCURRENT_EXPORTS)

    class Handler(BaseHTTPRequestHandler):
        server_version = "export"
        sys_version = ""
        timeout = config.SOCKET_TIMEOUT_SECONDS

        def log_message(self, *args):
            pass  # requests are logged below, without tokens or bodies

        def log(self, status: int, note: str = ""):
            path = re.sub(r"^/d/[^/]+", "/d/<token>", self.path.split("?")[0])
            print(f"{self.command} {path} {status} {note}".strip(), file=sys.stderr, flush=True)

        def send_json(self, status: int, payload: dict, headers: dict | None = None, note: str = ""):
            body = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)
            self.log(status, note)

        def authorized(self) -> bool:
            sent = self.headers.get("Authorization", "")
            return hmac.compare_digest(sent.encode(), f"Bearer {api_key}".encode())

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/health":
                return self.send_json(200, {"ok": True})
            match = re.fullmatch(r"/d/([^/]+)/([^/]+)", path)
            file_path = store.path(match.group(1), match.group(2)) if match else None
            if not file_path:
                return self.send_json(404, {"error": "Not found or expired"})
            with open(file_path, "rb") as handle:
                data = handle.read()
            name = match.group(2)
            self.send_response(200)
            self.send_header("Content-Type", FILES[name])
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Content-Disposition", f'attachment; filename="{name}"')
            self.send_header("Cache-Control", "private, no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Robots-Tag", "noindex")
            self.end_headers()
            self.wfile.write(data)
            self.log(200)

        def do_POST(self):
            if self.path.split("?")[0] != "/export":
                return self.send_json(404, {"error": "Not found"})
            if not self.authorized():
                return self.send_json(401, {"error": "Unauthorized"})
            if not limiter.allow("*", config.RATE_GLOBAL_PER_HOUR):
                return self.send_json(429, {"error": "Too many exports, try again later"}, {"Retry-After": "600"})
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                return self.send_json(411, {"error": "Content-Length is required"})
            if length <= 0 or length > config.MAX_REQUEST_BYTES:
                return self.send_json(413, {"error": f"The request must be under {config.MAX_REQUEST_BYTES} bytes"})
            if not slots.acquire(timeout=5):
                return self.send_json(503, {"error": "Busy, try again shortly"}, {"Retry-After": "10"})
            try:
                self.export(length)
            finally:
                slots.release()

        def export(self, length: int):
            try:
                try:
                    body = json.loads(self.rfile.read(length))
                except (ValueError, UnicodeDecodeError):
                    raise exporter.RequestError("The body is not valid JSON") from None
                request = exporter.parse_request(body)
                if request.client_id and not limiter.allow(f"c:{request.client_id}", config.RATE_PER_CLIENT_PER_HOUR):
                    return self.send_json(429, {"error": "Too many exports for this user, try again later"}, {"Retry-After": "600"})
                if store.used_bytes() > config.MAX_STORAGE_BYTES:
                    return self.send_json(503, {"error": "Storage is full, try again later"})
                pdf, archive = exporter.build_files(request, fetch)
                token, expires = store.save({"design-review.pdf": pdf, "design-review.zip": archive})
            except exporter.RequestError as exc:
                return self.send_json(exc.status, {"error": str(exc)})
            except Exception as exc:  # never log the request: it holds the user's screenshots
                print(f"export failed: {type(exc).__name__}", file=sys.stderr, flush=True)
                return self.send_json(500, {"error": "The export failed"})
            root = base_url or f"http://{self.headers.get('Host', f'{host}:{port}')}"
            self.send_json(200, {
                "pdf_url": f"{root}/d/{token}/design-review.pdf",
                "zip_url": f"{root}/d/{token}/design-review.zip",
                "expires_at": datetime.fromtimestamp(expires, timezone.utc).isoformat(timespec="seconds"),
                "warnings": request.warnings,
            }, note=f"{len(request.screenshots)} screenshots, {len(pdf)} byte pdf")

    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    return server


def start_cleanup(store: Store) -> None:
    def loop():
        while True:
            store.cleanup()
            time.sleep(config.CLEANUP_INTERVAL_SECONDS)

    threading.Thread(target=loop, daemon=True).start()


if __name__ == "__main__":
    if not config.API_KEY:
        sys.exit("Set EXPORT_API_KEY (the secret the agent sends) before starting.")
    store = Store(config.DATA_DIR, config.TTL_SECONDS)
    start_cleanup(store)
    server = make_server("0.0.0.0", config.PORT, config.API_KEY, store, config.PUBLIC_BASE_URL)
    print(f"Export service on port {config.PORT}", file=sys.stderr, flush=True)
    server.serve_forever()
