import base64
import time
from urllib.parse import urlsplit

import requests

from uagents_core.contrib.protocols.chat import ResourceContent
from uagents_core.identity import Identity
from uagents_core.storage import ExternalStorage

MAX_IMAGE_BYTES = 2_000_000
# A linked image is downloaded up to this size; bigger ones are only reviewed from the link.
MAX_LINK_BYTES = 8_000_000
LINK_TIMEOUT_SECONDS = 5
LINK_TOTAL_SECONDS = 10
# The only hosts a linked image is downloaded from (ASI:One serves images from Cloudinary).
# An entry also allows its subdomains. The link comes from a chat message, so any other
# host is never fetched.
LINK_IMAGE_HOSTS = ("res.cloudinary.com",)
# A screenshot kept from a link is saved as this prefix plus its link, instead of a storage id.
LINK_REF_PREFIX = "link:"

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


def describe_attachment(item: ResourceContent) -> str:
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


class _DownloadError(AttachmentError):
    """Agentverse storage did not return the file."""


def link_allowed(url: str) -> bool:
    """Plain https on the standard port, no login in the link, on an allowed host."""
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        port = parts.port
    except ValueError:
        return False
    return (
        len(url) <= 2048
        and parts.scheme == "https"
        and port is None
        and not parts.username
        and not parts.password
        and any(host == allowed or host.endswith("." + allowed) for allowed in LINK_IMAGE_HOSTS)
    )


def download_link(url: str, max_bytes: int) -> bytes:
    """The bytes at an allowed link. No redirects, short timeouts, capped size.

    Raises AttachmentError if the link isn't allowed or can't be downloaded. The message
    never holds the link.
    """
    if not link_allowed(url):
        raise AttachmentError("link not allowed")
    try:
        # A redirect could lead from an allowed host to one that isn't, so none is followed.
        with requests.get(url, stream=True, timeout=LINK_TIMEOUT_SECONDS, allow_redirects=False) as response:
            if response.status_code != 200:
                raise AttachmentError(f"link download failed: {response.status_code}")
            declared = response.headers.get("content-length", "")
            if declared.isdigit() and int(declared) > max_bytes:
                raise AttachmentError("too large")
            data, deadline = bytearray(), time.monotonic() + LINK_TOTAL_SECONDS
            for chunk in response.iter_content(65536):
                data += chunk
                if len(data) > max_bytes:
                    raise AttachmentError("too large")
                if time.monotonic() > deadline:
                    raise AttachmentError("link download too slow")
    except AttachmentError:
        raise
    except Exception as exc:
        raise AttachmentError(f"link download failed: {type(exc).__name__}") from exc
    if not data:
        raise AttachmentError("link download was empty")
    return bytes(data)


class ImageData(str):
    """A data URL that remembers what it came from: `ref` is the storage id of the image,
    or LINK_REF_PREFIX plus its link, which fetch_stored_image takes later."""

    ref: str

    def __new__(cls, value: str, ref: str):
        obj = super().__new__(cls, value)
        obj.ref = ref
        return obj


def fetch_stored_image(identity: Identity, resource_id) -> str:
    """Download an image kept from a chat as a data URL: from Agentverse storage, or, for
    a ref made from a link, from that link.

    Raises AttachmentError if it can't be downloaded or isn't a usable image.
    """
    if str(resource_id).startswith(LINK_REF_PREFIX):
        data = download_link(str(resource_id)[len(LINK_REF_PREFIX):], MAX_IMAGE_BYTES)
        mime_type = _image_type(data)
        if not mime_type:
            raise AttachmentError("not an image")
        return f"data:{mime_type};base64,{base64.b64encode(data).decode()}"
    try:
        storage = ExternalStorage(identity=identity, storage_url=STORAGE_URL)
        envelope = storage.download(resource_id)
        contents = envelope["contents"]
        data = base64.b64decode(contents)
    except Exception as exc:
        raise _DownloadError(f"{type(exc).__name__}: {str(exc)[:200]}") from exc
    mime_type = envelope.get("mime_type") or ""
    if not mime_type.startswith("image/"):
        stored_type, mime_type = mime_type, _image_type(data)
        if not mime_type:
            raise AttachmentError(f"not an image (type {stored_type!r})")
    if len(data) > MAX_IMAGE_BYTES:
        raise AttachmentError(f"too large ({len(data)} bytes)")
    return f"data:{mime_type};base64,{contents}"


def fetch_image_data_url(identity: Identity, item: ResourceContent) -> str:
    """Return an image for the model: a data URL, or the attachment's own link.

    ASI:One may send an attachment as a file in Agentverse storage or as an https link.
    A link is downloaded only from LINK_IMAGE_HOSTS (see link_allowed) and only up to
    MAX_IMAGE_BYTES is kept; any other link is handed to the model and never fetched here:
    the sender controls it. Raises AttachmentError when neither works.
    """
    try:
        return ImageData(fetch_stored_image(identity, item.resource_id), str(item.resource_id))
    except _DownloadError as exc:
        url = _web_url(item)
        if not url:
            raise AttachmentError(f"{exc} ({describe_attachment(item)})") from exc
        if not link_allowed(url):
            return url
        # An image on an allowed host is downloaded, so it can be kept for previews and
        # exports. If that fails, or it's too big to keep, the model gets the link as before.
        try:
            data = download_link(url, MAX_LINK_BYTES)
        except AttachmentError:
            return url
        mime_type = _image_type(data)
        if not mime_type:
            raise AttachmentError("not an image")
        if len(data) > MAX_IMAGE_BYTES:
            return url
        return ImageData(
            f"data:{mime_type};base64,{base64.b64encode(data).decode()}", LINK_REF_PREFIX + url
        )
