"""Every new chat starts fresh: the last review and brand rules stay in their own chat.

No network calls: downloads and the model are faked."""
import asyncio
import json
import pathlib
import sys
import uuid
from datetime import datetime, timezone
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "agent"))

from uagents_core.contrib.protocols.chat import (  # noqa: E402
    ChatMessage,
    Resource,
    ResourceContent,
    TextContent,
)

import protocols  # noqa: E402

SENDER = "agent1dana"
REVIEW = "1. Enlarge the CTA"
store = {}
prompts = []


class Ctx:
    def __init__(self, session):
        self.session = session
        self.sent = []
        self.logger = mock.Mock()
        self.agent = mock.Mock()
        # Agent storage is JSON, so anything saved must survive a round trip.
        self.storage = mock.Mock(
            get=store.get,
            set=lambda k, v: store.__setitem__(k, json.loads(json.dumps(v))),
            remove=store.pop,
        )

    async def send(self, to, m):
        if type(m).__name__ == "ChatMessage":
            self.sent.append(m.text())


def fake_model(ctx, messages):
    prompts.append(json.dumps(messages))
    return REVIEW


def say(session, message, *attachments):
    """Send one message; returns the reply and the model prompt ("" if not called)."""
    protocols._model_calls.clear()
    prompts.clear()
    ctx = Ctx(session)
    asyncio.run(protocols.handle_message(ctx, SENDER, ChatMessage(
        timestamp=datetime.now(timezone.utc), msg_id=uuid.uuid4(),
        content=[TextContent(type="text", text=message), *attachments])))
    return ctx.sent[-1], "".join(prompts)


def check(name, cond, detail=""):
    assert cond, f"FAIL {name}: {detail}"
    print("PASS", name)


def screenshot():
    return ResourceContent(
        type="resource", resource_id=uuid.uuid4(),
        resource=Resource(uri="agent-storage://agentverse.ai/x", metadata={}))


first, second = uuid.uuid4(), uuid.uuid4()
with mock.patch.object(protocols, "call_model", fake_model), \
     mock.patch.object(protocols, "fetch_image_data_url", lambda i, a: "data:image/png;base64,AA=="):
    reply, _ = say(first, "Brand rules: use teal")
    check("saving rules says it's for this chat", "for this chat" in reply, reply)
    say(first, "review this", screenshot())

    _, prompt = say(first, "how do I fix number 1?")
    check("same chat: follow-up uses the review and brand rules",
          REVIEW in prompt and "use teal" in prompt, prompt)
    check("follow-up: model told memory is per chat", protocols.MEMORY_NOTE in prompt, prompt)

    _, prompt = say(second, "how do I fix number 1?")
    check("new chat: old review not used", prompt and REVIEW not in prompt, prompt)
    check("new chat: model told memory is per chat", protocols.MEMORY_NOTE in prompt, prompt)
    check("new chat: old brand rules not used", "use teal" not in prompt, prompt)
    for command in ("show brand rules", "clear brand rules"):
        reply, _ = say(second, command)
        check(f"new chat: {command} finds none", reply == protocols.NO_BRAND_RULES_REPLY, reply)
    reply, _ = say(first, "show brand rules")
    check("same chat: brand rules still saved", "use teal" in reply, reply)

    long_text = "A pricing page. " * 50 + "END"
    _, prompt = say(second, long_text)
    check("new chat: long screen description read in full", "END" in prompt, prompt)

    reply, _ = say(second, "Brand rules: use navy")
    check("new chat: saving rules doesn't mention a last review",
          reply == protocols.BRAND_RULES_SAVED_NO_REVIEW_REPLY, reply)

    _, prompt = say(second, "review this", screenshot())
    check("new chat: review follows only its own brand rules",
          "use navy" in prompt and "use teal" not in prompt, prompt)
    _, prompt = say(second, "how do I fix number 1?")
    check("new chat: its own review is used", REVIEW in prompt, prompt)

    # Going back to the first chat: the second chat's rules and review changed nothing.
    _, prompt = say(first, "how do I fix number 1?")
    check("back in first chat: its own rules and review", REVIEW in prompt
          and "use teal" in prompt and "use navy" not in prompt, prompt)
    say(second, "clear brand rules")
    reply, _ = say(second, "show brand rules")
    check("clear: this chat's rules are gone", reply == protocols.NO_BRAND_RULES_REPLY, reply)
    reply, _ = say(first, "show brand rules")
    check("clear: other chats keep theirs", "use teal" in reply, reply)

    # Only the most recent chats are kept.
    for i in range(protocols.MAX_SAVED_CHATS):
        say(uuid.uuid4(), f"Brand rules: rule {i}")
    check("saved chats are capped",
          len(store[f"brand_rules:{SENDER}"]) == protocols.MAX_SAVED_CHATS)
    reply, _ = say(first, "show brand rules")
    check("the oldest chat is dropped first", reply == protocols.NO_BRAND_RULES_REPLY, reply)

    # Values saved by earlier versions are plain strings with no chat.
    store[f"last_review:{SENDER}"] = REVIEW
    store[f"brand_rules:{SENDER}"] = "use teal"
    _, prompt = say(second, "how do I fix number 1?")
    check("data saved by an older version is ignored",
          prompt and REVIEW not in prompt and "use teal" not in prompt, prompt)
