"""Every screenshot in a chat is kept and numbered, per chat. Storage and the model
are faked: no network calls."""
import asyncio
import json
import pathlib
import sys
import uuid
from datetime import datetime, timezone
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "fetch-agent"))

import protocols  # noqa: E402
from config import MAX_SAVED_SCREENSHOTS  # noqa: E402
from uagents_core.contrib.protocols.chat import (  # noqa: E402
    ChatMessage,
    Resource,
    ResourceContent,
    TextContent,
)

SENDER = "agent1shots"
CHAT, OTHER_CHAT = uuid.UUID(int=1), uuid.UUID(int=2)
store, prompts = {}, []


def check(name, cond, detail=""):
    assert cond, f"FAIL {name}: {detail}"
    print("PASS", name)


class Ctx:
    def __init__(self, session):
        self.session = session
        self.logger = mock.Mock()
        self.agent = mock.Mock()
        self.storage = mock.Mock(
            get=store.get,
            set=lambda k, v: store.__setitem__(k, json.loads(json.dumps(v))),
            remove=store.pop,
        )

    async def send(self, to, m):
        pass


def fake_model(ctx, messages):
    prompts.append(json.dumps(messages))
    return f"ACTION: none\nreview number {len(prompts)}"


def shot(uri="agent-storage://agentverse.ai/x"):
    return ResourceContent(type="resource", resource_id=uuid.uuid4(), resource=Resource(uri=uri, metadata={}))


def say(message, *attachments, session=CHAT):
    protocols._model_calls.clear()
    ctx = Ctx(session)
    asyncio.run(protocols.handle_message(ctx, SENDER, ChatMessage(
        timestamp=datetime.now(timezone.utc), msg_id=uuid.uuid4(),
        content=[TextContent(type="text", text=message), *attachments])))
    return prompts[-1]


def kept(session=CHAT):
    return (store.get(f"screenshots:{SENDER}") or {}).get(str(session))


with mock.patch.object(protocols, "call_model", fake_model), \
     mock.patch.object(protocols, "fetch_image_data_url",
                       lambda i, item: "data:image/png;base64,AA==" if "agent-storage" in item.resource.uri else item.resource.uri):
    a, b, c = shot(), shot(), shot()

    prompt = say("hi")
    check("nothing kept at first", "Screenshots kept in this chat: none" in prompt, prompt)

    prompt = say("", a)
    check("first screenshot kept", kept() == [str(a.resource_id)], store)
    check("review told it is screenshot 1", "image 1 is screenshot 1" in prompt, prompt)

    prompt = say("", b, c)
    check("later screenshots are appended in order", kept() == [str(x.resource_id) for x in (a, b, c)], kept())
    check("review told the numbers", "image 1 is screenshot 2; image 2 is screenshot 3" in prompt, prompt)

    prompt = say("how do I fix number 1 in screenshot 2?")
    check("follow-up knows the count and what the review covered",
          "kept in this chat: 3, numbered 1 to 3" in prompt and "screenshots 2, 3" in prompt, prompt)

    # The same screenshot sent again keeps its number and is not duplicated.
    prompt = say("", b)
    check("re-sent screenshot keeps its number", "image 1 is screenshot 2" in prompt and len(kept()) == 3, (prompt, kept()))

    # A web link can't be exported: it gets no number and isn't kept.
    link = shot("https://example.com/shot.png")
    prompt = say("", link)
    check("linked image gets no number and is not kept", "is screenshot" not in prompt and len(kept()) == 3, (prompt, kept()))

    # Each review is kept under its screenshot numbers, so follow-ups can use older ones.
    saved = store[f"reviews:{SENDER}"][str(CHAT)]
    check("reviews kept per screenshot number",
          set(saved) == {"1", "2", "3"} and saved["2"] != saved["1"] and saved["2"] != saved["3"], saved)
    prompt = say("what about screenshot 1?")
    check("follow-up gets the earlier review of screenshot 1", saved["1"].split("\n")[-1] in prompt and "Review of screenshot 1" in prompt, prompt)

    # Another chat starts fresh.
    prompt = say("hi", session=OTHER_CHAT)
    check("new chat starts with none", "Screenshots kept in this chat: none" in prompt and kept(OTHER_CHAT) is None, prompt)
    say("", shot(), session=OTHER_CHAT)
    check("chats keep separate lists", len(kept(OTHER_CHAT)) == 1 and len(kept()) == 3, store)

    # At the limit, new screenshots are refused with a notice, and nothing is dropped.
    before = list(kept())
    while len(kept()) < MAX_SAVED_SCREENSHOTS:
        say("", shot())
    full = list(kept())
    calls = len(prompts)
    protocols._model_calls.clear()
    ctx = Ctx(CHAT)
    sent = []

    async def capture(to, m):
        if type(m).__name__ == "ChatMessage":
            sent.append(m.text())

    ctx.send = capture
    with mock.patch.object(protocols, "EXPORT_SERVICE_URL", "https://export.example"), \
         mock.patch.object(protocols, "EXPORT_API_KEY", "k"):
        asyncio.run(protocols.handle_message(ctx, SENDER, ChatMessage(
            timestamp=datetime.now(timezone.utc), msg_id=uuid.uuid4(),
            content=[TextContent(type="text", text=""), shot()])))
    check("over the limit: notice mentions the limit and export",
          sent == [protocols.SCREENSHOT_LIMIT_REPLY] and "export" in sent[0], sent)
    sent.clear()
    asyncio.run(protocols.handle_message(ctx, SENDER, ChatMessage(
        timestamp=datetime.now(timezone.utc), msg_id=uuid.uuid4(),
        content=[TextContent(type="text", text=""), shot()])))
    check("without an export service, the notice doesn't offer export",
          sent == [protocols.SCREENSHOT_LIMIT_NO_EXPORT_REPLY] and "export" not in sent[0], sent)
    check("over the limit: no review, nothing dropped or added", len(prompts) == calls and kept() == full, kept())
    check("earlier screenshots still first", kept()[: len(before)] == before)
    # Re-sending one already kept still works, and text-only messages still work.
    say("", shot.__globals__["a"])
    check("a kept screenshot can still be re-sent", len(prompts) == calls + 1, len(prompts))
    say("how do I fix number 1?")
    check("text still answered when full", len(prompts) == calls + 2)

    # A preview's link is kept with the screenshot it was made from.
    import eye_art  # noqa: E402
    ids = kept()
    store[f"last_screenshot:{SENDER}"] = {str(CHAT): ids[1]}
    with mock.patch.object(protocols, "fetch_stored_image", lambda i, rid: "data:image/png;base64,AA=="), \
         mock.patch.object(protocols.eye_art, "edit_image", lambda image, instr, deadline: "https://eye.art/api/images/abc"):
        asyncio.run(protocols.make_preview(Ctx(CHAT), SENDER, ids[1], "make it teal"))
    check("preview link kept with its screenshot number",
          store[f"previews:{SENDER}"][str(CHAT)] == [{"url": "https://eye.art/api/images/abc", "screenshot": 2}], store.get(f"previews:{SENDER}"))

print("\nAll screenshot checks passed.")
