"""Every conversational message is answered by the model, in its own words, and the model
decides when brand rules are saved or cleared. The model is faked: no network calls."""
import asyncio
import pathlib
import sys
import uuid
from datetime import datetime, timezone
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "fetch-agent"))

import protocols  # noqa: E402
from uagents_core.contrib.protocols.chat import (  # noqa: E402
    ChatMessage,
    Resource,
    ResourceContent,
    TextContent,
)

SENDER = "agent1carol"
SESSION = uuid.UUID(int=1)  # one chat
RULES, REVIEW = f"brand_rules:{SENDER}", f"last_review:{SENDER}"
store = {}
model = mock.Mock()


class Ctx:
    session = SESSION

    def __init__(self):
        self.sent = []
        self.logger = mock.Mock()
        self.agent = mock.Mock()
        self.storage = mock.Mock(get=store.get, set=store.__setitem__, remove=store.pop)

    async def send(self, to, m):
        if type(m).__name__ == "ChatMessage":
            self.sent.append(m.text())


def say(message, output, *attachments):
    """Send a message the model answers with output; returns the reply and what the model saw."""
    protocols._model_calls.clear()  # the hourly limit is tested elsewhere
    model.reset_mock()
    model.return_value = mock.Mock(choices=[mock.Mock(message=mock.Mock(content=output))])
    ctx = Ctx()
    asyncio.run(protocols.handle_message(ctx, SENDER, ChatMessage(
        timestamp=datetime.now(timezone.utc), msg_id=uuid.uuid4(),
        content=[TextContent(type="text", text=message), *attachments])))
    assert len(ctx.sent) == 1, ctx.sent
    assert model.call_count == 1, f"{message!r} must be answered by the model"
    system, user = model.call_args.kwargs["messages"]
    return ctx.sent[0], system["content"], str(user["content"])


def check(name, cond, detail=""):
    assert cond, f"FAIL {name}: {detail}"
    print("PASS", name)


def screenshot():
    return ResourceContent(type="resource", resource_id=uuid.uuid4(),
                           resource=Resource(uri="agent-storage://agentverse.ai/x", metadata={}))


with mock.patch.object(protocols.client.chat.completions, "create", model), \
     mock.patch.object(protocols, "fetch_image_data_url", lambda i, a: "data:image/png;base64,AA=="):

    # No phrase has a canned answer: the message reaches the model, and its words reach the user.
    for message in ["hi", "👋", "help", "What can you do?", "brand rules", "show brand rules",
                    "what are my brand rules?", "clear brand rules", "Here is my screenshot",
                    "how do I fix number 2?", "Brand rules:", "what's the weather?"]:
        reply, _, prompt = say(message, "ACTION: none\nIn my own words.")
        check(f"model answers {message!a}", reply == "In my own words." and message in prompt, (reply, prompt))
    check("nothing saved without an action (besides the chat log)", set(store) <= {f"chat_log:{k.split(':')[1]}" for k in store}, store)
    _, _, prompt = say("@agent1qvm8sr62, show my rules", "ACTION: none\nok")
    check("mention removed", "agent1qvm8sr62" not in prompt and "show my rules" in prompt, prompt)
    say("@design-reviewer", "ACTION: none\nHello!")

    # Saving, seeing, changing and clearing brand rules, in any wording.
    reply, system, _ = say("we're a teal brand, we use Inter. keep that in mind",
                           "ACTION: save_brand_rules | teal #0F766E, Inter\nNoted for this chat.")
    check("rules saved", store[RULES] == {str(SESSION): "teal #0F766E, Inter"}, store)
    check("action line hidden", reply == "Noted for this chat.", reply)
    _, system, _ = say("brand rules", "ACTION: none\nteal #0F766E, Inter")
    check("model sees the saved rules", "teal #0F766E, Inter" in system, system)
    say("make it navy instead", "**ACTION: save_brand_rules** | #1E3A8A, Inter\n\nUpdated.")
    check("rules changed, despite markdown on the action", store[RULES] == {str(SESSION): "#1E3A8A, Inter"}, store)
    say("forget my brand", "Done.\nACTION: clear_brand_rules")
    check("rules cleared, action on the last line", RULES not in store, store)
    say("clear them again", "ACTION: clear_brand_rules\nThere were none.")

    # Output that doesn't follow the format.
    for output, expected in [
        ("No action line here.", "No action line here."),
        ("ACTION: none Same line reply.", "Same line reply."),
        ("ACTION: none\n- **CTA**: 48px tall\n- Darker text", "- **CTA**: 48px tall\n- Darker text"),
        ("ACTION: none\nCall to action: make it bigger.", "Call to action: make it bigger."),
    ]:
        reply, _, _ = say("thoughts?", output)
        check(f"tolerates {output[:30]!r}", reply == expected, reply)
    for output in [None, " \n ", "ACTION: none", "ACTION: save_brand_rules | teal", "ACTION: save_brand_rules\nSaved!"]:
        reply, _, _ = say("save this", output)
        check(f"unusable output {output!r}: error, nothing saved",
              reply == protocols.ERROR_REPLY and RULES not in store, (reply, store))

    # A long message reaches the model in full.
    described = "A hero, a pale subheading, " + "three feature cards, " * 40 + "a small blue button at the bottom."
    assert 500 < len(described) < protocols.MAX_TEXT_CHARS
    check("description sent in full", described in say(described, "ACTION: none\nok")[2])

    # A review is saved without the action line, and follow-ups get it.
    reply, _, prompt = say("Brand rules: navy", "ACTION: save_brand_rules | navy\n1. Enlarge the CTA", screenshot())
    check("review with rules: both saved", reply == "1. Enlarge the CTA"
          and store[REVIEW] == {str(SESSION): "1. Enlarge the CTA"}
          and store[RULES] == {str(SESSION): "navy"}, store)
    check("review has the checklist and note", "checklist" in prompt and "Brand rules: navy" in prompt, prompt)
    _, system, prompt = say("the second one?", "ACTION: none\nok")
    check("follow-up has the review and rules", "1. Enlarge the CTA" in prompt and "navy" in system)
    say("again", None, screenshot())
    check("failed review keeps the last one", store[REVIEW] == {str(SESSION): "1. Enlarge the CTA"}, store)

# Facts the model needs to answer questions about the agent.
for fact in (f"up to {protocols.MAX_IMAGES_PER_MESSAGE} per message", f"{protocols.MAX_MODEL_CALLS_PER_HOUR} messages per hour",
             "PNG or JPG", "only within this chat"):
    check(f"model knows {fact!r}", fact in protocols.SYSTEM_PROMPT)
