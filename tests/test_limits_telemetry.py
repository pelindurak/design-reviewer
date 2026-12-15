"""Per-sender limits (rate, images, brand rules, text) and the Merry Shipmas usage ping.

No real network calls: downloads, model calls and HTTP are faked."""
import asyncio
import hmac
import json
import os
import sys
import uuid
from datetime import datetime, timezone
from unittest import mock

AGENT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "agent")
sys.path.insert(0, AGENT_DIR)

import http_client  # noqa: E402
import protocols  # noqa: E402
import replies  # noqa: E402
from uagents_core.contrib.protocols.chat import (  # noqa: E402
    ChatMessage,
    Resource,
    ResourceContent,
    StartSessionContent,
    TextContent,
)
from uagents_core.identity import Identity  # noqa: E402

identity = Identity.generate()


SESSION = uuid.UUID(int=1)  # one chat


class Ctx:
    session = SESSION

    def __init__(self, store=None):
        self.sent = []
        self.store = {} if store is None else store
        self.logger = mock.Mock()
        self.storage = mock.Mock(get=self.store.get, set=self.store.__setitem__)
        self.agent = mock.Mock(identity=identity)

    async def send(self, to, msg):
        if type(msg).__name__ == "ChatMessage":
            self.sent.append(msg.text())

    def last(self):
        return self.sent[-1] if self.sent else None


def msg(*content):
    return ChatMessage(timestamp=datetime.now(timezone.utc), msg_id=uuid.uuid4(), content=list(content))


def text(t):
    return TextContent(type="text", text=t)


def attachment():
    return ResourceContent(
        type="resource",
        resource_id=uuid.uuid4(),
        resource=Resource(uri="agent-storage://agentverse.ai/x", metadata={}),
    )


def run(ctx, m, sender="agent1alice"):
    asyncio.run(protocols.handle_message(ctx, sender, m))


fetched = []
prompts = []


def fake_fetch(identity, item):
    fetched.append(item.resource_id)
    return "data:image/png;base64,AAAA"


def fake_model(ctx, messages):
    prompts.append(messages)
    return "Verdict: ok."


ok = 0


def check(name, cond, detail=""):
    global ok
    assert cond, f"FAIL {name}: {detail}"
    ok += 1
    print("PASS", name)


with mock.patch.object(protocols, "fetch_image_data_url", fake_fetch), \
     mock.patch.object(protocols, "call_model", fake_model):

    # --- rate limit: 10 model calls per hour per sender ---
    protocols._model_calls.clear()
    ctx = Ctx()
    for _ in range(10):
        run(ctx, msg(attachment()))
    check("10 reviews allowed", ctx.sent == ["Verdict: ok."] * 10, ctx.sent)
    run(ctx, msg(attachment()))
    check("11th review blocked", replies.says_rate_limited(ctx.last()))
    run(ctx, msg(text("how do I fix number 2?")))
    check("follow-up counts toward the limit", replies.says_rate_limited(ctx.last()))
    calls_before = len(prompts)
    run(ctx, msg(text("Brand rules: teal")))
    check("brand rules not rate limited", replies.says_rules_saved(ctx.last()) and len(prompts) == calls_before)

    other = Ctx()
    run(other, msg(attachment()), sender="agent1bob")
    check("other sender unaffected", other.last() == "Verdict: ok.")

    # Window expiry: pretend the calls were made over an hour ago.
    protocols._model_calls["agent1alice"] = protocols.deque(
        t - 3601 for t in protocols._model_calls["agent1alice"]
    )
    run(ctx, msg(attachment()))
    check("limit resets after an hour", ctx.last() == "Verdict: ok.")

    # Bounded table of senders.
    protocols._model_calls.clear()
    with mock.patch.object(protocols, "MAX_TRACKED_SENDERS", 5):
        for i in range(8):
            protocols.allow_model_call(f"agent1s{i}")
    check("sender table bounded", len(protocols._model_calls) == 5 and "agent1s0" not in protocols._model_calls)

    # --- image cap ---
    protocols._model_calls.clear()
    fetched.clear()
    prompts.clear()
    ctx = Ctx()
    run(ctx, msg(attachment(), attachment(), attachment(), attachment()))
    images_sent = [c for c in prompts[-1][1]["content"] if c["type"] == "image_url"]
    check("only 2 of 4 attachments downloaded", len(fetched) == 2, fetched)
    check("only 2 images sent to model", len(images_sent) == 2)

    # --- brand rules length ---
    ctx = Ctx()
    run(ctx, msg(text("Brand rules: " + "x" * 1001)))
    check("long brand rules rejected", replies.says_rules_too_long(ctx.last()) and not ctx.store)
    run(ctx, msg(text("Brand rules: " + "x" * 1000)))
    check("1000-char brand rules saved", ctx.store.get("brand_rules:agent1alice") == {str(SESSION): "x" * 1000})

    # --- text cap on the note sent to the model ---
    prompts.clear()
    run(ctx, msg(text("N" * 2000), attachment()))
    user_prompt = prompts[-1][1]["content"][0]["text"]
    check("note cut to 500 chars", "N" * 500 in user_prompt and "N" * 501 not in user_prompt)


# --- usage ping ---
captured = []


class FakeResp:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def fake_urlopen(req, timeout):
    captured.append(req)
    return FakeResp()


sender = "agent1qrealsenderaddress"
with mock.patch.object(http_client, "MS_PROJECT_ID", "proj_test"), \
     mock.patch.object(http_client, "MS_INGEST_KEY", "test-ingest-key"), \
     mock.patch.object(http_client.urllib.request, "urlopen", fake_urlopen):
    http_client._post_usage_ping(sender)
    req = captured[-1]
    body = json.loads(req.data)
    expected = "u_" + hmac.digest(b"test-ingest-key", f"proj_test:fetch:{sender}".encode(), "sha256").hex()[:24]
    check("ping goes to Merry Shipmas endpoint", req.full_url == "https://app.merryshipmas.com/api/v1/public/users")
    check("ping body is hashed id only", body == {"project_id": "proj_test", "channel": "fetch", "hashed_person_id": expected}, body)
    check("raw sender not in ping", sender not in req.data.decode())
    check("ingest key sent unredirected", req.unredirected_hdrs.get("X-ms-ingest-key") == "test-ingest-key", req.unredirected_hdrs)

    # Via the handler: real message pings once, session frame does not.
    captured.clear()

    async def handler_runs():
        with mock.patch.object(protocols, "call_model", fake_model):
            await protocols.handle_message(Ctx(), sender, msg(StartSessionContent(type="start-session")))
            await asyncio.sleep(0.2)
            n_after_frame = len(captured)
            await protocols.handle_message(Ctx(), sender, msg(text("hello")))
            await asyncio.sleep(0.2)
            return n_after_frame, len(captured)

    after_frame, after_text = asyncio.run(handler_runs())
    check("no ping for session frame", after_frame == 0, after_frame)
    check("one ping for real message", after_text == 1, after_text)

# Missing keys: no request at all.
captured.clear()
with mock.patch.object(http_client, "MS_PROJECT_ID", ""), \
     mock.patch.object(http_client.urllib.request, "urlopen", fake_urlopen):
    http_client._post_usage_ping(sender)
check("no ping without keys", captured == [])

# Network failure never raises.
with mock.patch.object(http_client, "MS_PROJECT_ID", "p"), \
     mock.patch.object(http_client, "MS_INGEST_KEY", "k"), \
     mock.patch.object(http_client.urllib.request, "urlopen", side_effect=OSError("down")):
    http_client._post_usage_ping(sender)
check("ping failure swallowed", True)

print(f"\nAll {ok} checks passed.")
