"""Help reply, show/clear brand rules, and free-form follow-ups after a review.

No real network calls: downloads, model calls and HTTP are faked."""
import asyncio
import os
import sys
import uuid
from datetime import datetime, timezone
from unittest import mock

AGENT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "agent")
sys.path.insert(0, AGENT_DIR)

import protocols  # noqa: E402
from uagents_core.contrib.protocols.chat import (  # noqa: E402
    ChatMessage,
    Resource,
    ResourceContent,
    TextContent,
)
from uagents_core.identity import Identity  # noqa: E402

identity = Identity.generate()


class Store(dict):
    def remove(self, k):
        self.pop(k, None)


class Ctx:
    def __init__(self, store):
        self.sent = []
        self.store = store
        self.logger = mock.Mock()
        self.storage = mock.Mock(get=store.get, set=store.__setitem__, remove=store.remove)
        self.agent = mock.Mock(identity=identity)

    async def send(self, to, msg):
        if type(msg).__name__ == "ChatMessage":
            self.sent.append(msg.text())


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


model_calls = []


def fake_model(ctx, messages):
    model_calls.append(messages)
    return f"MODEL#{len(model_calls)}"


store = Store()


def say(*content):
    ctx = Ctx(store)
    asyncio.run(protocols.handle_message(ctx, "agent1alice", msg(*content)))
    return ctx.sent[-1] if ctx.sent else None


ok = 0


def check(name, cond, detail=""):
    global ok
    assert cond, f"FAIL {name}: {detail}"
    ok += 1
    print("PASS", name)


protocols._model_calls.clear()
with mock.patch.object(protocols, "fetch_image_data_url", lambda i, it: "data:image/png;base64,AAAA"), \
     mock.patch.object(protocols, "call_model", fake_model):

    # Help, in several phrasings, never calls the model.
    for phrase in ["hi", "Hello!", "HELP", "What can you do?", "how does this work"]:
        check(f"help for {phrase!r}", say(text(phrase)) == protocols.HELP_REPLY)
    check("help used no model calls", model_calls == [])

    # Help-like words inside a longer message are not commands.
    check("'hi, rewrite my headline' not help (no review yet)",
          say(text("hi, rewrite my headline")) == protocols.NO_IMAGE_REPLY)

    # Brand rules lifecycle.
    check("show with none", say(text("show brand rules")) == protocols.NO_BRAND_RULES_REPLY)
    check("clear with none", say(text("Clear brand rules.")) == protocols.NO_BRAND_RULES_REPLY)
    say(text("Brand rules: teal, Inter"))
    check("show saved rules", say(text("Show brand rules")) == "Your brand rules:\n\nteal, Inter")
    check("clear saved rules", say(text("clear brand rules")) == protocols.BRAND_RULES_CLEARED_REPLY
          and "brand_rules:agent1alice" not in store)
    check("commands used no model calls", model_calls == [])

    # Before any review: numbered follow-up vs other text.
    check("numbered follow-up, no review", say(text("how do I fix number 2?")) == protocols.NO_REVIEW_YET_REPLY)
    check("free text, no review", say(text("why is the button weak")) == protocols.NO_IMAGE_REPLY)

    # Review, then free-form follow-ups all reach the model with the saved review.
    check("review", say(text("my page"), attachment()) == "MODEL#1")
    for q in ["why is the button weak?", "rewrite the headline", "how do I fix number 2?"]:
        reply = say(text(q))
        prompt = model_calls[-1][1]["content"]
        check(f"follow-up {q!r}", reply.startswith("MODEL#") and q in prompt and "MODEL#1" in prompt, prompt)

    # Help still works after a review (not treated as a follow-up).
    n = len(model_calls)
    check("help after review", say(text("help")) == protocols.HELP_REPLY and len(model_calls) == n)

    # Commands with an attachment are reviewed, not treated as commands.
    check("'help' + screenshot is reviewed", say(text("help"), attachment()).startswith("MODEL#"))

# Unreadable attachment with a note does not become a follow-up.
with mock.patch.object(protocols, "fetch_image_data_url", lambda i, it: None), \
     mock.patch.object(protocols, "call_model", fake_model):
    n = len(model_calls)
    check("unreadable attachment with note", say(text("new version"), attachment()) == protocols.ATTACHMENT_UNREADABLE_REPLY
          and len(model_calls) == n)

print(f"\nAll {ok} checks passed.")
