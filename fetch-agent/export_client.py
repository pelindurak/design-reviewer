"""Client for the export service (`export-service/`): uploads the chat's screenshots,
then asks for a PDF and a zip. See "Export service" in DEVELOPMENT.md for the contract."""
import base64
import hashlib
import secrets
from urllib.parse import urlsplit

import requests


class ExportError(Exception):
    """The export service refused or failed. The message is safe to log."""


def check_base_url(base_url: str) -> str:
    """The service address, without a trailing slash. https only (http for a local run)."""
    parts = urlsplit(base_url)
    local = parts.hostname in ("localhost", "127.0.0.1", "::1")
    if not parts.netloc or not (parts.scheme == "https" or (parts.scheme == "http" and local)):
        raise ExportError("the export service address must be https")
    return base_url.rstrip("/")


def new_session_id() -> str:
    """Random id (22 characters) that ties one export's uploads to its request."""
    return secrets.token_urlsafe(16)


def client_id(sender: str) -> str:
    """Hashed sender, for the service's per-user limit. The raw address never leaves."""
    return hashlib.sha256(sender.encode()).hexdigest()[:32]


def decode_data_url(data_url: str) -> tuple[bytes, str]:
    """(bytes, mime type) of a base64 `data:` URL."""
    head, _, body = data_url.partition(",")
    if not head.startswith("data:") or ";base64" not in head or not body:
        raise ExportError("not a base64 data URL")
    return base64.b64decode(body), head[5:].split(";")[0]


def _fail(action: str, response: requests.Response) -> ExportError:
    try:
        reason = str(response.json().get("error", ""))[:100]
    except Exception:
        reason = ""
    return ExportError(f"{action} failed: {response.status_code} {reason}".strip())


def upload_screenshot(
    base_url: str, api_key: str, session: str, number: int, data: bytes, mime_type: str,
    timeout: float = 30,
) -> None:
    response = requests.post(
        f"{check_base_url(base_url)}/api/upload",
        params={"session": session, "number": number},
        data=data,
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": mime_type},
        timeout=timeout,
    )
    if response.status_code != 200:
        raise _fail(f"upload of screenshot {number}", response)


def request_export(base_url: str, api_key: str, payload: dict, timeout: float = 90) -> dict:
    """Ask for the files. Returns {"pdf_url", "zip_url", "expires_at", "warnings"}."""
    response = requests.post(
        f"{check_base_url(base_url)}/api/export",
        json=payload,
        headers={"Authorization": f"Bearer {api_key}"},
        timeout=timeout,
    )
    if response.status_code != 200:
        raise _fail("export", response)
    try:
        result = response.json()
    except ValueError as exc:
        raise ExportError("export reply was not JSON") from exc
    for key in ("pdf_url", "zip_url"):
        if not isinstance(result.get(key), str) or not result[key].startswith(("https://", "http://")):
            raise ExportError(f"export reply has no {key}")
    return result
