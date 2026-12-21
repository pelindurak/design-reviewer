"""Images ASI:One sends as links: downloaded only from allowed hosts, kept like stored
screenshots, never fetched from anywhere else. No network: requests and storage are faked."""
import asyncio
import json
import os
import sys
import uuid
from datetime import datetime, timezone
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "fetch-agent"))

import http_client  # noqa: E402
import protocols  # noqa: E402
from uagents_core.contrib.protocols.chat import (  # noqa: E402
    ChatMessage, Resource, ResourceContent, TextContent,
)
from uagents_core.identity import Identity  # noqa: E402

identity = Identity.generate()
PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 100
OK = "https://res.cloudinary.com/demo/image/upload/v1/shot.png"


def check(name, cond, detail=""):
    assert cond, f"FAIL {name}: {detail}"
    print("PASS", name)


# --- which links are allowed ------------------------------------------------
for url, allowed in [
    (OK, True),
    ("https://sub.res.cloudinary.com/a.png", True),
    ("https://RES.CLOUDINARY.COM/a.png", True),
    ("http://res.cloudinary.com/a.png", False),
    ("https://res.cloudinary.com:8443/a.png", False),
    ("https://user:pw@res.cloudinary.com/a.png", False),
    ("https://res.cloudinary.com.evil.example/a.png", False),
    ("https://evilres.cloudinary.com/a.png", False),
    ("https://cloudinary.com/a.png", False),
    ("https://127.0.0.1/a.png", False),
    ("https://files.example/a.png", False),
    ("file:///etc/passwd", False),
    ("https://res.cloudinary.com/" + "a" * 2100, False),
]:
    check(f"link_allowed {url[:60]!r} is {allowed}", http_client.link_allowed(url) is allowed)


# --- downloading ------------------------------------------------------------
def response(status=200, body=PNG, headers=None):
    r = mock.MagicMock(status_code=status, headers=headers or {})
    r.__enter__.return_value = r
    r.iter_content.return_value = [body[i:i + 40] for i in range(0, len(body), 40)]
    return r


def get_with(r, calls=None):
    def get(url, **kwargs):
        if calls is not None:
            calls.append((url, kwargs))
        return r
    return mock.patch.object(http_client.requests, "get", get)


calls = []
with get_with(response(), calls):
    check("allowed link downloaded", http_client.download_link(OK, 1000) == PNG)
check("no redirects, with a timeout", calls[0][1]["allow_redirects"] is False and calls[0][1]["timeout"] == http_client.LINK_TIMEOUT_SECONDS, calls)


def refused(r, url=OK, limit=1000):
    with get_with(r):
        try:
            http_client.download_link(url, limit)
        except http_client.AttachmentError as exc:
            return str(exc)
    raise AssertionError("expected AttachmentError")


check("a redirect is refused", "302" in refused(response(302)))
check("an error status is refused", "404" in refused(response(404)))
check("declared size over the cap is refused", "too large" in refused(response(headers={"content-length": "5000"})))
check("streamed size over the cap is refused", "too large" in refused(response(body=PNG * 20)))
check("empty body is refused", "empty" in refused(response(body=b"")))
check("a host that isn't allowed is never requested", refused(response(), "https://files.example/a.png") == "link not allowed")
check("errors never hold the link", "cloudinary" not in refused(response(404)))
boom = mock.MagicMock()
boom.__enter__.side_effect = ConnectionError("secret-host")
check("network errors named by type only", refused(boom) == "link download failed: ConnectionError")


# --- attachments --------------------------------------------------------------
def attachment(uri):
    return ResourceContent(resource_id=uuid.uuid4(), resource=Resource(uri=uri, metadata={}))


def fetch(item, data=PNG):
    with mock.patch.object(http_client, "fetch_stored_image", side_effect=http_client._DownloadError("404")), \
         mock.patch.object(http_client, "download_link", lambda url, limit: data):
        return http_client.fetch_image_data_url(identity, item)


out = fetch(attachment(OK))
check("allowed link becomes a data URL with a link ref",
      out.startswith("data:image/png;base64,") and out.ref == "link:" + OK, out[:40])
check("over 2 MB: only the link goes to the model", fetch(attachment(OK), PNG + b"0" * http_client.MAX_IMAGE_BYTES) == OK)
check("other hosts: link passed on, nothing downloaded", fetch(attachment("https://files.example/a.png")) == "https://files.example/a.png")
try:
    fetch(attachment(OK), b"%PDF-1.7")
    check("not an image refused", False)
except http_client.AttachmentError as exc:
    check("not an image refused", "not an image" in str(exc))
with mock.patch.object(http_client, "fetch_stored_image", side_effect=http_client._DownloadError("404")), \
     mock.patch.object(http_client, "download_link", side_effect=http_client.AttachmentError("link download failed: 500")):
    check("failed download: link passed to the model", http_client.fetch_image_data_url(identity, attachment(OK)) == OK)

# A kept link comes back later through fetch_stored_image.
with mock.patch.object(http_client, "download_link", lambda url, limit: PNG) as _:
    check("link ref fetched again later",
          http_client.fetch_stored_image(identity, "link:" + OK).startswith("data:image/png;base64,"))
with get_with(response()):
    try:
        http_client.fetch_stored_image(identity, "link:https://files.example/a.png")
        check("link ref on another host refused", False)
    except http_client.AttachmentError:
        check("link ref on another host refused", True)


# --- in a chat ------------------------------------------------------------------
store, prompts = {}, []
CHAT, SENDER = uuid.UUID(int=9), "agent1linker"


class Ctx:
    session = CHAT

    def __init__(self):
        self.sent, self.logger, self.agent = [], mock.Mock(), mock.Mock()
        self.storage = mock.Mock(get=store.get, set=lambda k, v: store.__setitem__(k, json.loads(json.dumps(v))), remove=store.pop)

    async def send(self, to, m):
        if type(m).__name__ == "ChatMessage":
            self.sent.append(m.text())


def say(*attachments):
    protocols._model_calls.clear()
    ctx = Ctx()
    asyncio.run(protocols.handle_message(ctx, SENDER, ChatMessage(
        timestamp=datetime.now(timezone.utc), msg_id=uuid.uuid4(),
        content=[TextContent(type="text", text=""), *attachments])))
    return ctx, prompts[-1]


with mock.patch.object(protocols, "call_model", lambda ctx, messages, **kw: prompts.append(json.dumps(messages)) or "ACTION: none\nreview"), \
     mock.patch.object(protocols, "EXPORT_SERVICE_URL", "https://export.example"), \
     mock.patch.object(protocols, "EXPORT_API_KEY", "k"), \
     mock.patch.object(http_client, "fetch_stored_image", side_effect=http_client._DownloadError("404")), \
     mock.patch.object(http_client, "download_link", lambda url, limit: PNG):
    ctx, prompt = say(attachment(OK))
    check("a linked screenshot is numbered and kept", store[f"screenshots:{SENDER}"][str(CHAT)] == ["link:" + OK], store)
    check("the model is told its number", "image 1 is screenshot 1" in prompt, prompt)
    check("nothing to note when it was kept", ctx.sent[0] == "review", ctx.sent)
    check("the log shows how it arrived, without the link",
          any("web link, downloaded" in str(c) and "cloudinary.com" in str(c) and "shot.png" not in str(c)
              for c in ctx.logger.info.call_args_list), ctx.logger.info.call_args_list)

with mock.patch.object(protocols, "call_model", lambda ctx, messages, **kw: prompts.append(json.dumps(messages)) or "ACTION: none\nreview"), \
     mock.patch.object(http_client, "fetch_stored_image", side_effect=http_client._DownloadError("404")), \
     mock.patch.object(http_client, "download_link", lambda url, limit: PNG + b"0" * http_client.MAX_IMAGE_BYTES):
    ctx, prompt = say(attachment(OK + "2"))
    check("too big to keep: reviewed from the link, not kept",
          len(store[f"screenshots:{SENDER}"][str(CHAT)]) == 1 and OK + "2" in prompt, prompt[:200])
    check("the user is told it can't be exported",
          ctx.sent[0].startswith("review") and "couldn't keep this screenshot" in ctx.sent[0], ctx.sent)
    check("the note isn't saved as part of the review", store[f"last_review:{SENDER}"][str(CHAT)] == "review")

print("\nAll link image checks passed.")
