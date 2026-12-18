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

AGENT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "fetch-agent")
sys.path.insert(0, AGENT_DIR)

import fetch_users_ping  # noqa: E402
import protocols  # noqa: E402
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

    # --- rate limit: 30 model calls per hour per sender ---
    protocols._model_calls.clear()
    ctx = Ctx()
    for i in range(30):
        # A chat keeps 20 screenshots, so spread the 30 reviews over two chats.
        ctx.session = uuid.UUID(int=1 + i // 15)
        run(ctx, msg(attachment()))
    check("30 reviews allowed", ctx.sent == ["Verdict: ok."] * 30, ctx.sent)
    run(ctx, msg(attachment()))
    check("31st review blocked", ctx.last() == protocols.RATE_LIMIT_REPLY)
    run(ctx, msg(text("how do I fix number 2?")))
    check("text messages count toward the limit", ctx.last() == protocols.RATE_LIMIT_REPLY)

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
    for n in (1001, 1000):
        with mock.patch.object(protocols, "call_model", lambda c, m: f"ACTION: save_brand_rules | {'x' * n}\nSaved."):
            run(ctx, msg(text("Brand rules: " + "x" * n)))
        if n > 1000:
            check("long brand rules rejected", ctx.last() == protocols.BRAND_RULES_TOO_LONG_REPLY and not ctx.store)
    check("1000-char brand rules saved", ctx.store.get("brand_rules:agent1alice") == {str(SESSION): "x" * 1000})

    # --- text cap on the note sent to the model ---
    prompts.clear()
    run(ctx, msg(text("N" * 3000), attachment()))
    user_prompt = prompts[-1][1]["content"][0]["text"]
    check("note cut to 1500 chars", "N" * 1500 in user_prompt and "N" * 1501 not in user_prompt)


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
with mock.patch.dict(os.environ, {"MS_PROJECT_ID": "proj_test", "MS_INGEST_KEY": "test-ingest-key", "MS_USERS_ENDPOINT": ""}), \
     mock.patch.object(fetch_users_ping.urllib.request, "urlopen", fake_urlopen):
    fetch_users_ping._post_ping(sender)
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
with mock.patch.dict(os.environ, {"MS_PROJECT_ID": "", "MS_INGEST_KEY": ""}), \
     mock.patch.object(fetch_users_ping.urllib.request, "urlopen", fake_urlopen):
    fetch_users_ping._post_ping(sender)
check("no ping without keys", captured == [])

# Network failure never raises.
with mock.patch.dict(os.environ, {"MS_PROJECT_ID": "p", "MS_INGEST_KEY": "k", "MS_USERS_ENDPOINT": ""}), \
     mock.patch.object(fetch_users_ping.urllib.request, "urlopen", side_effect=OSError("down")):
    fetch_users_ping._post_ping(sender)
check("ping failure swallowed", True)

print(f"\nAll {ok} checks passed.")
