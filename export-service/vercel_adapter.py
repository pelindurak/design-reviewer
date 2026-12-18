"""Glue between Vercel's Python functions and service.py.

Vercel runs each file in api/ and looks for a class named `handler`. Settings come
from environment variables set in the Vercel project (see DEVELOPMENT.md).
"""
import json
import os
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config  # noqa: E402
from service import Service  # noqa: E402
from storage_blob import BlobStorage  # noqa: E402

_service: Service | None = None


def service() -> Service:
    """One Service per warm instance (built on first use)."""
    global _service
    if _service is None:
        _service = Service(BlobStorage(config.TTL_SECONDS), config.API_KEY, config.CRON_SECRET)
    return _service


def make_handler(route: str):
    """route is "upload", "export" or "cleanup"."""

    class handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # never log requests: they hold screenshots

        def send(self, status: int, payload: dict, headers: dict | None = None):
            body = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)

        def run(self, body_limit: int):
            auth = self.headers.get("Authorization", "")
            try:
                app = service()
            except ValueError:
                return self.send(500, {"error": "The service is not configured"})
            if route == "cleanup":
                return self.send(*app.cleanup(auth))
            if not app.authorized(auth):
                return self.send(401, {"error": "Unauthorized"})
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                return self.send(411, {"error": "Content-Length is required"})
            if length <= 0 or length > body_limit:
                return self.send(413, {"error": f"The request must be under {body_limit} bytes"})
            raw = self.rfile.read(length)
            if route == "upload":
                query = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).items()}
                return self.send(*app.upload(auth, query, self.headers.get("Content-Type", ""), raw))
            return self.send(*app.export(auth, raw))

        def do_POST(self):
            self.run(config.MAX_IMAGE_BYTES if route == "upload" else config.MAX_JSON_BYTES)

        def do_GET(self):  # Vercel Cron calls with GET
            if route == "cleanup":
                return self.run(0)
            self.send(405, {"error": "Use POST"})

    return handler
