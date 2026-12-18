"""The agent's side of exports: the model starts one, the action list is written, the
screenshots are uploaded and the links arrive as a second message. The export service,
storage and the model are faked: no network calls."""
import asyncio
import json
import pathlib
import sys
import uuid
from datetime import datetime, timezone
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "fetch-agent"))

import export_client  # noqa: E402
import protocols  # noqa: E402
from uagents_core.contrib.protocols.chat import (  # noqa: E402
    ChatMessage,
    Resource,
    ResourceContent,
    TextContent,
)

SENDER = "agent1exporter"
CHAT = uuid.UUID(int=7)
PNG = "data:image/png;base64,iVBORw0KGgo="
store, prompts, uploads, requests_made = {}, [], [], []
state = {"chat": "ACTION: none\nok", "list": "Summary.\n\n1. **Fix CTA**\n![Screenshot 1](screenshot:1)\n![Screenshot 9](screenshot:9)\n![Preview](preview:1)\n![Preview](preview:4)"}


def check(name, cond, detail=""):
    assert cond, f"FAIL {name}: {detail}"
    print("PASS", name)


class Ctx:
    def __init__(self):
        self.sent = []
        self.logger = mock.Mock()
        self.agent = mock.Mock()
        self.session = CHAT
        self.storage = mock.Mock(
            get=store.get,
            set=lambda k, v: store.__setitem__(k, json.loads(json.dumps(v))),
            remove=store.pop,
        )

    async def send(self, to, m):
        if type(m).__name__ == "ChatMessage":
            self.sent.append(m.text())


def fake_model(ctx, messages, **kwargs):
    prompts.append((json.dumps(messages), kwargs))
    return state["list"] if kwargs.get("max_tokens") == protocols.EXPORT_MAX_TOKENS else state["chat"]


def fake_upload(base, key, session, number, data, mime):
    if number in state.get("fail_uploads", ()):
        raise export_client.ExportError("upload failed: 500")
    uploads.append((base, key, session, number, data, mime))


def fake_export(base, key, payload, timeout=90):
    requests_made.append((base, key, payload))
    if state.get("export_error"):
        raise export_client.ExportError("export failed: 503")
    return {"pdf_url": "https://files.example/a.pdf", "zip_url": "https://files.example/a.zip",
            "expires_at": "x", "warnings": state.get("warnings", [])}


def shot():
    return ResourceContent(type="resource", resource_id=uuid.uuid4(), resource=Resource(uri="agent-storage://agentverse.ai/x", metadata={}))


def say(message, output="ACTION: none\nok", *attachments):
    protocols._model_calls.clear()
    state["chat"] = output
    ctx = Ctx()
    asyncio.run(protocols.handle_message(ctx, SENDER, ChatMessage(
        timestamp=datetime.now(timezone.utc), msg_id=uuid.uuid4(),
        content=[TextContent(type="text", text=message), *attachments])))
    return ctx.sent, prompts[-1][0]


ENV = dict(EXPORT_SERVICE_URL="https://export.example", EXPORT_API_KEY="secret-key")

with mock.patch.object(protocols, "call_model", fake_model), \
     mock.patch.object(protocols, "fetch_image_data_url", lambda i, item: PNG), \
     mock.patch.object(protocols, "fetch_stored_image", lambda i, rid: PNG), \
     mock.patch.object(export_client, "upload_screenshot", fake_upload), \
     mock.patch.object(export_client, "request_export", fake_export):

    # Without the service's address and key there is no export.
    sent, prompt = say("hi")
    check("model told export is not available", "Export status: not available" in prompt, prompt)
    sent, _ = say("export it", "ACTION: export | Landing\nOn it.")
    check("export unavailable: notice, not a promise", sent == [protocols.EXPORT_UNAVAILABLE_REPLY], sent)

    with mock.patch.object(protocols, "EXPORT_SERVICE_URL", ENV["EXPORT_SERVICE_URL"]), \
         mock.patch.object(protocols, "EXPORT_API_KEY", ENV["EXPORT_API_KEY"]):

        # The prompts tell the model an export is not a preview, and the review mentions it.
        sent, prompt = say("hi")
        check("model told an export is never a preview request",
              "never a preview request" in prompt and "NOT a preview" in prompt, prompt[:100])
        sent, prompt = say("", "ACTION: none\nreview", shot())
        check("review prompt mentions the export", "ask me to export this chat" in prompt, prompt)
        store.clear()
        sent, prompt = say("hi")
        check("model told there's nothing to export yet", "available, nothing to export yet" in prompt, prompt)
        sent, _ = say("export it", "ACTION: export | Landing\nOn it.")
        check("nothing to export: notice", sent == [protocols.EXPORT_NOTHING_REPLY], sent)

        # A chat with two screenshots, one review, one preview, and a request in the chat.
        a, b = shot(), shot()
        say("make the headline shorter", "ACTION: none\n1. Shorten the headline", a, b)
        store[f"previews:{SENDER}"] = {str(CHAT): [{"url": "https://eye.art/api/images/1", "screenshot": 2}]}
        say("also use teal for the button", "ACTION: none\nNoted: teal button.")
        sent, prompt = say("yes, export it", "ACTION: export | Landing page\nMaking your export now.")
        chat_prompt = prompts[-2][0]  # the last call wrote the list
        check("model told something can be exported", "available, something can be exported" in chat_prompt, chat_prompt)
        check("reply first, action line hidden", sent[0] == "Making your export now.", sent)
        check("links arrive as a second message", len(sent) == 2 and "https://files.example/a.pdf" in sent[1]
              and "https://files.example/a.zip" in sent[1] and "24 hours" in sent[1], sent)
        check("one upload per screenshot, numbered, with the image bytes",
              sorted(u[3] for u in uploads) == [1, 2] and all(u[4] == b"\x89PNG\r\n\x1a\n" and u[5] == "image/png" for u in uploads), uploads)
        check("uploads use the service address, key and one session id",
              {u[:2] for u in uploads} == {("https://export.example", "secret-key")} and len({u[2] for u in uploads}) == 1, uploads)
        base, key, payload = requests_made[-1]
        check("export request carries the same session id", payload["session"] == uploads[0][2], payload)
        check("title passed on", payload["title"] == "Landing page", payload)
        check("reviews kept per screenshot", set(payload["reviews"]) == {"1", "2"}, payload["reviews"])
        check("previews passed with their screenshot", payload["previews"] == [{"url": "https://eye.art/api/images/1", "screenshot": 2}], payload)
        check("only real image placements stay in the list",
              "screenshot:1" in payload["action_list"] and "screenshot:9" not in payload["action_list"]
              and "preview:1" in payload["action_list"] and "preview:4" not in payload["action_list"], payload["action_list"])
        check("sender is hashed, never sent", payload["client_id"] != SENDER and SENDER not in json.dumps(payload), payload)
        list_prompt, kwargs = [p for p in prompts if p[1].get("max_tokens") == protocols.EXPORT_MAX_TOKENS][-1]
        check("the list is written from the chat and the reviews",
              "make the headline shorter" in list_prompt and "use teal for the button" in list_prompt
              and "Shorten the headline" in list_prompt and "preview 1 (of screenshot 2)" in list_prompt, list_prompt)
        check("the list gets a longer timeout", kwargs.get("timeout") == protocols.EXPORT_MODEL_TIMEOUT_SECONDS, kwargs)
        check("sender is free for another export", SENDER not in protocols._exports_in_flight)

        # A screenshot that can't be uploaded is left out, and the user is told.
        uploads.clear()
        state["fail_uploads"] = {2}
        sent, _ = say("export again", "ACTION: export | Landing page\nMaking it.")
        check("failed upload: user told which one", "Screenshot 2 couldn't be included" in sent[1], sent)
        check("failed upload: its placement removed", "screenshot:2" not in requests_made[-1][2]["action_list"])
        state.pop("fail_uploads")

        # Service warnings reach the user.
        state["warnings"] = ["preview 1 stayed a link"]
        sent, _ = say("export", "ACTION: export | Landing page\nMaking it.")
        check("service warnings shown", "preview 1 stayed a link" in sent[1], sent)
        state["warnings"] = []

        # The service failing: a notice, and the sender is free again.
        state["export_error"] = True
        sent, _ = say("export", "ACTION: export | Landing page\nMaking it.")
        check("service failure: notice after the reply", sent == ["Making it.", protocols.EXPORT_FAILED_REPLY], sent)
        check("failure frees the sender", SENDER not in protocols._exports_in_flight)
        state.pop("export_error")

        # An empty list from the model is a failure too.
        state["list"] = ""
        sent, _ = say("export", "ACTION: export | Landing page\nMaking it.")
        check("empty action list: notice", sent[-1] == protocols.EXPORT_FAILED_REPLY, sent)

        # One at a time, and 5 an hour.
        protocols._exports_in_flight.add(SENDER)
        sent, _ = say("export", "ACTION: export | Landing page\nMaking it.")
        check("busy: notice", sent == [protocols.EXPORT_BUSY_REPLY], sent)
        protocols._exports_in_flight.discard(SENDER)
        protocols._export_calls.clear()
        state["list"] = "Summary."
        for _ in range(protocols.MAX_EXPORTS_PER_HOUR):
            say("export", "ACTION: export | Landing page\nMaking it.")
        sent, _ = say("export", "ACTION: export | Landing page\nMaking it.")
        check("over the hourly limit: notice", sent == [protocols.EXPORT_LIMIT_REPLY], sent)

    # The chat log is bounded.
    log = store[f"chat_log:{SENDER}"][str(CHAT)]
    check("chat log is capped", len(log) <= protocols.MAX_LOG_ENTRIES, len(log))

# The client itself.
check("https only", export_client.check_base_url("https://x.example/") == "https://x.example")
for bad in ("http://x.example", "ftp://x.example", "x.example", ""):
    try:
        export_client.check_base_url(bad)
        check(f"refuses {bad!r}", False)
    except export_client.ExportError:
        check(f"refuses {bad!r}", True)
check("local http allowed", export_client.check_base_url("http://127.0.0.1:8080") == "http://127.0.0.1:8080")
check("data url decoded", export_client.decode_data_url(PNG) == (b"\x89PNG\r\n\x1a\n", "image/png"))
check("session id is long enough", 22 <= len(export_client.new_session_id()) <= 64)

response = mock.Mock(status_code=401, json=lambda: {"error": "bad key"})
with mock.patch.object(export_client.requests, "post", return_value=response):
    try:
        export_client.request_export("https://x.example", "k", {})
        check("error status raises", False)
    except export_client.ExportError as exc:
        check("error status raises, with the reason", "401" in str(exc) and "bad key" in str(exc) and "k" != str(exc), str(exc))
response = mock.Mock(status_code=200, json=lambda: {"pdf_url": "https://f/a.pdf"})
with mock.patch.object(export_client.requests, "post", return_value=response):
    try:
        export_client.request_export("https://x.example", "k", {})
        check("reply without a zip link raises", False)
    except export_client.ExportError as exc:
        check("reply without a zip link raises", "zip_url" in str(exc), str(exc))

print("\nAll export flow checks passed.")
