"""Finished exports on disk, one folder per unguessable token, expiring after the TTL."""
import json
import os
import re
import secrets
import shutil
import time

TOKEN = re.compile(r"[A-Za-z0-9_-]{32}")
FILES = {"design-review.pdf": "application/pdf", "design-review.zip": "application/zip"}


class Store:
    def __init__(self, directory: str, ttl: int, clock=time.time):
        self.directory = directory
        self.ttl = ttl
        self.clock = clock
        os.makedirs(directory, exist_ok=True)

    def _folder(self, token: str) -> str:
        return os.path.join(self.directory, token)

    def save(self, files: dict[str, bytes]) -> tuple[str, float]:
        """Store the files; returns (token, expiry time)."""
        token = secrets.token_urlsafe(24)
        expires = self.clock() + self.ttl
        folder = self._folder(token)
        os.makedirs(folder)
        for name, data in files.items():
            with open(os.path.join(folder, name), "wb") as handle:
                handle.write(data)
        with open(os.path.join(folder, "meta.json"), "w") as handle:
            json.dump({"expires": expires}, handle)
        return token, expires

    def path(self, token: str, name: str) -> str | None:
        """The file's path, or None if it is unknown or has expired."""
        if not TOKEN.fullmatch(token) or name not in FILES:
            return None
        folder = self._folder(token)
        try:
            with open(os.path.join(folder, "meta.json")) as handle:
                expires = json.load(handle)["expires"]
        except (OSError, ValueError, KeyError):
            return None
        if expires <= self.clock():
            return None
        path = os.path.join(folder, name)
        return path if os.path.isfile(path) else None

    def cleanup(self) -> int:
        """Delete expired exports (and folders with no readable expiry). Returns how many."""
        removed = 0
        for entry in os.scandir(self.directory):
            if not entry.is_dir() or not TOKEN.fullmatch(entry.name):
                continue
            try:
                with open(os.path.join(entry.path, "meta.json")) as handle:
                    expired = json.load(handle)["expires"] <= self.clock()
            except (OSError, ValueError, KeyError):
                # Half-written or damaged: remove once it is older than the TTL.
                expired = entry.stat().st_mtime + self.ttl <= self.clock()
            if expired:
                shutil.rmtree(entry.path, ignore_errors=True)
                removed += 1
        return removed

    def used_bytes(self) -> int:
        total = 0
        for root, _, names in os.walk(self.directory):
            total += sum(os.path.getsize(os.path.join(root, n)) for n in names)
        return total
