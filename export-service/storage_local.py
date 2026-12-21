"""Disk storage, for running the service on your own machine and for tests.

Uploaded screenshots wait in tmp/<session>/ until the export is made; finished files
sit in out/<token>/ and are served by server.py.
"""
import json
import os
import re
import secrets
import shutil
import time

SESSION = re.compile(r"[A-Za-z0-9_-]{22,64}")
TOKEN = re.compile(r"[A-Za-z0-9_-]{32}")
FILES = {
    "design-review.pdf": "application/pdf", "design-review.zip": "application/zip",
    "preview.png": "image/png", "preview.jpg": "image/jpeg",
}
EXT = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "image/gif": "gif"}
MIME = {v: k for k, v in EXT.items()}


class LocalStorage:
    def __init__(self, directory: str, ttl: int, base_url: str = "", clock=time.time):
        self.directory, self.ttl, self.base_url, self.clock = directory, ttl, base_url.rstrip("/"), clock
        for sub in ("tmp", "out"):
            os.makedirs(os.path.join(directory, sub), exist_ok=True)

    def _stamp(self, folder: str) -> None:
        with open(os.path.join(folder, "meta.json"), "w") as handle:
            json.dump({"created": self.clock()}, handle)

    # --- screenshots waiting for an export ---
    def save_image(self, session: str, number: int, mime_type: str, data: bytes) -> None:
        folder = os.path.join(self.directory, "tmp", session)
        os.makedirs(folder, exist_ok=True)
        for old in os.listdir(folder):  # a re-upload replaces the earlier one
            if old.startswith(f"{number}."):
                os.remove(os.path.join(folder, old))
        with open(os.path.join(folder, f"{number}.{EXT[mime_type]}"), "wb") as handle:
            handle.write(data)
        self._stamp(folder)

    def load_images(self, session: str) -> dict[int, tuple[bytes, str]]:
        folder = os.path.join(self.directory, "tmp", session)
        found = {}
        if os.path.isdir(folder):
            for name in os.listdir(folder):
                stem, _, ext = name.partition(".")
                if stem.isdigit() and ext in MIME:
                    with open(os.path.join(folder, name), "rb") as handle:
                        found[int(stem)] = (handle.read(), MIME[ext])
        return found

    def delete_session(self, session: str) -> None:
        shutil.rmtree(os.path.join(self.directory, "tmp", session), ignore_errors=True)

    # --- finished files ---
    def save_output(self, files: dict[str, bytes]) -> dict[str, str]:
        """Store the files; returns {name: download link}."""
        token = secrets.token_urlsafe(24)
        folder = os.path.join(self.directory, "out", token)
        os.makedirs(folder)
        for name, data in files.items():
            with open(os.path.join(folder, name), "wb") as handle:
                handle.write(data)
        self._stamp(folder)
        return {name: f"{self.base_url}/d/{token}/{name}" for name in files}

    def save_preview(self, mime_type: str, data: bytes) -> str:
        """Store one preview under out/<token>/ (cleanup covers it); returns its link."""
        name = "preview." + EXT[mime_type]
        return self.save_output({name: data})[name]

    def output_path(self, token: str, name: str) -> str | None:
        """The finished file's path, or None if unknown or expired."""
        if not TOKEN.fullmatch(token) or name not in FILES:
            return None
        folder = os.path.join(self.directory, "out", token)
        if self._expired(folder):
            return None
        path = os.path.join(folder, name)
        return path if os.path.isfile(path) else None

    # --- housekeeping ---
    def _expired(self, folder: str) -> bool:
        try:
            with open(os.path.join(folder, "meta.json")) as handle:
                return json.load(handle)["created"] + self.ttl <= self.clock()
        except (OSError, ValueError, KeyError):
            return True

    def cleanup(self) -> int:
        """Delete anything older than the TTL. Returns how many folders went."""
        removed = 0
        for sub in ("tmp", "out"):
            root = os.path.join(self.directory, sub)
            for entry in os.scandir(root):
                if entry.is_dir() and self._expired(entry.path):
                    shutil.rmtree(entry.path, ignore_errors=True)
                    removed += 1
        return removed

    def used_bytes(self) -> int:
        return sum(os.path.getsize(os.path.join(r, n)) for r, _, names in os.walk(self.directory) for n in names)
