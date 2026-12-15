"""The reply checkers accept any wording that carries the facts and reject replies that don't,
and the agent delivers whatever the model says. No real network calls: the model is faked."""
import asyncio
import os
import sys
import uuid
from datetime import datetime, timezone
from unittest import mock

AGENT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "agent")
sys.path.insert(0, AGENT_DIR)

import protocols  # noqa: E402
import replies  # noqa: E402
from uagents_core.contrib.protocols.chat import (  # noqa: E402
    ChatMessage,
    Resource,
    ResourceContent,
    TextContent,
)

ok = 0


def check(name, cond, detail=""):
    global ok
    assert cond, f"FAIL {name}: {detail}"
    ok += 1
    print("PASS", name)


# --- The checkers ---
REWORDED_MENU = (
    f"Welcome! Upload a picture of your page (JPG or PNG, max {protocols.MAX_IMAGES_PER_MESSAGE} "
    "images at a time) and I'll critique it. Then ask me anything about it. Type \"Brand rules: ...\" to "
    "set your style, \"view brand rules\" to read it back, \"reset brand rules\" to start over. "
    f"You get {protocols.MAX_MODEL_CALLS_PER_HOUR} reviews an hour."
)
CANT_SEE = "I can't see the image you mentioned. Please attach a PNG or JPG screenshot."
check("reworded menu accepted", replies.is_help_menu(REWORDED_MENU), replies.missing_help_topics(REWORDED_MENU))
check("reworded greeting accepted", replies.greets(REWORDED_MENU) and replies.greets("👋 Hey!"))
check("reported failure rejected", not replies.is_help_menu(CANT_SEE) and not replies.greets(CANT_SEE))
check("menu without limits rejected",
      "hourly limit" in replies.missing_help_topics(REWORDED_MENU.rsplit("You get", 1)[0]))
for checker, good, bad in [
    (replies.says_image_missing, "Hmm, I didn't get a picture.", "Great picture!"),
    (replies.asks_for_screenshot, "Could you upload an image of it?", "The button is weak."),
    (replies.says_no_review, "There isn't an earlier review to look at.", "Here is your review."),
    (replies.says_failed, "Something went wrong, try again.", "Looks good."),
    (replies.says_rules_saved, "Got it, I've stored your brand rules.", "Nothing was saved: add brand rules."),
    (replies.says_no_rules, 'You have no rules yet. Send "Brand rules: ..."', "Your brand rules: teal"),
    (replies.says_rules_cleared, "Done, I removed your rules.", "Your brand rules: teal"),
]:
    check(f"{checker.__name__} accepts and rejects", checker(good) and not checker(bad))


# --- The agent, with a model that words things its own way ---
SESSION = uuid.UUID(int=1)  # one chat


class Ctx:
    session = SESSION

    def __init__(self, store):
        self.sent = []
        self.logger = mock.Mock()
        self.storage = mock.Mock(get=store.get, set=store.__setitem__, remove=store.pop)

    async def send(self, to, m):
        if type(m).__name__ == "ChatMessage":
            self.sent.append(m.text())


def say(message, store=None, attachments=()):
    protocols._model_calls.clear()  # the hourly limit is tested elsewhere
    ctx = Ctx({} if store is None else store)
    content = [TextContent(type="text", text=message), *attachments]
    asyncio.run(protocols.handle_message(
        ctx, "agent1carol",
        ChatMessage(timestamp=datetime.now(timezone.utc), msg_id=uuid.uuid4(), content=content)))
    check(f"one reply to {message[:40]!a}", len(ctx.sent) == 1, ctx.sent)
    return ctx.sent[0]


def completion(content):
    """What the OpenAI client returns."""
    return mock.Mock(choices=[mock.Mock(message=mock.Mock(content=content))])


model = mock.Mock()
with mock.patch.object(protocols.client.chat.completions, "create", model):
    # Help and greetings never depend on the model, however they are phrased.
    model.side_effect = AssertionError("the model must not be called")
    for phrase in ["help me", "I need help", "show me the help menu", "Get started", "How do I use this?",
                   "How do I attach a screenshot?", "What are your limits?", "@design-reviewer help"]:
        reply = say(phrase)
        check(f"menu for {phrase!r}", replies.is_help_menu(reply), replies.missing_help_topics(reply))
    for phrase in ["Hi", "Hi 👋", "👋", "👋🏽", "👋 Hello!", "Heyyy", "Hello?", "Hi, how are you?",
                   "@agent1qvm8sr62 Hi", "@agent1qvm8sr62, hello! What can you do?"]:
        reply = say(phrase)
        check(f"greeting and menu for {phrase!a}", replies.greets(reply) and replies.is_help_menu(reply), reply)
    check("mention on its own gets the menu", replies.is_help_menu(say("@agent1qvm8sr62")))

    # An image that never arrived: say so, and show how to send one, every time.
    for phrase in ["Review this landing page screenshot", "Here is my screenshot", "I've attached the mockup",
                   "I’ve just uploaded it", "[image]", "Did you get my screenshot?", "Here's the image again"]:
        for reply in (say(phrase), say("Hi, " + phrase)):
            check(f"image missing for {phrase!a}", replies.says_image_missing(reply)
                  and replies.is_help_menu(reply), reply)
        check(f"greeted too for {phrase!a}", replies.greets(reply))

    # Whatever the model says reaches the user unchanged, apart from surrounding space.
    model.side_effect = None
    for answer in ["Sure! Could you share a picture of it?", "- **CTA**: make it 48px tall\n- Darken the text",
                   "Elbette! Ekran görüntüsünü gönderir misin?", "```\nodd\n```", "x" * 5000]:
        model.return_value = completion(f"\n {answer} \n")
        check(f"model wording kept {answer[:20]!a}", say("what do you think of the hero?") == answer)

    # No usable answer: a helpful reply, never an empty one.
    for label, result in [("none", completion(None)), ("blank", completion(" \n ")), ("no choices", mock.Mock(choices=[]))]:
        model.return_value = result
        check(f"model returns {label}", replies.asks_for_screenshot(say("what do you think of the hero?")))
        check(f"model returns {label}, numbered fix", replies.says_no_review(say("explain fix 2"), 2))

    # A screen described in words reaches the model in full, even past the note limit.
    model.return_value = completion("From your description: darken the grey text.")
    described = ("Here is my screenshot: a hero with the headline 'Grow faster', a pale grey subheading, "
                 + "three feature cards, " * 25 + "and a small blue Sign up button at the bottom.")
    assert protocols.MAX_TEXT_CHARS < len(described) < protocols.MAX_DESCRIPTION_CHARS
    check("description answered", say(described) == "From your description: darken the grey text.")
    check("description sent in full", described in model.call_args.kwargs["messages"][1]["content"])

    # After a review, a message that mentions an image is still a follow-up.
    store = {"last_review:agent1carol": {str(SESSION): "1. Enlarge the CTA"}}
    model.return_value = completion("Make it 48px tall.")
    check("follow-up about an image", say("Rewrite the headline in this screenshot", store) == "Make it 48px tall.")
    check("follow-up has the review", "1. Enlarge the CTA" in model.call_args.kwargs["messages"][1]["content"])

    # An image that did arrive is reviewed, whatever the note says.
    model.return_value = completion("Strong page.")
    image = ResourceContent(type="resource", resource_id=uuid.uuid4(),
                            resource=Resource(uri="agent-storage://agentverse.ai/x", metadata={}))
    with mock.patch.object(protocols, "fetch_image_data_url", lambda i, it: "data:image/png;base64,AAAA"), \
         mock.patch.object(Ctx, "agent", mock.Mock(), create=True):
        check("attached image reviewed", say("Here is my screenshot", attachments=[image]) == "Strong page.")

# --- Messages that only look like a missing image ---
for message in ["How many screenshots can I send at once?", "What makes a good hero image?",
                "Review my landing page", "Review this: https://example.com", "Can I send you a screenshot?",
                "Here is my screenshot: white page with a tiny red button"]:
    check(f"not a bare image claim {message!r}", not protocols.is_bare_image_claim(message))
check("hi-fi is not a greeting", protocols.split_greeting("hi-fi wireframe tips") == (False, "hi-fi wireframe tips"))

print(f"\nAll {ok} checks passed.")
