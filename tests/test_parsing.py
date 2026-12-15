"""Message parsing: fix numbers, brand rules inside a message, and help questions.

Mirrors the cases in the asi_one_server_tests CSVs that do not need the model."""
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
from uagents_core.contrib.protocols.chat import ChatMessage, TextContent  # noqa: E402

ok = 0


def check(name, cond, detail=""):
    global ok
    assert cond, f"FAIL {name}: {detail}"
    ok += 1
    print("PASS", name)


# --- Which numbered fix a message is about ---
FIX_NUMBERS = {
    "how do I fix number 2?": 2,
    "Explain fix 3 in more detail": 3,
    "Can you give more detail on the third fix?": 3,
    "#2 please": 2,
    "what about item two": 2,
    "the 1st issue": 1,
    "the second one": 2,
    "Explain fix 7": 7,
    "point 3": 3,
    # Not fix numbers: colors, counts, plain questions.
    "Brand rules: #0056b3, Roboto": None,
    "navy #1E3A8A, Lato": None,
    "primary #333": None,
    "my 2 pages look off": None,
    "why is the button weak": None,
    "rewrite the headline": None,
}
for message, expected in FIX_NUMBERS.items():
    got = protocols.extract_fix_number(message)
    check(f"fix number in {message!r}", got == expected, got)

# --- Brand rules found anywhere, split from the rest of the request ---
SPLITS = {
    "Brand rules: primary color #0056b3, Roboto font, concise language":
        ("primary color #0056b3, Roboto font, concise language", ""),
    "BRAND RULES: secondary color #F59E0B, headings in Poppins, playful tone":
        ("secondary color #F59E0B, headings in Poppins, playful tone", ""),
    "Brand rules: #0056b3, Roboto, concise language. How do I fix number 2?":
        ("#0056b3, Roboto, concise language.", "How do I fix number 2?"),
    "Fix number 2 using my brand rules: #0056b3, Roboto font, concise language":
        ("#0056b3, Roboto font, concise language", "Fix number 2"),
    "Brand rules: #0056b3, Roboto, concise language - now fix number 2":
        ("#0056b3, Roboto, concise language", "now fix number 2"),
    "Here are my brand rules: teal #0F766E, Inter, friendly tone":
        ("teal #0F766E, Inter, friendly tone", ""),
    "Brand rules:": ("", ""),
    "Brand rules: navy. Why is the button weak?": ("navy.", "Why is the button weak?"),
    "Brand rule: navy": ("navy", ""),
}
for message, expected in SPLITS.items():
    got = protocols.split_brand_rules(message)
    check(f"brand rules split {message!r}", got == expected, got)
for message in ["show brand rules", "what are brand rules?", "rewrite the headline"]:
    check(f"no brand rules in {message!r}", protocols.split_brand_rules(message) is None)

# --- Questions about the agent itself get the help menu ---
def is_help(message):
    command = protocols.normalize_command(message)
    return command in protocols.HELP_COMMANDS or bool(protocols.HELP_PATTERN.fullmatch(command))


for message in ["help", "menu", "What can you do?", "How does this work?",
                "Tell me what you were created to do", "What is your purpose?", "Who are you?",
                "what are you for", "Can you tell me what this agent does?", "What does this bot do?",
                "How can you help me?", "Tell me about yourself", "introduce yourself",
                "What were you built to do exactly?", "tell me what you can do"]:
    check(f"help: {message!r}", is_help(message))
for message in ["What is this button for?", "what can you do about the button?",
                "what do you think of the hero?", "how do I fix number 2?",
                "What makes a good call-to-action button?", "rewrite the headline"]:
    check(f"not help: {message!r}", not is_help(message))


# --- End to end, without the model: brand rules replies and storage ---
class Store(dict):
    def remove(self, k):
        self.pop(k, None)


SESSION = uuid.UUID(int=1)  # one chat


class Ctx:
    session = SESSION

    def __init__(self, store):
        self.sent = []
        self.logger = mock.Mock()
        self.storage = mock.Mock(get=store.get, set=store.__setitem__, remove=store.remove)

    async def send(self, to, m):
        if type(m).__name__ == "ChatMessage":
            self.sent.append(m.text())


store = Store()


def say(message):
    ctx = Ctx(store)
    m = ChatMessage(timestamp=datetime.now(timezone.utc), msg_id=uuid.uuid4(),
                    content=[TextContent(type="text", text=message)])
    asyncio.run(protocols.handle_message(ctx, "agent1bob", m))
    return ctx.sent[-1]


def saved_and_asks(reply):
    return replies.says_rules_saved(reply) and replies.asks_for_screenshot(reply)


key = "brand_rules:agent1bob"
calls = []
with mock.patch.object(protocols, "call_model", lambda c, m: calls.append(m) or "MODEL"):
    check("rules alone ask for a screenshot",
          saved_and_asks(say("Brand rules: primary color #0056b3, Roboto font, concise language")))
    check("show shows them", "primary color #0056b3, Roboto font, concise language" in say("show brand rules"))
    check("empty rules: nothing saved", replies.says_nothing_saved(say("Brand rules:"))
          and store[key][str(SESSION)] == "primary color #0056b3, Roboto font, concise language")
    say("Hi, Brand rules: navy #1E3A8A, Lato font, formal tone")
    check("greeting + rules saved without the greeting", store[key][str(SESSION)] == "navy #1E3A8A, Lato font, formal tone")
    check("rules not at the start are saved",
          saved_and_asks(say("Here are my brand rules: teal #0F766E, Inter, friendly tone")) and store[key][str(SESSION)] == "teal #0F766E, Inter, friendly tone")
    check("rule commands used no model calls", calls == [])
    reply = say("Fix number 2 using my brand rules: #0056b3, Roboto font, concise language")
    check("rules + fix request: saved without the request, request answered",
          replies.says_rules_saved(reply) and reply.endswith("MODEL")
          and store[key][str(SESSION)] == "#0056b3, Roboto font, concise language"
          and "Fix number 2" in calls[-1][1]["content"], (reply, store))
    store[key] = {str(SESSION): "x"}
    check("too-long rules refused, old rules kept",
          replies.says_rules_too_long(say("Brand rules: " + "y" * (protocols.MAX_BRAND_RULES_CHARS + 1))) and store[key][str(SESSION)] == "x")
    check("clear", replies.says_rules_cleared(say("clear brand rules")) and key not in store)

# The no-review prompt tells the model the limits, so it can answer questions about them.
with mock.patch.object(protocols, "call_model", lambda c, m: calls.append(m) or "MODEL"):
    protocols._model_calls.clear()
    say("How many screenshots can I send at once?")
    prompt = calls[-1][1]["content"]
    check("no-review prompt states the limits",
          not {"screenshot limit", "hourly limit"} & set(replies.missing_help_topics(prompt)), prompt)

print(f"\nAll {ok} checks passed.")
