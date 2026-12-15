import base64
import hmac
import json
import logging
import urllib.request
from concurrent.futures import ThreadPoolExecutor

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


def fetch_image_data_url(identity: Identity, item: ResourceContent) -> str | None:
    """Download a chat attachment and return a data URL, or None if unreadable."""
    try:
        storage = ExternalStorage(identity=identity, storage_url=STORAGE_URL)
        envelope = storage.download(item.resource_id)
    except Exception:
        return None
    mime_type = envelope.get("mime_type") or ""
    if not mime_type.startswith("image/"):
        return None
    data = base64.b64decode(envelope["contents"])
    if len(data) > MAX_IMAGE_BYTES:
        return None
    return f"data:{mime_type};base64,{envelope['contents']}"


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
