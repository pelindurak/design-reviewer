"""The Vercel entrypoint: a plain WSGI app (no framework) around service.py.

Routes (under /api/ on Vercel):
  POST /api/upload?session=..&number=N   one screenshot as raw bytes
  POST /api/preview?client_id=..        one generated preview as raw bytes; returns {"url"}
  POST /api/export                       JSON in, download links out
  GET  /api/cleanup                      daily job (Vercel Cron); deletes old files
  GET  /health
Settings come from environment variables set in the Vercel project (see DEVELOPMENT.md).
"""
import json
import os
import sys
import urllib.parse
from http import HTTPStatus

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config  # noqa: E402
from service import Service  # noqa: E402

_service: Service | None = None


def get_service() -> Service:
    """One Service per warm instance, built on first use."""
    global _service
    if _service is None:
        from storage_blob import BlobStorage  # needs the vercel package; local runs don't

        _service = Service(BlobStorage(config.TTL_SECONDS), config.API_KEY, config.CRON_SECRET)
    return _service


def make_app(get=get_service):
    def app(environ, start_response):
        def send(status: int, payload: dict, headers: dict | None = None):
            body = json.dumps(payload).encode()
            head = [("Content-Type", "application/json"), ("Content-Length", str(len(body))), ("Cache-Control", "no-store")]
            head += list((headers or {}).items())
            start_response(f"{status} {HTTPStatus(status).phrase}", head)
            return [body]

        method = environ.get("REQUEST_METHOD", "GET")
        path = environ.get("PATH_INFO", "").rstrip("/") or "/"
        if path.startswith("/api/"):
            path = path[4:]
        if path == "/health":
            return send(200, {"ok": True})
        if path not in ("/upload", "/preview", "/export", "/cleanup"):
            return send(404, {"error": "Not found"})
        try:
            app_service = get()
        except ValueError:
            return send(500, {"error": "The service is not configured"})
        auth = environ.get("HTTP_AUTHORIZATION", "")
        if path == "/cleanup":  # Vercel Cron calls with GET
            return send(*app_service.cleanup(auth))
        if method != "POST":
            return send(405, {"error": "Use POST"})
        if not app_service.authorized(auth):
            return send(401, {"error": "Unauthorized"})
        limit = {"/upload": config.MAX_IMAGE_BYTES, "/preview": config.MAX_PREVIEW_UPLOAD_BYTES}.get(path, config.MAX_JSON_BYTES)
        try:
            length = int(environ.get("CONTENT_LENGTH") or "")
        except ValueError:
            return send(411, {"error": "Content-Length is required"})
        if length <= 0 or length > limit:
            return send(413, {"error": f"The request must be under {limit} bytes"})
        raw = environ["wsgi.input"].read(length)
        if path == "/upload":
            query = {k: v[0] for k, v in urllib.parse.parse_qs(environ.get("QUERY_STRING", "")).items()}
            return send(*app_service.upload(auth, query, environ.get("CONTENT_TYPE", ""), raw))
        if path == "/preview":
            query = {k: v[0] for k, v in urllib.parse.parse_qs(environ.get("QUERY_STRING", "")).items()}
            return send(*app_service.preview(auth, query, environ.get("CONTENT_TYPE", ""), raw))
        return send(*app_service.export(auth, raw))

    return app


app = make_app()
