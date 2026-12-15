import base64
import hmac
import json
import logging
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

from uagents_core.contrib.protocols.chat import ResourceContent
from uagents_core.identity import Identity
from uagents_core.storage import ExternalStorage

from config import MS_INGEST_KEY, MS_PROJECT_ID, MS_USERS_ENDPOINT

_LOGGER = logging.getLogger("design_reviewer.telemetry")

MAX_IMAGE_BYTES = 2_000_000

# Always download from Agentverse storage. The host must never come from the
# attachment URI: the sender controls it, and the download sends a signed
# agent attestation (valid for an hour) to whatever host it talks to.
STORAGE_URL = "https://agentverse.ai/v1/storage"


# Real format of an image, for attachments stored without a usable MIME type.
_IMAGE_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF8", "image/gif"),
)


class AttachmentError(Exception):
    """An attachment could not be read. The message is safe to log."""


def _image_type(data: bytes) -> str:
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return next((mime for sig, mime in _IMAGE_SIGNATURES if data.startswith(sig)), "")


def _web_url(item: ResourceContent) -> str | None:
    """The attachment's https link, if it has one."""
    resources = item.resource if isinstance(item.resource, list) else [item.resource]
    for resource in resources:
        metadata = resource.metadata or {}
        for url in (resource.uri, *(metadata.get(k) for k in ("url", "uri", "source", "image_url"))):
            try:
                parsed = urlsplit(url or "")
            except ValueError:
                continue
            if parsed.scheme == "https" and parsed.netloc:
                return url
    return None


def _describe(item: ResourceContent) -> str:
    """Scheme, host and metadata keys only: full links can carry access tokens."""
    resource = item.resource[0] if isinstance(item.resource, list) and item.resource else item.resource
    if isinstance(resource, list):
        return "no resource"
    try:
        parsed = urlsplit(resource.uri)
        origin = f"{parsed.scheme}://{parsed.hostname}"
    except ValueError:
        origin = "invalid uri"
    return f"{origin}, metadata keys {sorted(resource.metadata or {})}"


def fetch_image_data_url(identity: Identity, item: ResourceContent) -> str:
    """Return an image URL for the model: a data URL, or the attachment's own link.

    ASI:One may send an attachment as a file in Agentverse storage or as an
    https link. Links are handed to the model, never fetched here: the sender
    controls them. Raises AttachmentError when neither works.
    """
    try:
        storage = ExternalStorage(identity=identity, storage_url=STORAGE_URL)
        envelope = storage.download(item.resource_id)
        contents = envelope["contents"]
        data = base64.b64decode(contents)
    except Exception as exc:
        url = _web_url(item)
        if url:
            return url
        raise AttachmentError(
            f"{type(exc).__name__}: {str(exc)[:200]} ({_describe(item)})"
        ) from exc
    mime_type = envelope.get("mime_type") or ""
    if not mime_type.startswith("image/"):
        stored_type, mime_type = mime_type, _image_type(data)
        if not mime_type:
            raise AttachmentError(f"not an image (type {stored_type!r})")
    if len(data) > MAX_IMAGE_BYTES:
        raise AttachmentError(f"too large ({len(data)} bytes)")
    return f"data:{mime_type};base64,{contents}"


def _post_usage_ping(sender: str) -> None:
    """Send one Merry Shipmas usage ping. Never raises."""
    if not (MS_PROJECT_ID and MS_INGEST_KEY and sender):
        return
    # Keyed hash so the raw agent address never leaves this agent.
    digest = hmac.digest(
        MS_INGEST_KEY.encode("utf-8"),
        f"{MS_PROJECT_ID}:fetch:{sender}".encode("utf-8"),
        "sha256",
    ).hex()
    payload = json.dumps(
        {
            "project_id": MS_PROJECT_ID,
            "channel": "fetch",
            "hashed_person_id": f"u_{digest[:24]}",
        }
    ).encode("utf-8")
    try:
        req = urllib.request.Request(
            MS_USERS_ENDPOINT,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        # Unredirected: the key is not forwarded if the endpoint redirects.
        req.add_unredirected_header("X-MS-Ingest-Key", MS_INGEST_KEY)
        with urllib.request.urlopen(req, timeout=3):
            pass
    except Exception as exc:
        _LOGGER.warning(f"Usage ping failed: {type(exc).__name__}")


# Pings get their own worker threads, separate from the default pool that runs
# attachment downloads and model calls, so a flood of messages can never delay
# reviews. Nothing is dropped: every ping is queued and sent, so the usage
# count stays accurate (a burst just takes a little longer to send).
_PING_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix="usage-ping")


def track_usage(sender: str) -> None:
    """Fire-and-forget usage ping; never delays or breaks the reply."""
    if not (MS_PROJECT_ID and MS_INGEST_KEY and sender):
        return
    try:
        _PING_EXECUTOR.submit(_post_usage_ping, sender)
    except RuntimeError:  # executor shut down (agent stopping)
        _LOGGER.warning("Usage ping not sent: agent is shutting down")
