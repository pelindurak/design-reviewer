""""After" previews: offered after a review, made by Eye.Art when the model decides
the user asked, and sent as a second message. Eye.Art, storage and the model are
faked: no network calls."""
import asyncio
import io
import json
import pathlib
import sys
import uuid
from datetime import datetime, timezone
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "fetch-agent"))

import eye_art  # noqa: E402
import protocols  # noqa: E402
from uagents_core.contrib.protocols.chat import (  # noqa: E402
    ChatMessage,
    Resource,
    ResourceContent,
    TextContent,
)

SENDER = "agent1erin"
CHAT, OTHER_CHAT = uuid.UUID(int=1), uuid.UUID(int=2)
SHOT = "data:image/png;base64,AA=="
URL = "https://eye.art/api/images/895d38ac-36ad-4fc5-8533-ccbaa1b773e5"
store = {}
model_output = ["ACTION: none\nok"]
prompts = []
edits = []


def check(name, cond, detail=""):
    assert cond, f"FAIL {name}: {detail}"
    print("PASS", name)


class Ctx:
    def __init__(self, session=CHAT):
        self.session = session
        self.sent = []
        self.logger = mock.Mock()
        self.agent = mock.Mock()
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
    return model_output[0]


def screenshot(uri="agent-storage://agentverse.ai/x"):
    return ResourceContent(type="resource", resource_id=uuid.uuid4(), resource=Resource(uri=uri, metadata={}))


async def _say(ctx, message, attachments):
    await protocols.handle_message(ctx, SENDER, ChatMessage(
        timestamp=datetime.now(timezone.utc), msg_id=uuid.uuid4(),
        content=[TextContent(type="text", text=message), *attachments]))


def say(message, output="ACTION: none\nok", *attachments, session=CHAT):
    """Send one message; returns every message the user got, and the model's prompt."""
    protocols._model_calls.clear()
    model_output[0] = output
    ctx = Ctx(session)
    asyncio.run(_say(ctx, message, attachments))
    return ctx.sent, prompts[-1]


def fake_edit(image, instructions, deadline):
    edits.append((image, instructions))
    return URL


def saved_screenshot(session=CHAT):
    return (store.get(f"last_screenshot:{SENDER}") or {}).get(str(session))


with mock.patch.object(protocols, "call_model", fake_model), \
     mock.patch.object(protocols, "fetch_image_data_url", lambda i, item: SHOT if "agent-storage" in item.resource.uri else item.resource.uri), \
     mock.patch.object(protocols, "fetch_stored_image", lambda i, rid: SHOT if rid == saved_screenshot() else "wrong"), \
     mock.patch.object(protocols.eye_art, "edit_image", fake_edit):

    # Before any screenshot, there's nothing to preview.
    sent, prompt = say("show me a preview", "ACTION: none\nPlease attach a screenshot first.")
    check("no screenshot: model is told", "Screenshot available for a preview: no" in prompt, prompt)
    sent, _ = say("make the preview", "ACTION: make_preview | Make the button teal\nOn its way!")
    check("no screenshot: notice instead of a promise", sent == [protocols.PREVIEW_NO_SCREENSHOT_REPLY] and not edits, sent)

    # A review of a stored screenshot offers a preview and keeps the screenshot.
    shot = screenshot()
    sent, prompt = say("", "ACTION: none\n1. Make the button teal\nWant a preview? (Eye.Art)", shot)
    check("review offers a preview, mentioning Eye.Art",
          "preview of this screen" in prompt and "Eye.Art" in prompt and "30 days" in prompt, prompt)
    # The chat's closing lines stay in the message but are not part of the saved review.
    body, full = protocols.split_ending("Verdict: ok.\n\n<<<ending>>>\nWant a preview? (Eye.Art)\nAsk me anything about this review.")
    check("ending marker splits the review from the closing lines", body == "Verdict: ok." and full.endswith("Ask me anything about this review.") and "<<<" not in full, (body, full))
    body, full = protocols.split_ending("Verdict: ok.\nWhat works: x.\n\nWant a preview? (Eye.Art)\nAsk me anything about this review.\nYou can also ask me to export this chat.")
    check("without a marker the closing lines are still cut from the saved review", body == "Verdict: ok.\nWhat works: x." and "export this chat" in full, (body, full))
    check("a reply with no closing lines is kept whole", protocols.split_ending("Verdict: fine.") == ("Verdict: fine.", "Verdict: fine."))
    check("review screenshot saved", saved_screenshot() == str(shot.resource_id), store)
    check("review saved", store[f"last_review:{SENDER}"][str(CHAT)].startswith("1. Make"), store)

    # Saying yes: the model's reply first, then the image as its own message.
    sent, prompt = say("yes please", "ACTION: make_preview | Button: solid teal #0F766E, white text. Keep everything else exactly the same.\nMaking your preview now.")
    check("model knows a preview is possible", "Screenshot available for a preview: yes" in prompt, prompt)
    check("reply first, action line hidden", sent[0] == "Making your preview now.", sent)
    check("preview sent as a second message", len(sent) == 2 and URL in sent[1] and f"![" in sent[1], sent)
    check("Eye.Art got the stored screenshot and the model's instructions",
          edits[-1] == (SHOT, "Button: solid teal #0F766E, white text. Keep everything else exactly the same."), edits)

    # The model asking for a preview without instructions is an error, not a promise.
    edits.clear()
    sent, _ = say("yes", "ACTION: make_preview\nMaking it!")
    check("no instructions: error, no preview", sent == [protocols.ERROR_REPLY] and not edits, sent)

    # Eye.Art failing: the user hears about it, and can ask again.
    with mock.patch.object(protocols.eye_art, "edit_image", side_effect=eye_art.PreviewError("job failed")):
        sent, _ = say("yes", "ACTION: make_preview | Button teal\nMaking it.")
    check("failure notice after the reply", sent == ["Making it.", protocols.PREVIEW_FAILED_REPLY], sent)
    check("failure frees the sender", SENDER not in protocols._previews_in_flight)

    # One preview at a time per sender.
    async def busy():
        release = asyncio.Event()

        async def slow_preview(ctx, sender, shot_id, instructions):
            await release.wait()
            protocols._previews_in_flight.discard(sender)

        with mock.patch.object(protocols, "make_preview", slow_preview):
            first, second = Ctx(), Ctx()
            model_output[0] = "ACTION: make_preview | Button teal\nMaking it."
            running = asyncio.create_task(protocols.handle_message(first, SENDER, ChatMessage(
                timestamp=datetime.now(timezone.utc), msg_id=uuid.uuid4(), content=[TextContent(type="text", text="yes")])))
            while SENDER not in protocols._previews_in_flight:
                await asyncio.sleep(0)
            await protocols.handle_message(second, SENDER, ChatMessage(
                timestamp=datetime.now(timezone.utc), msg_id=uuid.uuid4(), content=[TextContent(type="text", text="again")]))
            release.set()
            await running
        return second.sent

    protocols._preview_calls.clear()
    check("second preview while one is running: busy", asyncio.run(busy()) == [protocols.PREVIEW_BUSY_REPLY])

    # Hourly limit per sender.
    protocols._preview_calls.clear()
    for _ in range(protocols.MAX_PREVIEWS_PER_HOUR):
        say("yes", "ACTION: make_preview | Button teal\nMaking it.")
    sent, _ = say("yes", "ACTION: make_preview | Button teal\nMaking it.")
    check("over the hourly preview limit", sent == [protocols.PREVIEW_LIMIT_REPLY], sent)
    protocols._preview_calls.clear()

    # A new chat has no screenshot; the first chat keeps its own.
    sent, prompt = say("preview?", "ACTION: none\nAttach one first.", session=OTHER_CHAT)
    check("new chat: no screenshot", "Screenshot available for a preview: no" in prompt, prompt)
    check("first chat keeps its screenshot", saved_screenshot() == str(shot.resource_id), store)

    # A screenshot that came only as a link can't be previewed, and replaces the old one.
    sent, prompt = say("", "ACTION: none\n1. Fix the logo", screenshot("https://example.com/shot.png"))
    check("linked screenshot: no preview offered", "offer a preview" not in prompt
          and "Screenshot available for a preview: no" in prompt, prompt)
    check("linked screenshot: older one forgotten", saved_screenshot() is None, store)

# The model knows the preview facts it may be asked about.
for fact in ("Eye.Art", "30 days", "separate message", f"up to {protocols.MAX_PREVIEWS_PER_HOUR} per hour"):
    check(f"model knows {fact!r}", fact in protocols.SYSTEM_PROMPT)


# --- The Eye.Art client, with HTTP faked ---------------------------------------
class Response(io.BytesIO):
    def __init__(self, data, content_type="application/json"):
        super().__init__(data.encode())
        self.headers = {"Content-Type": content_type}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def rpc(result):
    return json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"structuredContent": result}})


def run_client(responses, deadline=150):
    sent = []

    def urlopen(request, timeout):
        sent.append(json.loads(request.data))
        assert request.full_url == eye_art.ENDPOINT and timeout <= 30
        return responses.pop(0)

    with mock.patch.object(eye_art.urllib.request, "urlopen", urlopen), \
         mock.patch.object(eye_art, "_sleep", lambda s: None):
        return eye_art.edit_image(SHOT, "x" * 5000, deadline), sent


url, sent = run_client([
    Response(rpc({"status": "queued", "jobId": "job123"})),
    Response(rpc({"status": "running", "jobId": "job123"})),
    Response("event: message\ndata: " + rpc({"status": "complete", "images": [{"url": "/api/images/abc"}]}) + "\n\n", "text/event-stream"),
])
check("client polls until complete, reading streamed replies", url == "https://eye.art/api/images/abc", url)
check("client sends the image and a capped prompt",
      sent[0]["params"]["name"] == "eye_art_edit_image" and sent[0]["params"]["arguments"]["imageDataUrl"] == SHOT
      and len(sent[0]["params"]["arguments"]["prompt"]) == eye_art.MAX_PROMPT_CHARS
      and sent[1]["params"] == {"name": "eye_art_image_status", "arguments": {"jobId": "job123"}}, sent)

for name, responses in [
    ("failed job", [Response(rpc({"status": "queued", "jobId": "j1"})), Response(rpc({"status": "failed", "jobId": "j1"}))]),
    ("tool error", [Response(json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"isError": True, "content": []}}))]),
    ("protocol error", [Response(json.dumps({"jsonrpc": "2.0", "id": 1, "error": {"code": -32602}}))]),
    ("no job id", [Response(rpc({"status": "queued"}))]),
    ("image on another host", [Response(rpc({"status": "complete", "images": [{"url": "https://evil.example/x.png"}]}))]),
    ("unreadable reply", [Response("<html>")]),
]:
    try:
        run_client(responses)
        check(name, False, "no error")
    except eye_art.PreviewError:
        check(f"client: {name} raises PreviewError", True)

with mock.patch.object(eye_art.time, "monotonic", side_effect=[0, 0, 200]):
    try:
        run_client([Response(rpc({"status": "queued", "jobId": "j1"})), Response(rpc({"status": "running", "jobId": "j1"}))], deadline=150)
        check("deadline", False, "no error")
    except eye_art.PreviewError as exc:
        check("client: gives up after the deadline", "150" in str(exc), exc)

print("\nAll preview checks passed.")
