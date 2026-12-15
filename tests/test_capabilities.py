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
    for phrase in ["HELP", "What can you do?", "how does this work", "menu",
                   "Tell me what you were created to do", "What is your purpose?", "Who are you?",
                   "Can you tell me what this agent does?", "what are you for"]:
        check(f"help for {phrase!r}", say(text(phrase)) == protocols.HELP_REPLY)

    # A greeting on its own gets a greeting back, then the help menu.
    greet = protocols.GREETING_REPLY + "\n\n"
    for phrase in ["hi", "Hi", "Hello!", "hey there", "Good morning", "Howdy, team!"]:
        check(f"greeting {phrase!r}", say(text(phrase)) == greet + protocols.HELP_REPLY)
    check("'hi, help' greets then helps", say(text("hi, help")) == greet + protocols.HELP_REPLY)
    check("help and greetings used no model calls", model_calls == [])

    # Design questions that look a little like "what can you do" are not help.
    for phrase in ["what is this button for?", "what can you do about the button?"]:
        check(f"not help: {phrase!r}", say(text(phrase)) != protocols.HELP_REPLY)

    # Words that only start like a greeting are not greetings.
    for phrase in ["history page review", "highlight the button", "they look off"]:
        check(f"no greeting for {phrase!r}",
              not say(text(phrase)).startswith(protocols.GREETING_REPLY))

    # A greeting before a request: greet, then only the request reaches the model.
    reply = say(text("hi, rewrite my headline"))
    prompt = model_calls[-1][1]["content"]
    check("'hi, rewrite my headline' greets then asks the model",
          reply.startswith(greet + "MODEL#") and '"rewrite my headline"' in prompt
          and "no previous review" in prompt, prompt)

    # Brand rules lifecycle.
    check("show with none", say(text("show brand rules")) == protocols.NO_BRAND_RULES_REPLY)
    check("clear with none", say(text("Clear brand rules.")) == protocols.NO_BRAND_RULES_REPLY)
    say(text("Brand rules: teal, Inter"))
    check("show saved rules", say(text("Show brand rules")) == "Your brand rules:\n\nteal, Inter")
    check("clear saved rules", say(text("clear brand rules")) == protocols.BRAND_RULES_CLEARED_REPLY
          and "brand_rules:agent1alice" not in store)
    n = len(model_calls)
    check("commands used no model calls", len(model_calls) == n)

    # Before any review: messages reach the model, told there is no review, and
    # a numbered fix is named so the model says it has no review to take it from.
    protocols._model_calls.clear()
    for q, fix in [("how do I fix number 2?", 2), ("Explain fix 3 in more detail", 3),
                   ("Can you give more detail on the third fix?", 3)]:
        reply = say(text(q))
        prompt = model_calls[-1][1]["content"]
        check(f"no review, {q!r}", reply.startswith("MODEL#") and f'"{q}"' in prompt
              and "no previous review" in prompt and f"fix number {fix}" in prompt, prompt)
    for q in ["What makes a good call-to-action button?", "What's the weather in London today?"]:
        reply = say(text(q))
        prompt = model_calls[-1][1]["content"]
        check(f"no review, free text {q!r}", reply.startswith("MODEL#") and "fix number" not in prompt
              and "Do not describe, guess or review a design you have not seen" in prompt, prompt)

    # Brand rules alone, no review yet: saved, then asks for a screenshot.
    check("brand rules alone asks for a screenshot",
          say(text("Brand rules: primary color #0056b3, Roboto font, concise language"))
          == protocols.BRAND_RULES_SAVED_NO_REVIEW_REPLY
          and store.get("brand_rules:agent1alice") == "primary color #0056b3, Roboto font, concise language")
    # Brand rules plus a fix request, no review yet: saved, then the model answers with the rules.
    reply = say(text("Brand rules: #0056b3, Roboto, concise language. How do I fix number 2?"))
    system, prompt = model_calls[-1][0]["content"], model_calls[-1][1]["content"]
    check("brand rules + fix 2, no review",
          reply.startswith(protocols.BRAND_RULES_SAVED + "\n\nMODEL#")
          and store.get("brand_rules:agent1alice") == "#0056b3, Roboto, concise language."
          and "#0056b3, Roboto" in system and '"How do I fix number 2?"' in prompt, (system, prompt))
    store.remove("brand_rules:agent1alice")

    # Over the hourly limit with no review: the fixed reply, not the limit message.
    for _ in range(protocols.MAX_MODEL_CALLS_PER_HOUR):
        protocols.allow_model_call("agent1alice")
    n = len(model_calls)
    check("over limit, numbered fix: fixed reply",
          say(text("how do I fix number 2?")) == protocols.no_review_reply(2) and len(model_calls) == n)
    check("over limit, free text: fixed reply",
          say(text("why is the button weak")) == protocols.NO_IMAGE_REPLY and len(model_calls) == n)
    protocols._model_calls.clear()

    # Review, then free-form follow-ups all reach the model with the saved review.
    reply = say(text("my page"), attachment())
    check("review", reply.startswith("MODEL#") and store["last_review:agent1alice"] == reply)
    for q in ["why is the button weak?", "rewrite the headline", "how do I fix number 2?"]:
        reply = say(text(q))
        prompt = model_calls[-1][1]["content"]
        check(f"follow-up {q!r}", reply.startswith("MODEL#") and q in prompt
              and store["last_review:agent1alice"] in prompt, prompt)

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
    check("greeting + brand rules", say(text("Hi, Brand rules: navy, Lato")) == greet + protocols.BRAND_RULES_SAVED_WITH_REVIEW_REPLY
          and store.get("brand_rules:agent1alice") == "navy, Lato")
    store.remove("brand_rules:agent1alice")

    # Brand rules plus a fix request after a review: saved, and the follow-up
    # reaches the model with the review, the fix number and the brand rules.
    reply = say(text("Fix number 2 using my brand rules: #0056b3, Roboto, concise language"))
    system, prompt = model_calls[-1][0]["content"], model_calls[-1][1]["content"]
    check("brand rules + fix 2 after review",
          reply.startswith(protocols.BRAND_RULES_SAVED + "\n\nMODEL#")
          and '"Fix number 2"' in prompt and "fix number 2 in the review" in prompt
          and store["last_review:agent1alice"] in prompt
          and "#0056b3, Roboto, concise language" in system, (system, prompt))
    store.remove("brand_rules:agent1alice")

    # Brand rules sent with a screenshot: saved, and the screenshot is reviewed with them.
    reply = say(text("Brand rules: navy, Lato"), attachment())
    check("brand rules + screenshot is reviewed",
          reply.startswith(protocols.BRAND_RULES_SAVED + "\n\nMODEL#")
          and "navy, Lato" in model_calls[-1][0]["content"], reply)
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
