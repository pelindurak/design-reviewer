"""Attachments: storage files, https links, missing MIME types, and failures that say why.

No real network calls: storage downloads and model calls are faked."""
import asyncio
import base64
import os
import sys
import uuid
from unittest import mock

AGENT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "fetch-agent")
sys.path.insert(0, AGENT_DIR)

import http_client  # noqa: E402
import protocols  # noqa: E402
import uagents_core.storage as storage_mod  # noqa: E402
from uagents_core.contrib.protocols.chat import Resource, ResourceContent  # noqa: E402
from uagents_core.identity import Identity  # noqa: E402

identity = Identity.generate()
PNG = b"\x89PNG\r\n\x1a\nfake"
LINK = "https://files.example/shot.png?token=secret"


def attachment(uri, metadata=None, as_list=False):
    resource = Resource(uri=uri, metadata=metadata or {})
    return ResourceContent(
        resource_id=uuid.uuid4(), resource=[resource] if as_list else resource
    )


def storage(status, data=b"", mime=None):
    """Fake the storage API; any request to another host fails the test."""
    def get(url, headers, timeout):
        assert url.startswith("https://agentverse.ai/v1/storage/"), url
        r = mock.Mock(status_code=status, text="Not Found")
        r.json.return_value = {"mime_type": mime, "contents": base64.b64encode(data).decode()}
        return r
    return mock.patch.object(storage_mod.requests, "get", get)


def error(item):
    try:
        http_client.fetch_image_data_url(identity, item)
    except http_client.AttachmentError as exc:
        return str(exc)
    raise AssertionError("expected AttachmentError")


# --- 1. not in storage: the https link goes to the model --------------------
with storage(404):
    for item in (
        attachment(LINK),
        attachment(LINK, as_list=True),
        attachment("agent-storage://agentverse.ai/x", {"url": LINK}),
    ):
        assert http_client.fetch_image_data_url(identity, item) == LINK
print("PASS https link used when storage has no file")

# --- 2. storage file with a missing or generic MIME type --------------------
for mime in (None, "application/octet-stream"):
    with storage(200, PNG, mime):
        out = http_client.fetch_image_data_url(identity, attachment("agent-storage://a/x"))
    assert out.startswith("data:image/png;base64,"), out
print("PASS image type detected from content")

# --- 3. failures give a reason, without leaking the link --------------------
with storage(404):
    for uri in ("agent-storage://agentverse.ai/x", "http://files.example/a?token=secret",
                "file:///etc/passwd"):
        reason = error(attachment(uri))
        assert "404" in reason and "secret" not in reason, reason
with storage(200, b"%PDF-1.7", "application/pdf"):
    assert "not an image" in error(attachment(LINK))
with storage(200, PNG + b"0" * http_client.MAX_IMAGE_BYTES, "image/png"):
    assert "too large" in error(attachment(LINK))
print("PASS failures explain why")


# --- 4. end to end: link reaches the model, failures reach the log ----------
def reply_to(item):
    ctx = mock.Mock()
    ctx.agent.identity = identity
    ctx.storage.get = lambda k: None
    calls = []

    def fake_model(ctx, messages):
        calls.append(messages)
        return "review"

    with storage(404), mock.patch.object(protocols, "call_model", fake_model):
        reply, preview = asyncio.run(protocols.build_reply(ctx, "agent1attach", "", [item]))
    assert preview is None
    return reply, calls, ctx.logger.warning.call_args_list


reply, calls, _ = reply_to(attachment(LINK))
assert reply.startswith("review") and "couldn't keep this screenshot" in reply, reply
assert calls[0][1]["content"][1] == {"type": "image_url", "image_url": {"url": LINK}}
# A link is never fetched here, so there's nothing a preview could edit.
assert "Screenshot available for a preview: no" in calls[0][1]["content"][0]["text"]

reply, calls, warnings = reply_to(attachment("agent-storage://agentverse.ai/x"))
assert reply == protocols.ATTACHMENT_UNREADABLE_REPLY and not calls
assert "404" in str(warnings), warnings
print("PASS end to end")
