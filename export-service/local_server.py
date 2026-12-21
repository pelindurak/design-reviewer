"""Run the service on your own machine, with files on disk.

POST /upload?session=..&number=N   one screenshot as raw bytes (Content-Type = its image type)
POST /preview?client_id=..         one generated preview as raw bytes; returns {"url"}
POST /export                       JSON in, download links out
GET  /d/<token>/<file>             the PDF or zip, until it expires
GET  /health

Run:  EXPORT_API_KEY=... PUBLIC_BASE_URL=http://127.0.0.1:8080 python server.py
(The hosted version is app.py on Vercel.)
"""
import json
import re
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import config
import exporter
from service import Service
from storage_local import FILES, LocalStorage


def make_server(host, port, service: Service, storage: LocalStorage):
    class Handler(BaseHTTPRequestHandler):
        server_version = "export"
        sys_version = ""
        timeout = config.SOCKET_TIMEOUT_SECONDS

        def log_message(self, *args):
            pass

        def reply(self, status: int, payload: dict, headers: dict | None = None):
            body = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)
            self.log(status)

        def log(self, status: int):
            path = re.sub(r"^/d/[^/]+", "/d/<token>", self.path.split("?")[0])
            print(f"{self.command} {path} {status}", file=sys.stderr, flush=True)

        def body(self, limit: int):
            """The request body, or None after answering with an error."""
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                self.reply(411, {"error": "Content-Length is required"})
                return None
            if length <= 0 or length > limit:
                self.reply(413, {"error": f"The request must be under {limit} bytes"})
                return None
            return self.rfile.read(length)

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/health":
                return self.reply(200, {"ok": True})
            match = re.fullmatch(r"/d/([^/]+)/([^/]+)", path)
            file_path = storage.output_path(match.group(1), match.group(2)) if match else None
            if not file_path:
                return self.reply(404, {"error": "Not found or expired"})
            with open(file_path, "rb") as handle:
                data = handle.read()
            self.send_response(200)
            self.send_header("Content-Type", FILES[match.group(2)])
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Content-Disposition", f'attachment; filename="{match.group(2)}"')
            self.send_header("Cache-Control", "private, no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Robots-Tag", "noindex")
            self.end_headers()
            self.wfile.write(data)
            self.log(200)

        def do_POST(self):
            url = urllib.parse.urlsplit(self.path)
            auth = self.headers.get("Authorization", "")
            route = url.path.removeprefix("/api")  # the same addresses as on Vercel work
            if route not in ("/upload", "/preview", "/export", "/cleanup"):
                return self.reply(404, {"error": "Not found"})
            if not service.authorized(auth, cron=route == "/cleanup"):
                return self.reply(401, {"error": "Unauthorized"})
            if route == "/cleanup":
                return self.reply(*service.cleanup(auth)[:2])
            raw = self.body({"/upload": config.MAX_IMAGE_BYTES, "/preview": config.MAX_PREVIEW_UPLOAD_BYTES}.get(route, config.MAX_JSON_BYTES))
            if raw is None:
                return
            if route == "/upload":
                query = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
                return self.reply(*service.upload(auth, query, self.headers.get("Content-Type", ""), raw))
            if route == "/preview":
                query = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
                return self.reply(*service.preview(auth, query, self.headers.get("Content-Type", ""), raw))
            return self.reply(*service.export(auth, raw))

    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    return server


def start_cleanup(storage: LocalStorage) -> None:
    def loop():
        while True:
            storage.cleanup()
            time.sleep(config.CLEANUP_INTERVAL_SECONDS)

    threading.Thread(target=loop, daemon=True).start()


if __name__ == "__main__":
    if not config.API_KEY:
        sys.exit("Set EXPORT_API_KEY (the secret the agent sends) before starting.")
    storage = LocalStorage(config.DATA_DIR, config.TTL_SECONDS, config.PUBLIC_BASE_URL)
    start_cleanup(storage)
    service = Service(storage, config.API_KEY)
    server = make_server("0.0.0.0", config.PORT, service, storage)
    print(f"Export service on port {config.PORT}", file=sys.stderr, flush=True)
    server.serve_forever()
