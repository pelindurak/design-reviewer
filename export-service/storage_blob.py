"""Vercel Blob storage, for the hosted service.

The store must be a *public* Blob store. Every blob gets a random suffix in its
address, so a link can't be guessed. Screenshots wait under tmp/<session>/ and are
deleted right after the export; finished files sit under out/. Blob has no expiry
setting in the Python SDK, so cleanup() deletes anything older than the TTL (it runs
on each export and daily from a cron job).
"""
import re
from datetime import datetime, timezone

EXT = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "image/gif": "gif"}
MIME = {v: k for k, v in EXT.items()}
OUTPUT_TYPES = {"design-review.pdf": "application/pdf", "design-review.zip": "application/zip"}


def _sdk():
    from vercel.blob import sync  # imported late: local runs and tests don't need it

    return sync


class BlobStorage:
    def __init__(self, ttl: int, sdk=None, clock=None):
        self.ttl = ttl
        self.sdk = sdk or _sdk()
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    # --- screenshots waiting for an export ---
    def save_image(self, session: str, number: int, mime_type: str, data: bytes) -> None:
        self.sdk.put_blob(
            f"tmp/{session}/{number}.{EXT[mime_type]}", data, access="public",
            content_type=mime_type, add_random_suffix=True, cache_control_max_age=60,
        )

    def load_images(self, session: str) -> dict[int, tuple[bytes, str]]:
        newest: dict[int, object] = {}
        for blob in self.sdk.query_blobs(prefix=f"tmp/{session}/"):
            match = re.fullmatch(rf"tmp/{re.escape(session)}/(\d+)[^/]*\.(png|jpg|webp|gif)", blob.pathname)
            if not match:
                continue
            number = int(match.group(1))
            if number not in newest or blob.uploaded_at > newest[number].uploaded_at:
                newest[number] = blob
        found = {}
        for number, blob in newest.items():
            ext = blob.pathname.rsplit(".", 1)[-1]
            found[number] = (bytes(self.sdk.get_blob(blob.url, access="public").body), MIME[ext])
        return found

    def delete_session(self, session: str) -> None:
        urls = [b.url for b in self.sdk.query_blobs(prefix=f"tmp/{session}/")]
        for start in range(0, len(urls), 1000):
            self.sdk.delete_blob(urls[start:start + 1000])

    # --- finished files ---
    def save_output(self, files: dict[str, bytes]) -> dict[str, str]:
        """Store the files; returns {name: download link}."""
        links = {}
        for name, data in files.items():
            result = self.sdk.put_blob(
                f"out/{name}", data, access="public", content_type=OUTPUT_TYPES[name], add_random_suffix=True,
            )
            links[name] = result.download_url  # opens as a download
        return links

    # --- one generated preview, linked from chat and copied into exports ---
    def save_preview(self, mime_type: str, data: bytes) -> str:
        """Store one preview as a public blob; returns its https link."""
        result = self.sdk.put_blob(
            f"out/previews/preview.{EXT[mime_type]}", data, access="public",
            content_type=mime_type, add_random_suffix=True,
        )
        return result.url

    # --- housekeeping ---
    def cleanup(self) -> int:
        """Delete every blob older than the TTL. Returns how many."""
        cutoff = self.clock().timestamp() - self.ttl
        old = [b.url for b in self.sdk.query_blobs() if b.uploaded_at.timestamp() <= cutoff]
        for start in range(0, len(old), 1000):
            self.sdk.delete_blob(old[start:start + 1000])
        return len(old)

    def used_bytes(self) -> int:
        return 0  # Vercel enforces the store's own quota
