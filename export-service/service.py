"""What the service does, independent of how it is hosted.

server.py runs it locally; api/*.py runs it on Vercel. Both pass a request in and send
back the (status, JSON, extra headers) this returns.

Flow: the agent uploads each screenshot on its own (Vercel limits one request to
4.5 MB), then asks for the export with a small JSON body.
"""
import hmac
import json
import re
import sys
import threading
import time
from collections import OrderedDict, deque
from datetime import datetime, timedelta, timezone

import config
import exporter

SESSION = re.compile(r"[A-Za-z0-9_-]{22,64}")
Reply = tuple[int, dict, dict]


class RateLimiter:
    """Sliding one-hour window per key. In memory: each server instance counts alone."""

    def __init__(self, max_keys: int = 5000, clock=time.monotonic):
        self.calls: "OrderedDict[str, deque[float]]" = OrderedDict()
        self.max_keys, self.clock, self.lock = max_keys, clock, threading.Lock()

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


def _error(status: int, message: str, headers: dict | None = None) -> Reply:
    return status, {"error": message}, headers or {}


class Service:
    def __init__(self, storage, api_key: str, cron_secret: str = "", fetch=exporter.fetch_preview):
        if not api_key:
            raise ValueError("An API key is required")
        self.storage, self.api_key, self.cron_secret, self.fetch = storage, api_key, cron_secret, fetch
        self.limiter = RateLimiter()
        self.slots = threading.BoundedSemaphore(config.MAX_CONCURRENT_EXPORTS)

    def authorized(self, authorization: str, *, cron: bool = False) -> bool:
        keys = [self.api_key] + ([self.cron_secret] if cron and self.cron_secret else [])
        return any(hmac.compare_digest((authorization or "").encode(), f"Bearer {k}".encode()) for k in keys)

    def upload(self, authorization: str, query: dict, content_type: str, body: bytes) -> Reply:
        """Keep one screenshot until the export is made."""
        if not self.authorized(authorization):
            return _error(401, "Unauthorized")
        session, number = query.get("session", ""), query.get("number", "")
        if not SESSION.fullmatch(session):
            return _error(400, "session must be 22 to 64 letters, digits, - or _")
        if not number.isdigit() or not 1 <= int(number) <= 999:
            return _error(400, "number must be from 1 to 999")
        if not self.limiter.allow("*", config.RATE_GLOBAL_PER_HOUR * config.MAX_IMAGES):
            return _error(429, "Too many uploads, try again later", {"Retry-After": "600"})
        mime_type = (content_type or "").split(";")[0].strip().lower()
        try:
            picture = exporter.clean_upload(body, mime_type, "The screenshot")
            existing = self.storage.load_images(session)
            if int(number) not in existing and len(existing) >= config.MAX_IMAGES:
                return _error(413, f"At most {config.MAX_IMAGES} screenshots per export")
        except exporter.RequestError as exc:
            return _error(exc.status, str(exc))
        # Keep the checked, re-encoded image, not the raw upload.
        self.storage.save_image(session, int(number), "image/png" if picture.ext == "png" else "image/jpeg", picture.data)
        return 200, {"ok": True}, {}

    def preview(self, authorization: str, query: dict, content_type: str, body: bytes) -> Reply:
        """Keep one generated preview image for about a day; returns its public link."""
        if not self.authorized(authorization):
            return _error(401, "Unauthorized")
        try:
            client_id = exporter._text(query.get("client_id"), "client_id", 100)
            mime_type = (content_type or "").split(";")[0].strip().lower()
            if not self.limiter.allow("p:*", config.PREVIEW_RATE_GLOBAL_PER_HOUR):
                return _error(429, "Too many previews, try again later", {"Retry-After": "600"})
            picture, stored_type = exporter.clean_preview(body, mime_type)
            if client_id and not self.limiter.allow(f"p:c:{client_id}", config.PREVIEW_RATE_PER_CLIENT_PER_HOUR):
                return _error(429, "Too many previews for this user, try again later", {"Retry-After": "600"})
            if self.storage.used_bytes() > config.MAX_STORAGE_BYTES:
                return _error(503, "Storage is full, try again later")
            url = self.storage.save_preview(stored_type, picture.data)
        except exporter.RequestError as exc:
            return _error(exc.status, str(exc))
        except Exception as exc:  # never log the request: it holds the image and client_id
            print(f"preview failed: {type(exc).__name__}", file=sys.stderr, flush=True)
            return _error(503, "Could not store the preview, try again later")
        return 200, {"url": url}, {}

    def export(self, authorization: str, raw: bytes) -> Reply:
        if not self.authorized(authorization):
            return _error(401, "Unauthorized")
        if not self.limiter.allow("*", config.RATE_GLOBAL_PER_HOUR):
            return _error(429, "Too many exports, try again later", {"Retry-After": "600"})
        if not self.slots.acquire(timeout=5):
            return _error(503, "Busy, try again shortly", {"Retry-After": "10"})
        session = ""
        try:
            try:
                body = json.loads(raw)
            except (ValueError, UnicodeDecodeError):
                return _error(400, "The body is not valid JSON")
            session = body.get("session", "") if isinstance(body, dict) else ""
            if session and not SESSION.fullmatch(str(session)):
                return _error(400, "session must be 22 to 64 letters, digits, - or _")
            pictures = {}
            for number, (data, mime_type) in (self.storage.load_images(session) if session else {}).items():
                pictures[number] = exporter.clean_upload(data, mime_type, f"Screenshot {number}")
            request = exporter.parse_request(body, pictures)
            if request.client_id and not self.limiter.allow(f"c:{request.client_id}", config.RATE_PER_CLIENT_PER_HOUR):
                return _error(429, "Too many exports for this user, try again later", {"Retry-After": "600"})
            if self.storage.used_bytes() > config.MAX_STORAGE_BYTES:
                return _error(503, "Storage is full, try again later")
            pdf, archive = exporter.build_files(request, self.fetch)
            links = self.storage.save_output({"design-review.pdf": pdf, "design-review.zip": archive})
            if session:
                self.storage.delete_session(session)
            self.storage.cleanup()  # old files go even if the daily job hasn't run
            expires = datetime.now(timezone.utc) + timedelta(seconds=config.TTL_SECONDS)
            print(f"export: {len(pictures)} screenshots, {len(pdf)} byte pdf", file=sys.stderr, flush=True)
            return 200, {
                "pdf_url": links["design-review.pdf"],
                "zip_url": links["design-review.zip"],
                "expires_at": expires.isoformat(timespec="seconds"),
                "warnings": request.warnings,
            }, {}
        except exporter.RequestError as exc:
            return _error(exc.status, str(exc))
        except Exception as exc:  # never log the request: it holds the user's screenshots
            print(f"export failed: {type(exc).__name__}", file=sys.stderr, flush=True)
            return _error(500, "The export failed")
        finally:
            self.slots.release()

    def cleanup(self, authorization: str) -> Reply:
        """Daily job: delete everything past its time."""
        if not self.authorized(authorization, cron=True):
            return _error(401, "Unauthorized")
        return 200, {"removed": self.storage.cleanup()}, {}
