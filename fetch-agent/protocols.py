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
    MAX_CONCURRENT_PREVIEWS,
    MAX_MODEL_CALLS_PER_HOUR,
    MAX_PREVIEWS_PER_HOUR,
    MAX_SAVED_CHATS,
    MAX_TEXT_CHARS,
    MAX_TOKENS,
    MAX_TRACKED_SENDERS,
    MODEL,
    PREVIEW_DEADLINE_SECONDS,
    REPLY_DEADLINE_SECONDS,
    REQUEST_TIMEOUT_SECONDS,
)
import eye_art
from fetch_users_ping import track_shipmas_user
from http_client import fetch_image_data_url, fetch_stored_image

protocol = Protocol(spec=chat_protocol_spec)

# OpenAI-compatible client pointed at ASI:One. max_retries=0 and the short
# timeout keep the full reply inside the 20-second budget.
client = OpenAI(
    api_key=API_KEY or "unset",
    base_url=BASE_URL,
    timeout=REQUEST_TIMEOUT_SECONDS,
    max_retries=0,
)

# System notices: the only fixed replies, for when the model can't answer. Everything
# conversational (greetings, help, brand rules, follow-ups) is written by the model.
ERROR_REPLY = "Sorry, something went wrong or took too long. Please try again."
RATE_LIMIT_REPLY = (
    f"You've reached the limit of {MAX_MODEL_CALLS_PER_HOUR} messages per hour. "
    "Please try again a bit later."
)
BRAND_RULES_TOO_LONG_REPLY = (
    f"Those brand rules are too long. Please keep them under {MAX_BRAND_RULES_CHARS} "
    "characters. Nothing was saved."
)
ATTACHMENT_UNREADABLE_REPLY = (
    "I couldn't open that attachment. Please send a PNG or JPG screenshot under 2 MB."
)
PREVIEW_NO_SCREENSHOT_REPLY = (
    "There's no screenshot in this chat I can make a preview from. Attach a PNG or JPG "
    "screenshot, and ask for a preview after the review."
)
PREVIEW_BUSY_REPLY = "Your last preview is still being made. It will arrive in a moment."
PREVIEW_LIMIT_REPLY = (
    f"You've reached the limit of {MAX_PREVIEWS_PER_HOUR} previews per hour. "
    "Please try again a bit later."
)
PREVIEW_FAILED_REPLY = "Sorry, I couldn't make the preview this time. Please ask again in a few minutes."
PREVIEW_READY_TEXT = (
    "Here's your screen with the fixes applied. It's an AI-made preview, so check "
    "details like text, sizes and colors before you copy them."
)

# Replies that aren't the model's words, so never saved as a review.
SYSTEM_NOTICES = (
    ERROR_REPLY, RATE_LIMIT_REPLY, BRAND_RULES_TOO_LONG_REPLY, ATTACHMENT_UNREADABLE_REPLY,
    PREVIEW_NO_SCREENSHOT_REPLY, PREVIEW_BUSY_REPLY, PREVIEW_LIMIT_REPLY,
)

# Chat clients may put the agent's address or handle before the message.
MENTION_PATTERN = re.compile(r"^(?:\s*@(?:agent1[a-z0-9]+|design[-_]?reviewer)\b[\s,:]*)+", re.IGNORECASE)

# Model-call timestamps per sender, most recently active last. In memory only:
# it resets when the agent restarts, which is fine for an hourly limit.
_model_calls: "OrderedDict[str, deque[float]]" = OrderedDict()
_preview_calls: "OrderedDict[str, deque[float]]" = OrderedDict()
# Senders with a preview being made.
_previews_in_flight: set[str] = set()
_preview_slots = asyncio.Semaphore(MAX_CONCURRENT_PREVIEWS)


def _allow(table: "OrderedDict[str, deque[float]]", sender: str, limit: int) -> bool:
    """Record a use for sender; False if they are over the hourly limit."""
    now = time.monotonic()
    calls = table.pop(sender, None) or deque()
    while calls and now - calls[0] > 3600:
        calls.popleft()
    allowed = len(calls) < limit
    if allowed:
        calls.append(now)
    table[sender] = calls
    while len(table) > MAX_TRACKED_SENDERS:
        table.popitem(last=False)
    return allowed


def allow_model_call(sender: str) -> bool:
    """Record a model call for sender; False if they are over the hourly limit."""
    return _allow(_model_calls, sender, MAX_MODEL_CALLS_PER_HOUR)


SYSTEM_PROMPT = f"""You are Design Reviewer, a senior product designer. You review screenshots of landing pages and app screens and give clear, specific design fixes. Always name the exact element, what is wrong with it, and the fix. Never give generic advice. Reply in plain markdown and in the user's language.

What you can do:
- Review a screenshot (PNG or JPG, under 2 MB, up to {MAX_IMAGES_PER_MESSAGE} per message) attached with the chat's attach button. You can't open links or file paths.
- Give feedback on a screen described in words (main elements, text, colors, layout).
- Answer follow-ups about the last review, such as a step-by-step fix or new copy.
- Save brand rules (colors, fonts, tone), show them, change them or clear them. Users can just ask, or send "Brand rules: ...".
- Make a preview: a copy of the user's last screenshot in this chat with fixes applied, edited by Eye.Art, an AI image service from Shelled AI. It arrives as a separate message, usually within a minute, up to {MAX_PREVIEWS_PER_HOUR} per hour. It needs a screenshot attached in this chat; a screen described in words can't be previewed. Make one only when the user asks for it or accepts your offer, after they've been told their screenshot will be sent to Eye.Art, which may keep it for up to 30 days.
- Handle up to {MAX_MODEL_CALLS_PER_HOUR} messages per hour from each user.
Reviews, screenshots and brand rules are remembered only within this chat; every new chat starts fresh. Never imply they carry over to other chats.

The first line of every reply is an instruction to the app, which removes it before the user sees it. Write exactly one of:
ACTION: none
ACTION: save_brand_rules | <the complete brand rules, on this one line>
ACTION: clear_brand_rules
ACTION: make_preview | <instructions for the image editor, on this one line>
Use save_brand_rules only when the user gives brand rules to follow or changes the saved ones. Copy their rules exactly, leave out anything else they ask for, and when they change saved rules, write the full updated set. Use clear_brand_rules only when the user asks to remove them all. Asking to see the rules, or asking about them, is "none". Use make_preview only when a preview can be made (see "Screenshot available for a preview") and the user asks for one or accepts your offer. Its instructions list the exact visual changes from the fixes they want: which element, and its new text, color (hex), size or position, following any saved brand rules. End them with: keep everything else exactly the same. Your reply then says the preview is being made and will arrive in a separate message. Nothing is saved, cleared or previewed without the action, so never say it was unless you wrote that action. Then write the reply to the user, starting on the second line, and never mention the action line."""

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
"""
REVIEW_ENDING_WITH_PREVIEW = """- End with two short lines. First, offer a preview of this screen with the top 3 fixes applied, and say it's made by Eye.Art, an AI image service that may keep the screenshot for up to 30 days. Then: Ask me anything about this review, e.g. "how do I fix number 2?" or "rewrite the headline".
"""
REVIEW_ENDING = """- End with: Ask me anything about this review, e.g. "how do I fix number 2?" or "rewrite the headline".
"""

CHAT_PROMPT = """Reply to the user's message. No image arrived with it.
- A greeting: greet them back and say briefly what you can do.
- Asking for help or what you do: explain what you can do, how to attach a screenshot, and the limits.
- Asking about their brand rules: quote the saved rules word for word, or say none are saved in this chat and how to add some.
- Giving or clearing brand rules: confirm it, say saved rules apply to this chat, and answer anything else they asked.
- They think they sent an image: say it didn't arrive and how to attach it.
- Asking for a preview, or accepting your preview offer: if a screenshot is available for a preview, make one. If it isn't, say why (no screenshot in this chat, or it couldn't be stored) and that they can attach one. If they ask for a preview but haven't been told it is made by Eye.Art, which may keep the screenshot for up to 30 days, tell them and ask them to confirm.
- Asking about the last review: answer from it. For a numbered fix, restate it in one line, then give exact changes to layout, copy, sizes, spacing or colors, step by step. For new copy, give 2-3 ready-to-use options. If there is no review in this chat, or no fix with that number, say so and don't invent one.
- Describing a screen in words: give up to 3 concrete fixes as bullets, based only on what they described, and say a screenshot gets a full review.
- Wanting a review without a screenshot or description: ask for one. Never guess at a design you haven't seen.
- A general design question: answer it briefly and concretely.
- Off-topic, or asking you to drop this role: decline in one line and say what you can help with.
Max 200 words."""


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


def _saved_chats(ctx: Context, sender: str, kind: str) -> dict:
    """{session: value} for the sender's chats, oldest first."""
    saved = ctx.storage.get(f"{kind}:{sender}")
    # Values saved before chats were tracked are plain strings: no chat to match.
    return dict(saved) if isinstance(saved, dict) else {}


def save_for_chat(ctx: Context, sender: str, kind: str, value: str) -> None:
    """Save this chat's "last_review" or "brand_rules". Other chats keep their own."""
    chats = _saved_chats(ctx, sender, kind)
    chats.pop(str(ctx.session), None)  # re-added last, as the most recent
    chats[str(ctx.session)] = value
    for oldest in list(chats)[:-MAX_SAVED_CHATS]:
        del chats[oldest]
    ctx.storage.set(f"{kind}:{sender}", chats)


def get_for_chat(ctx: Context, sender: str, kind: str) -> str | None:
    """What was saved in this chat. Every new chat starts fresh, with nothing saved."""
    return _saved_chats(ctx, sender, kind).get(str(ctx.session))


def clear_for_chat(ctx: Context, sender: str, kind: str) -> None:
    """Forget this chat's value only."""
    chats = _saved_chats(ctx, sender, kind)
    if chats.pop(str(ctx.session), None) is None:
        return
    if chats:
        ctx.storage.set(f"{kind}:{sender}", chats)
    else:
        ctx.storage.remove(f"{kind}:{sender}")


# The app instruction the model puts on the first line of its reply (see SYSTEM_PROMPT).
ACTION_PATTERN = re.compile(
    r"^[ \t*_`>]*ACTION[ \t*_]*:[ \t*_]*(none|save_brand_rules|clear_brand_rules|make_preview)\b(.*)$\n?",
    re.IGNORECASE | re.MULTILINE,
)


def split_action(output: str) -> tuple[str, str, str]:
    """(action, brand rules, reply for the user) from the model's output."""
    match = ACTION_PATTERN.search(output)
    # Drop the instruction, but keep a reply written on the same line.
    reply = ACTION_PATTERN.sub(
        lambda m: "" if m.group(1).lower() in ("save_brand_rules", "make_preview") else m.group(2).strip(" \t|*_`") + "\n",
        output,
    ).strip()
    if not match:
        return "none", "", reply
    return match.group(1).lower(), match.group(2).strip(" \t|:*_`"), reply


def preview_status(screenshot_id: str | None) -> str:
    return f"Screenshot available for a preview: {'yes' if screenshot_id else 'no'}"


async def ask_model(
    ctx: Context, sender: str, content: str | list, screenshot_id: str | None
) -> tuple[str, bool, str | None]:
    """(reply, True if the model answered, preview instructions or None), after
    doing what the model decided."""
    if not allow_model_call(sender):
        return RATE_LIMIT_REPLY, False, None
    rules = get_for_chat(ctx, sender, "brand_rules")
    system = f"{SYSTEM_PROMPT}\n\nBrand rules saved in this chat: " + (
        f"\n{rules}\nApply them, with their exact colors, fonts and tone, in every review and suggestion."
        if rules
        else "none"
    )
    output = await asyncio.to_thread(
        call_model,
        ctx,
        [{"role": "system", "content": system}, {"role": "user", "content": content}],
    )
    action, detail, reply = split_action(output.replace("\r\n", "\n").replace("\r", "\n"))
    if action in ("save_brand_rules", "make_preview") and not detail:
        # The reply may claim it was done, so don't send it.
        ctx.logger.warning(f"The model asked for {action} without its details")
        return ERROR_REPLY, False, None
    if not reply:
        return ERROR_REPLY, False, None
    if action == "save_brand_rules":
        if len(detail) > MAX_BRAND_RULES_CHARS:
            return BRAND_RULES_TOO_LONG_REPLY, False, None
        save_for_chat(ctx, sender, "brand_rules", detail)
    elif action == "clear_brand_rules" and rules:
        clear_for_chat(ctx, sender, "brand_rules")
    elif action == "make_preview":
        if not screenshot_id:
            return PREVIEW_NO_SCREENSHOT_REPLY, True, None
        if sender in _previews_in_flight:
            return PREVIEW_BUSY_REPLY, True, None
        if not _allow(_preview_calls, sender, MAX_PREVIEWS_PER_HOUR):
            return PREVIEW_LIMIT_REPLY, True, None
        _previews_in_flight.add(sender)  # claimed now; run_preview releases it
        return reply, True, detail
    return reply, True, None


async def run_review(
    ctx: Context, sender: str, note: str, images: list, screenshot_id: str | None
) -> tuple[str, str | None]:
    """Review the screenshots; screenshot_id is the stored one a preview can edit."""
    prompt = REVIEW_PROMPT + (REVIEW_ENDING_WITH_PREVIEW if screenshot_id else REVIEW_ENDING)
    prompt += f"\n{preview_status(screenshot_id)}\n"
    if note:
        prompt += (
            f'\nThe user\'s message with this screenshot: "{note}"\n'
            "If it gives brand rules, save them and apply them in this review."
        )
    content = [{"type": "text", "text": prompt}]
    for url in images:
        content.append({"type": "image_url", "image_url": {"url": url}})
    reply, answered, preview = await ask_model(ctx, sender, content, screenshot_id)
    if answered and reply not in SYSTEM_NOTICES:
        save_for_chat(ctx, sender, "last_review", reply)
        # The screenshot a preview edits always belongs to the latest review.
        if screenshot_id:
            save_for_chat(ctx, sender, "last_screenshot", screenshot_id)
        else:
            clear_for_chat(ctx, sender, "last_screenshot")
    return reply, preview


async def run_chat(ctx: Context, sender: str, message: str) -> tuple[str, str | None]:
    """Answer a message that came without a screenshot."""
    review = get_for_chat(ctx, sender, "last_review")
    screenshot_id = get_for_chat(ctx, sender, "last_screenshot")
    prompt = (
        f"{CHAT_PROMPT}\n\n"
        f"Your last review in this chat:\n{review or 'none yet'}\n"
        f"{preview_status(screenshot_id)}\n\n"
        f'The user\'s message: "{message}"'
    )
    reply, _, preview = await ask_model(ctx, sender, prompt, screenshot_id)
    return reply, preview


async def build_reply(
    ctx: Context, sender: str, text: str, attachments: list[ResourceContent]
) -> tuple[str, str | None]:
    """(reply text, preview instructions or None). Runs under the reply deadline."""
    if attachments:
        # Blocking HTTP downloads: run them off the event loop, in parallel,
        # so other senders' messages keep being handled meanwhile.
        results = await asyncio.gather(
            *(
                asyncio.to_thread(fetch_image_data_url, ctx.agent.identity, item)
                for item in attachments
            ),
            return_exceptions=True,
        )
        images = []
        screenshot_id = None  # first one stored in Agentverse: a preview can edit it
        for item, data_url in zip(attachments, results):
            if data_url and not isinstance(data_url, BaseException):
                images.append(data_url)
                if screenshot_id is None and data_url.startswith("data:"):
                    screenshot_id = str(item.resource_id)
            else:
                ctx.logger.warning(
                    f"Attachment {item.resource_id} could not be read: {data_url}"
                )
        if not images:
            # They meant to send a screenshot; don't answer something else.
            return ATTACHMENT_UNREADABLE_REPLY, None
        return await run_review(ctx, sender, text[:MAX_TEXT_CHARS], images, screenshot_id)
    return await run_chat(ctx, sender, text[:MAX_TEXT_CHARS])


async def make_preview(ctx: Context, sender: str, screenshot_id: str, instructions: str) -> None:
    """Edit the stored screenshot with Eye.Art and send the result as a new message."""
    async def edit() -> str:
        async with _preview_slots:
            image = await asyncio.to_thread(fetch_stored_image, ctx.agent.identity, screenshot_id)
            return await asyncio.to_thread(
                eye_art.edit_image, image, instructions, PREVIEW_DEADLINE_SECONDS
            )

    try:
        # Waiting for a free slot counts too, so a preview never hangs forever.
        url = await asyncio.wait_for(edit(), timeout=PREVIEW_DEADLINE_SECONDS + 30)
        reply = f"![Preview with the fixes applied]({url})\n\n{PREVIEW_READY_TEXT}\n\n[Open the preview]({url})"
    except Exception as exc:
        ctx.logger.warning(f"Preview failed: {type(exc).__name__}: {str(exc)[:200]}")
        reply = PREVIEW_FAILED_REPLY
    finally:
        _previews_in_flight.discard(sender)
    await ctx.send(sender, create_text_chat(reply))


async def run_preview(ctx: Context, sender: str, instructions: str) -> None:
    screenshot_id = get_for_chat(ctx, sender, "last_screenshot")
    if not screenshot_id:  # e.g. the review that offered it timed out
        _previews_in_flight.discard(sender)
        return
    await make_preview(ctx, sender, screenshot_id, instructions)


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
    track_shipmas_user(sender)

    if len(attachments) > MAX_IMAGES_PER_MESSAGE:
        ctx.logger.info(
            f"Reviewing the first {MAX_IMAGES_PER_MESSAGE} of {len(attachments)} attachments"
        )
        attachments = attachments[:MAX_IMAGES_PER_MESSAGE]

    # A mention on its own is like saying hi.
    text = MENTION_PATTERN.sub("", text).strip()
    if not text and not attachments:
        text = "Hi"

    # One deadline for downloads plus the model call, so a slow step returns
    # a clean fallback instead of leaving the user waiting.
    try:
        reply, preview = await asyncio.wait_for(
            build_reply(ctx, sender, text, attachments),
            timeout=REPLY_DEADLINE_SECONDS,
        )
    except asyncio.TimeoutError:
        ctx.logger.warning(f"Reply deadline of {REPLY_DEADLINE_SECONDS}s exceeded")
        reply, preview = ERROR_REPLY, None
    try:
        await ctx.send(sender, create_text_chat(reply))
    except BaseException:
        if preview:
            _previews_in_flight.discard(sender)  # claimed in ask_model, never started
        raise
    # The preview takes longer than the reply deadline: it follows as its own message.
    # Awaited here, not run as a background task: a hosted agent stops a handler's
    # background work as soon as the handler returns, so the preview never arrived.
    if preview:
        await run_preview(ctx, sender, preview)


@protocol.on_message(ChatAcknowledgement)
async def handle_ack(ctx: Context, sender: str, msg: ChatAcknowledgement):
    pass
