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
    for phrase in ["HELP", "What can you do?", "how does this work", "menu"]:
        check(f"help for {phrase!r}", say(text(phrase)) == protocols.HELP_REPLY)

    # A greeting on its own gets a greeting back, then the help menu.
    greet = protocols.GREETING_REPLY + "\n\n"
    for phrase in ["hi", "Hi", "Hello!", "hey there", "Good morning", "Howdy, team!"]:
        check(f"greeting {phrase!r}", say(text(phrase)) == greet + protocols.HELP_REPLY)
    check("'hi, help' greets then helps", say(text("hi, help")) == greet + protocols.HELP_REPLY)
    check("help and greetings used no model calls", model_calls == [])

    # Words that only start like a greeting are not greetings.
    for phrase in ["history page review", "highlight the button", "they look off"]:
        check(f"no greeting for {phrase!r}",
              not say(text(phrase)).startswith(protocols.GREETING_REPLY))

    # A greeting before a request: greet, then handle the request as usual.
    check("'hi, rewrite my headline' greets then asks for a screenshot",
          say(text("hi, rewrite my headline")) == greet + protocols.NO_IMAGE_REPLY)
    check("'Hello! how do I fix number 2?' greets then says no review yet",
          say(text("Hello! how do I fix number 2?")) == greet + protocols.NO_REVIEW_YET_REPLY)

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

    # A greeting with a follow-up after a review: greet, and only the question reaches the model.
    reply = say(text("Hey there, rewrite the headline"))
    prompt = model_calls[-1][1]["content"]
    check("greeting + follow-up", reply.startswith(greet + "MODEL#")
          and '"rewrite the headline"' in prompt and "Hey" not in prompt, prompt)

    # A greeting with a screenshot: greet, and the note sent to the model has no greeting.
    reply = say(text("Hi! mobile signup page"), attachment())
    prompt = model_calls[-1][1]["content"][0]["text"]
    check("greeting + screenshot", reply.startswith(greet + "MODEL#")
          and 'User note about this screenshot: "mobile signup page"' in prompt, prompt)

    # A greeting before brand rules still saves them.
    check("greeting + brand rules", say(text("Hi, Brand rules: navy, Lato")) == greet + "Saved your brand rules."
          and store.get("brand_rules:agent1alice") == "navy, Lato")
    store.remove("brand_rules:agent1alice")

    # Commands with an attachment are reviewed, not treated as commands.
    check("'help' + screenshot is reviewed", say(text("help"), attachment()).startswith("MODEL#"))

# Unreadable attachment with a note does not become a follow-up.
with mock.patch.object(protocols, "fetch_image_data_url", lambda i, it: None), \
     mock.patch.object(protocols, "call_model", fake_model):
    n = len(model_calls)
    check("unreadable attachment with note", say(text("new version"), attachment()) == protocols.ATTACHMENT_UNREADABLE_REPLY
          and len(model_calls) == n)

print(f"\nAll {ok} checks passed.")
