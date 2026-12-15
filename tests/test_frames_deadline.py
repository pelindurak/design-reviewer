"""Session start/end frames get no reply, and every reply is capped by the overall deadline.

No real network calls: downloads, model calls and HTTP are faked."""
import asyncio
import os
import sys
import time
import uuid
from datetime import datetime, timezone
from unittest import mock

AGENT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "agent")
sys.path.insert(0, AGENT_DIR)

import protocols  # noqa: E402
import replies  # noqa: E402
from uagents_core.contrib.protocols.chat import (  # noqa: E402
    ChatMessage,
    EndSessionContent,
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

    def __init__(self):
        self.sent = []
        self.store = {}
        self.logger = mock.Mock()
        self.storage = mock.Mock(get=self.store.get, set=self.store.__setitem__)
        self.agent = mock.Mock(identity=identity)

    async def send(self, to, msg):
        kind = type(msg).__name__
        text = msg.text() if kind == "ChatMessage" else None
        self.sent.append((kind, text))

    def replies(self):
        return [t for k, t in self.sent if k == "ChatMessage"]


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


def run(ctx, m):
    asyncio.run(protocols.handle_message(ctx, "agent1alice", m))


def fake_fetch(identity, item):
    return "data:image/png;base64,AAAA"


def fast_model(ctx, messages):
    return "Verdict: solid."


def slow_model(ctx, messages):
    time.sleep(2.0)
    return "Verdict: too late."


ok = 0


def check(name, cond, detail=""):
    global ok
    assert cond, f"FAIL {name}: {detail}"
    ok += 1
    print("PASS", name)


# 1. Session frames alone: ack only, no chat reply.
for frames in ([StartSessionContent(type="start-session")],
               [EndSessionContent(type="end-session")],
               [text("   ")]):
    ctx = Ctx()
    run(ctx, msg(*frames))
    check(f"silent on {frames[0].type}", ctx.replies() == [] and ctx.sent[0][0] == "ChatAcknowledgement", ctx.sent)

# 2. Start-session frame together with real text still gets answered.
ctx = Ctx()
run(ctx, msg(StartSessionContent(type="start-session"), text("hello")))
check("start-session + text answered",
      len(ctx.replies()) == 1 and replies.greets(ctx.replies()[0])
      and replies.is_help_menu(ctx.replies()[0]), ctx.sent)

# 3. Existing behaviour unchanged.
ctx = Ctx()
run(ctx, msg(text("Brand rules: use teal")))
check("brand rules saved", replies.says_rules_saved(ctx.replies()[-1])
      and replies.asks_for_screenshot(ctx.replies()[-1]) and ctx.store["brand_rules:agent1alice"] == {str(SESSION): "use teal"})

with mock.patch.object(protocols, "call_model", lambda c, m: ""):
    ctx = Ctx()
    run(ctx, msg(text("how do I fix number 2?")))
    check("model failure without review: fixed reply", replies.says_no_review(ctx.replies()[-1], 2), ctx.sent)

with mock.patch.object(protocols, "fetch_image_data_url", fake_fetch), \
     mock.patch.object(protocols, "call_model", fast_model):
    ctx = Ctx()
    run(ctx, msg(text("my landing page"), attachment()))
    check("review sent and saved", ctx.replies() == ["Verdict: solid."] and ctx.store.get("last_review:agent1alice") == {str(SESSION): "Verdict: solid."}, ctx.sent)
    run(ctx, msg(text("how do I fix number 2?")))
    check("follow-up after review", ctx.replies()[-1] == "Verdict: solid.", ctx.sent)

# Attachment that cannot be read, no text: tells the user to attach one.
with mock.patch.object(protocols, "fetch_image_data_url", lambda i, it: None):
    ctx = Ctx()
    run(ctx, msg(attachment()))
    check("unreadable attachment", replies.says_image_missing(ctx.replies()[-1])
          and replies.asks_for_screenshot(ctx.replies()[-1]), ctx.sent)

# 4. Deadline: slow model -> fallback after the deadline, nothing saved.
with mock.patch.object(protocols, "fetch_image_data_url", fake_fetch), \
     mock.patch.object(protocols, "call_model", slow_model), \
     mock.patch.object(protocols, "REPLY_DEADLINE_SECONDS", 0.5):
    ctx = Ctx()
    start = time.perf_counter()
    run(ctx, msg(text("review"), attachment()))
    elapsed = time.perf_counter() - start
    # asyncio.run waits for the leftover worker thread at shutdown, so measure
    # when the reply was sent instead of total runtime.
    check("deadline fallback reply", replies.says_failed(ctx.replies()[-1]), ctx.sent)
    check("late review not saved", "last_review:agent1alice" not in ctx.store, ctx.store)

    # No screenshot and no review: past the deadline the fixed reply is sent, not the
    # "review failed" error, since there was no review to fail.
    ctx = Ctx()
    run(ctx, msg(text("Explain fix 3 in more detail")))
    check("deadline without review: fixed reply", replies.says_no_review(ctx.replies()[-1], 3), ctx.sent)
    ctx = Ctx()
    run(ctx, msg(text("what makes a good CTA?")))
    check("deadline without review, free text: fixed reply", replies.asks_for_screenshot(ctx.replies()[-1])
          and not replies.says_failed(ctx.replies()[-1]), ctx.sent)
    # With a saved review, a slow follow-up still gets the error reply.
    ctx = Ctx()
    ctx.store["last_review:agent1alice"] = {str(SESSION): "1. Fix the CTA"}
    run(ctx, msg(text("how do I fix number 1?")))
    check("deadline with review: error reply", replies.says_failed(ctx.replies()[-1]), ctx.sent)


async def timed():
    ctx = Ctx()
    sent_at = {}
    orig = ctx.send

    async def send(to, m):
        sent_at.setdefault(type(m).__name__ + str(len(ctx.sent)), time.perf_counter())
        await orig(to, m)

    ctx.send = send
    start = time.perf_counter()
    await protocols.handle_message(ctx, "agent1alice", msg(text("review"), attachment()))
    return time.perf_counter() - start


with mock.patch.object(protocols, "fetch_image_data_url", fake_fetch), \
     mock.patch.object(protocols, "call_model", slow_model), \
     mock.patch.object(protocols, "REPLY_DEADLINE_SECONDS", 0.5):
    loop = asyncio.new_event_loop()
    took = loop.run_until_complete(timed())
    check("reply sent at the deadline, not after the model", took < 1.0, f"{took:.2f}s")
    loop.run_until_complete(asyncio.sleep(2.1))  # let the leftover thread finish
    loop.close()

print(f"\nAll {ok} checks passed.")
