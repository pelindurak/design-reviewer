import asyncio
import re
import time
from collections import OrderedDict, deque
from datetime import datetime, timezone
from uuid import uuid4

from openai import OpenAI
from uagents import Context, Protocol
from uagents_core.contrib.protocols.chat import (
    ChatAcknowledgement,
    ChatMessage,
    ResourceContent,
    TextContent,
    chat_protocol_spec,
)

from config import (
    API_KEY,
    BASE_URL,
    MAX_BRAND_RULES_CHARS,
    MAX_IMAGES_PER_MESSAGE,
    MAX_MODEL_CALLS_PER_HOUR,
    MAX_TEXT_CHARS,
    MAX_TOKENS,
    MAX_TRACKED_SENDERS,
    MODEL,
    REPLY_DEADLINE_SECONDS,
    REQUEST_TIMEOUT_SECONDS,
)
from http_client import fetch_image_data_url, track_usage

protocol = Protocol(spec=chat_protocol_spec)

# OpenAI-compatible client pointed at ASI:One. max_retries=0 and the short
# timeout keep the full reply inside the 20-second budget.
client = OpenAI(
    api_key=API_KEY or "unset",
    base_url=BASE_URL,
    timeout=REQUEST_TIMEOUT_SECONDS,
    max_retries=0,
)

FOLLOWUP_PATTERN = re.compile(
    r"(?:how do i fix|fix|explain|more detail|detail)[^0-9]{0,40}?(\d+)",
    re.IGNORECASE,
)
NO_IMAGE_REPLY = (
    "Please attach a screenshot (PNG or JPG) of the landing page or app screen you'd like "
    'reviewed. You can also send brand rules in a message starting with "Brand rules:", '
    'or say "help" to see everything I can do.'
)
NO_REVIEW_YET_REPLY = (
    "I don't have a saved review for you yet — send a screenshot first and I'll review it."
)
ERROR_REPLY = "Sorry — the review failed or timed out. Please try sending the screenshot again."
RATE_LIMIT_REPLY = (
    f"You've reached the limit of {MAX_MODEL_CALLS_PER_HOUR} reviews and follow-ups per "
    "hour. Please try again a bit later."
)
BRAND_RULES_TOO_LONG_REPLY = (
    f"Those brand rules are too long — please keep them under {MAX_BRAND_RULES_CHARS} "
    "characters. Nothing was saved."
)
ATTACHMENT_UNREADABLE_REPLY = (
    "I couldn't open that attachment. Please send a PNG or JPG screenshot under 2 MB."
)
HELP_REPLY = f"""**Design Reviewer** — a fast second pair of eyes on your screens.

- **Get a review:** attach a screenshot (PNG or JPG) of a landing page or app screen. Add a note if you like, e.g. "mobile signup page".
- **Ask follow-ups:** after a review, ask anything — "how do I fix number 2?", "rewrite the headline", "why is the button weak?"
- **Brand rules:** send "Brand rules: …" (colors, fonts, tone) and every review follows them. "Show brand rules" or "clear brand rules" to manage them.

Up to {MAX_IMAGES_PER_MESSAGE} screenshots per message, {MAX_MODEL_CALLS_PER_HOUR} reviews and follow-ups per hour."""
NO_BRAND_RULES_REPLY = 'No brand rules saved. Send a message starting with "Brand rules:" to add some.'
BRAND_RULES_CLEARED_REPLY = "Your brand rules are cleared."

# Short commands, matched on the message lowercased with punctuation removed.
HELP_COMMANDS = {
    "help", "start", "menu",
    "what can you do", "what do you do", "how does this work", "how do you work",
}
SHOW_BRAND_RULES_COMMANDS = {"show brand rules", "view brand rules", "my brand rules"}
CLEAR_BRAND_RULES_COMMANDS = {"clear brand rules", "delete brand rules", "reset brand rules"}

# A greeting at the start of a message ("Hi", "Hello there!", "Hey, rewrite the
# headline"). The reply opens with a greeting of its own; whatever follows the
# greeting is handled as usual, and a greeting alone gets the help menu.
GREETING_PATTERN = re.compile(
    r"^\s*(?:hi|hello|hey|hiya|howdy|greetings|good\s+(?:morning|afternoon|evening|day))\b"
    r"(?:[\s,!.:;\-]+(?:there|all|everyone|team|design\s+reviewer)\b)?[\s,!.:;\-]*",
    re.IGNORECASE,
)
GREETING_REPLY = "Hi there! 👋"


def split_greeting(text: str) -> tuple[bool, str]:
    """(True, rest of the message) if text starts with a greeting, else (False, text)."""
    match = GREETING_PATTERN.match(text)
    if not match:
        return False, text
    return True, text[match.end():].strip()


def normalize_command(text: str) -> str:
    return " ".join(re.sub(r"[^a-z ]", " ", text.lower()).split())

# Model-call timestamps per sender, most recently active last. In memory only:
# it resets when the agent restarts, which is fine for an hourly limit.
_model_calls: "OrderedDict[str, deque[float]]" = OrderedDict()


def allow_model_call(sender: str) -> bool:
    """Record a model call for sender; False if they are over the hourly limit."""
    now = time.monotonic()
    calls = _model_calls.pop(sender, None) or deque()
    while calls and now - calls[0] > 3600:
        calls.popleft()
    allowed = len(calls) < MAX_MODEL_CALLS_PER_HOUR
    if allowed:
        calls.append(now)
    _model_calls[sender] = calls
    while len(_model_calls) > MAX_TRACKED_SENDERS:
        _model_calls.popitem(last=False)
    return allowed

SYSTEM_PROMPT = (
    "You are Design Reviewer, a senior product designer. You review screenshots of landing "
    "pages and app screens and give clear, specific design fixes. Always name the exact "
    "element, what is wrong with it, and the fix. Never give generic advice. Reply in plain "
    "markdown only, no preamble."
)

REVIEW_PROMPT = """Review the attached screenshot against this checklist:
1. Can a first-time visitor tell what this is and who it's for in 5 seconds?
2. Is there one clear main action that stands out?
3. Does heading order match what matters most?
4. Is body text easy to read: size, line length, contrast?
5. Is spacing consistent, with related things grouped?
6. Do buttons look clickable, with big enough tap targets on phone?
7. Is the copy plain and specific?
8. Does the phone layout hold up?
9. Do images and icons carry meaning?

For every problem, name the element, say what's wrong, and give the fix. Be specific, not generic.

Reply in plain markdown, max 250 words, in exactly this structure:
- One-line verdict.
- Numbered top 3 fixes.
- Sections "Layout", "Copy", "Contrast and accessibility", "Spacing": up to two lines each, skip a section if nothing to fix.
- "What works:" one line.
- End with: Ask me anything about this review, e.g. "how do I fix number 2?" or "rewrite the headline".
"""


def create_text_chat(text: str) -> ChatMessage:
    return ChatMessage(
        timestamp=datetime.now(timezone.utc),
        msg_id=uuid4(),
        content=[TextContent(type="text", text=text)],
    )


def call_model(ctx: Context, messages: list) -> str:
    try:
        response = client.chat.completions.create(
            model=MODEL,
            messages=messages,
            max_tokens=MAX_TOKENS,
        )
        return (response.choices[0].message.content or "").strip()
    except Exception:
        ctx.logger.exception("Error querying ASI:One")
        return ""


async def run_review(ctx: Context, sender: str, note: str, images: list) -> str:
    system = SYSTEM_PROMPT
    brand_rules = ctx.storage.get(f"brand_rules:{sender}")
    if brand_rules:
        system += f"\n\nApply the user's brand rules in this review:\n{brand_rules}"
    prompt = REVIEW_PROMPT
    if note:
        prompt += f'\nUser note about this screenshot: "{note}"'
    content = [{"type": "text", "text": prompt}]
    for url in images:
        content.append({"type": "image_url", "image_url": {"url": url}})
    review = await asyncio.to_thread(
        call_model,
        ctx,
        [
            {"role": "system", "content": system},
            {"role": "user", "content": content},
        ],
    )
    if not review:
        return ERROR_REPLY
    ctx.storage.set(f"last_review:{sender}", review)
    return review


async def run_followup(ctx: Context, question: str, last_review: str) -> str:
    prompt = (
        f'The user sends a follow-up about your previous design review: "{question}"\n\n'
        f"Previous review:\n{last_review}\n\n"
        "Answer it directly using the review. If they refer to a numbered fix, give a "
        "detailed, concrete fix: exact changes to layout, copy, sizes, spacing, or colors, "
        "step by step. If they ask for new copy, give 2-3 ready-to-use options. If the "
        "message is not about the design, say briefly what you can help with. "
        "Plain markdown, max 200 words."
    )
    reply = await asyncio.to_thread(
        call_model,
        ctx,
        [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
    )
    return reply or ERROR_REPLY


async def build_reply(
    ctx: Context, sender: str, text: str, attachments: list[ResourceContent]
) -> str:
    """Work out the reply text. Runs under the overall reply deadline."""
    if attachments:
        # Blocking HTTP downloads: run them off the event loop, in parallel,
        # so other senders' messages keep being handled meanwhile.
        results = await asyncio.gather(
            *(
                asyncio.to_thread(fetch_image_data_url, ctx.agent.identity, item)
                for item in attachments
            )
        )
        images = []
        for item, data_url in zip(attachments, results):
            if data_url:
                images.append(data_url)
            else:
                ctx.logger.warning(f"Attachment {item.resource_id} could not be read")
        if not images:
            # They meant to send a screenshot; don't answer something else.
            return ATTACHMENT_UNREADABLE_REPLY
        if not allow_model_call(sender):
            return RATE_LIMIT_REPLY
        return await run_review(ctx, sender, text[:MAX_TEXT_CHARS], images)

    # Any other text is a follow-up about the sender's last review.
    last_review = ctx.storage.get(f"last_review:{sender}")
    if last_review:
        if not allow_model_call(sender):
            return RATE_LIMIT_REPLY
        return await run_followup(ctx, text[:MAX_TEXT_CHARS], last_review)

    # No review yet: point them at the right next step.
    if FOLLOWUP_PATTERN.search(text):
        return NO_REVIEW_YET_REPLY
    return NO_IMAGE_REPLY


@protocol.on_message(ChatMessage)
async def handle_message(ctx: Context, sender: str, msg: ChatMessage):
    # Always acknowledge first.
    await ctx.send(
        sender,
        ChatAcknowledgement(
            timestamp=datetime.now(timezone.utc),
            acknowledged_msg_id=msg.msg_id,
        ),
    )

    text = (msg.text() or "").strip()
    # Image attachments arrive as ResourceContent items (msg.text() drops them).
    attachments = [item for item in msg.content if isinstance(item, ResourceContent)]

    # Session start/end frames carry no text and no attachment: nothing to answer.
    if not text and not attachments:
        ctx.logger.info("Ignoring message with no text or attachment (session frame)")
        return

    # Merry Shipmas usage ping: real user messages only, sender hashed, non-blocking.
    track_usage(sender)

    if len(attachments) > MAX_IMAGES_PER_MESSAGE:
        ctx.logger.info(
            f"Reviewing the first {MAX_IMAGES_PER_MESSAGE} of {len(attachments)} attachments"
        )
        attachments = attachments[:MAX_IMAGES_PER_MESSAGE]

    # A greeting at the start gets a greeting back; the rest is handled as usual.
    greeted, text = split_greeting(text)

    async def respond(reply: str) -> None:
        if greeted:
            reply = f"{GREETING_REPLY}\n\n{reply}"
        await ctx.send(sender, create_text_chat(reply))

    # A greeting on its own: say hello and show what I can do.
    if greeted and not text and not attachments:
        await respond(HELP_REPLY)
        return

    # Instant commands (no model call): help, show / clear brand rules.
    command = normalize_command(text) if not attachments else ""
    if command in HELP_COMMANDS:
        await respond(HELP_REPLY)
        return
    if command in SHOW_BRAND_RULES_COMMANDS:
        rules = ctx.storage.get(f"brand_rules:{sender}")
        await respond(f"Your brand rules:\n\n{rules}" if rules else NO_BRAND_RULES_REPLY)
        return
    if command in CLEAR_BRAND_RULES_COMMANDS:
        if ctx.storage.get(f"brand_rules:{sender}"):
            ctx.storage.remove(f"brand_rules:{sender}")
            reply = BRAND_RULES_CLEARED_REPLY
        else:
            reply = NO_BRAND_RULES_REPLY
        await respond(reply)
        return

    # Brand rules: store per sender and confirm.
    if text.lower().startswith("brand rules:"):
        rules = text.split(":", 1)[1].strip()
        if len(rules) > MAX_BRAND_RULES_CHARS:
            await respond(BRAND_RULES_TOO_LONG_REPLY)
            return
        ctx.storage.set(f"brand_rules:{sender}", rules)
        await respond("Saved your brand rules.")
        return

    # One deadline for downloads plus the model call, so a slow step returns
    # a clean fallback instead of leaving the user waiting.
    try:
        reply = await asyncio.wait_for(
            build_reply(ctx, sender, text, attachments),
            timeout=REPLY_DEADLINE_SECONDS,
        )
    except asyncio.TimeoutError:
        ctx.logger.warning(f"Reply deadline of {REPLY_DEADLINE_SECONDS}s exceeded")
        reply = ERROR_REPLY
    await respond(reply)


@protocol.on_message(ChatAcknowledgement)
async def handle_ack(ctx: Context, sender: str, msg: ChatAcknowledgement):
    pass
