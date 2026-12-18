"""Every new chat starts fresh: the last review and brand rules stay in their own chat.

No network calls: downloads and the model are faked."""
import asyncio
import json
import pathlib
import re
import sys
import uuid
from datetime import datetime, timezone
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "fetch-agent"))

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
    """Follows the rules and review it is given; "Brand rules: x" saves, "clear" clears."""
    prompts.append(json.dumps(messages))
    asked = json.dumps(messages[1]["content"])
    if "clear brand rules" in asked:
        return "ACTION: clear_brand_rules\nCleared."
    if match := re.search(r'Brand rules: ([^\\"]+)', asked):
        return f"ACTION: save_brand_rules | {match[1]}\nSaved."
    return f"ACTION: none\n{REVIEW}"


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


def sees(session):
    """Which saved things the model is given in this chat."""
    prompt = say(session, "what do you remember?")[1]
    return {x for x in (REVIEW, "use teal", "use navy") if x in prompt}


first, second = uuid.uuid4(), uuid.uuid4()
with mock.patch.object(protocols, "call_model", fake_model), \
     mock.patch.object(protocols, "fetch_image_data_url", lambda i, a: "data:image/png;base64,AA=="):
    say(first, "Brand rules: use teal")
    say(first, "review this", screenshot())
    check("same chat: review and brand rules remembered", sees(first) == {REVIEW, "use teal"}, store)
    check("new chat: starts with nothing", sees(second) == set(), store)

    say(second, "Brand rules: use navy")
    check("new chat: only its own rules", sees(second) == {"use navy"}, store)
    check("back in first chat: its own rules and review", sees(first) == {REVIEW, "use teal"}, store)
    say(second, "clear brand rules")
    check("clear: this chat only", sees(second) == set() and sees(first) == {REVIEW, "use teal"}, store)

    # Only the most recent chats are kept.
    for i in range(protocols.MAX_SAVED_CHATS):
        say(uuid.uuid4(), f"Brand rules: rule {i}")
    check("saved chats are capped", len(store[f"brand_rules:{SENDER}"]) == protocols.MAX_SAVED_CHATS)
    check("the oldest chat is dropped first", sees(first) == {REVIEW}, store)

    # Values saved by earlier versions are plain strings with no chat.
    store[f"last_review:{SENDER}"] = REVIEW
    store[f"brand_rules:{SENDER}"] = "use teal"
    for kind in ("reviews", "screenshots", "last_review_shots", "last_screenshot", "previews"):
        store.pop(f"{kind}:{SENDER}", None)  # these didn't exist in older versions
    check("data saved by an older version is ignored", sees(first) == set(), store)
