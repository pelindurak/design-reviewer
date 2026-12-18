"""Eye.Art image editing (by Shelled AI), used for "after" previews.

Eye.Art is a public, keyless MCP server over streamable HTTP. An edit returns a
job id, which is polled until the image is ready. Everything here blocks: run it
in a worker thread.
"""
import json
import time
import urllib.request
from urllib.parse import urljoin, urlsplit

ENDPOINT = "https://eye.art/api/eye-mcp"
ORIGIN = "https://eye.art"
MAX_PROMPT_CHARS = 4000
POLL_SECONDS = 3
FAILED_STATES = {"failed", "error", "canceled", "cancelled", "expired", "rejected"}

_sleep = time.sleep  # replaced in tests


class PreviewError(Exception):
    """The preview could not be made. The message is safe to log."""


def _call(tool: str, arguments: dict, timeout: float) -> dict:
    """Call one Eye.Art tool and return its structured result."""
    body = json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": arguments}}
    ).encode("utf-8")
    request = urllib.request.Request(
        ENDPOINT,
        data=body,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "User-Agent": "mcp-client/1.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        content_type = response.headers.get("Content-Type", "")
        raw = response.read(1_000_000).decode("utf-8", "replace")
    if "text/event-stream" in content_type:
        events = [line[5:].strip() for line in raw.splitlines() if line.startswith("data:")]
        raw = events[-1] if events else ""
    try:
        message = json.loads(raw)
    except ValueError as exc:
        raise PreviewError(f"{tool}: unreadable response") from exc
    if message.get("error"):
        raise PreviewError(f"{tool}: error {message['error'].get('code')}")
    result = message.get("result") or {}
    if result.get("isError"):
        raise PreviewError(f"{tool}: tool error")
    data = result.get("structuredContent")
    if data is None:
        try:
            data = json.loads(result["content"][0]["text"])
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise PreviewError(f"{tool}: no result") from exc
    if not isinstance(data, dict):
        raise PreviewError(f"{tool}: unexpected result")
    return data


def _image_url(result: dict) -> str | None:
    """The finished image's link, only if it is on Eye.Art itself."""
    images = result.get("images") or []
    if not images or not isinstance(images[0], dict) or not images[0].get("url"):
        return None
    raw_url = str(images[0]["url"])
    if "\\" in raw_url or "@" in urlsplit(urljoin(ORIGIN, raw_url)).netloc:
        raise PreviewError("image link is not on Eye.Art")
    url = urljoin(ORIGIN, raw_url)
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname != urlsplit(ORIGIN).hostname:
        raise PreviewError("image link is not on Eye.Art")
    return url


def edit_image(image_data_url: str, instructions: str, deadline_seconds: float) -> str:
    """Edit a screenshot as instructed; returns the finished image's https link."""
    started = time.monotonic()
    result = _call(
        "eye_art_edit_image",
        {"prompt": instructions[:MAX_PROMPT_CHARS], "imageDataUrl": image_data_url},
        timeout=30,
    )
    url = _image_url(result)
    job_id = result.get("jobId")
    while not url:
        if not job_id:
            raise PreviewError("no job id")
        if str(result.get("status", "")).lower() in FAILED_STATES:
            raise PreviewError(f"job {result.get('status')}")
        if time.monotonic() - started > deadline_seconds:
            raise PreviewError(f"not ready after {deadline_seconds}s")
        _sleep(POLL_SECONDS)
        result = _call("eye_art_image_status", {"jobId": job_id}, timeout=15)
        url = _image_url(result)
    return url
