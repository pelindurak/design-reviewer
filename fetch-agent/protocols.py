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
    EXPORT_API_KEY,
    EXPORT_DEADLINE_SECONDS,
    EXPORT_MAX_TOKENS,
    EXPORT_MODEL_TIMEOUT_SECONDS,
    EXPORT_SERVICE_URL,
    MAX_EXPORTS_PER_HOUR,
    MAX_LOG_ENTRIES,
    MAX_BRAND_RULES_CHARS,
    MAX_IMAGES_PER_MESSAGE,
    MAX_CONCURRENT_PREVIEWS,
    MAX_MODEL_CALLS_PER_HOUR,
    MAX_PREVIEWS_PER_HOUR,
    MAX_SAVED_CHATS,
    MAX_SAVED_SCREENSHOTS,
    MAX_TEXT_CHARS,
    MAX_TOKENS,
    MAX_TRACKED_SENDERS,
    MODEL,
    PREVIEW_DEADLINE_SECONDS,
    REPLY_DEADLINE_SECONDS,
    REQUEST_TIMEOUT_SECONDS,
)
import eye_art
import export_client
from fetch_users_ping import track_shipmas_user
from http_client import describe_attachment, fetch_image_data_url, fetch_stored_image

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
SCREENSHOT_LIMIT_REPLY = (
    f"This chat has reached its limit of {MAX_SAVED_SCREENSHOTS} screenshots, so I can't "
    "take new ones here. Nothing you sent earlier was removed. You can export this "
    "conversation with all its screenshots, or start a new chat to review more."
)
SCREENSHOT_LIMIT_NO_EXPORT_REPLY = (
    f"This chat has reached its limit of {MAX_SAVED_SCREENSHOTS} screenshots, so I can't "
    "take new ones here. Nothing you sent earlier was removed. Start a new chat to "
    "review more."
)
EXPORT_UNAVAILABLE_REPLY = "Exporting isn't available right now. You can copy the review from this chat."
EXPORT_NOTHING_REPLY = (
    "There's nothing to export yet. Send a screenshot for a review first, then ask for the export."
)
EXPORT_BUSY_REPLY = "Your last export is still being made. It will arrive in a moment."
EXPORT_LIMIT_REPLY = (
    f"You've reached the limit of {MAX_EXPORTS_PER_HOUR} exports per hour. "
    "Please try again a bit later."
)
EXPORT_FAILED_REPLY = "Sorry, I couldn't make the export this time. Please ask again in a few minutes."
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
    SCREENSHOT_LIMIT_REPLY, SCREENSHOT_LIMIT_NO_EXPORT_REPLY, EXPORT_UNAVAILABLE_REPLY,
    EXPORT_NOTHING_REPLY, EXPORT_BUSY_REPLY, EXPORT_LIMIT_REPLY,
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
_export_calls: "OrderedDict[str, deque[float]]" = OrderedDict()
# Senders with an export being made.
_exports_in_flight: set[str] = set()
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
- Export this chat as an action list for a designer or a coding agent: a PDF for designers, and a zip with Markdown and the screenshots for coding agents, with the screenshots, reviews and previews from this chat included. It arrives as a separate message with download links, up to {MAX_EXPORTS_PER_HOUR} per hour. Only when the export status below says it is available.
- Handle up to {MAX_MODEL_CALLS_PER_HOUR} messages per hour from each user.
Every screenshot sent in this chat is kept and numbered 1, 2, 3 and so on, in the order sent, so the user can say 'screenshot 2'. Reviews, screenshots and brand rules are remembered only within this chat; every new chat starts fresh. Never imply they carry over to other chats.

The first line of every reply is an instruction to the app, which removes it before the user sees it. Write exactly one of:
ACTION: none
ACTION: save_brand_rules | <the complete brand rules, on this one line>
ACTION: clear_brand_rules
ACTION: make_preview | <instructions for the image editor, on this one line>
ACTION: export | <a few words naming the screen or project, on this one line>
Use save_brand_rules only when the user gives brand rules to follow or changes the saved ones. Copy their rules exactly, leave out anything else they ask for, and when they change saved rules, write the full updated set. Use clear_brand_rules only when the user asks to remove them all. Asking to see the rules, or asking about them, is "none". Use make_preview only when a preview can be made (see "Screenshot available for a preview") and the user asks for one or accepts your offer. Its instructions list the exact visual changes from the fixes they want: which element, and its new text, color (hex), size or position, following any saved brand rules. End them with: keep everything else exactly the same. A preview is one edited image of the screen. Asking for an export, a PDF, a Markdown file, an action list or a hand-off to a designer or coding agent is never a preview request, even if you offered a preview earlier or the user just said yes. Your reply then says the preview is being made and will arrive in a separate message. Use export only when the export status says it is available and something can be exported, and the user asks for an export, a PDF, an action list, or a hand-off to a designer or coding agent, or accepts your offer, after they've been told that their screenshots, reviews and the action list will be stored at private download links for about 24 hours and then deleted. Your reply then says the export is being made and will arrive in a separate message with a PDF link for designers and a zip link for coding agents; don't write the list yourself. Nothing is saved, cleared, previewed or exported without the action, so never say it was unless you wrote that action. Then write the reply to the user, starting on the second line, and never mention the action line."""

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
Every fix gives one decision with a concrete value: a hex color, a px size, a contrast ratio or the exact new text. Never offer alternatives ("or"), and never write "consider" or "ensure". Make sure your fixes don't contradict each other. Never suggest renaming the product or brand; a name can be supported with a descriptor or page title instead.

Reply in plain markdown, max 300 words including the ending lines, in exactly this structure:
- One-line verdict.
- Numbered top 3 fixes.
- Sections "Layout", "Copy", "Contrast and accessibility", "Spacing", each its own paragraph with a blank line between, up to two lines each, skip a section if nothing to fix. "Contrast and accessibility" must name the element and give its ratio, or be skipped.
- "What works:" one line.
"""
REVIEW_ENDING_WITH_PREVIEW = """- Put a line with only <<<ending>>> after "What works:", then end with two short lines, written to the user in your own words, not copied from these instructions. First, ask if they'd like a preview of this screen with the top 3 fixes applied (for example: "Want a preview of this screen with the top 3 fixes applied? It's made by Eye.Art, an AI image service that may keep your screenshot for up to 30 days."). Then: Ask me anything about this review, e.g. "how do I fix number 2?" or "rewrite the headline".
"""
REVIEW_ENDING = """- Put a line with only <<<ending>>> after "What works:", then end with: Ask me anything about this review, e.g. "how do I fix number 2?" or "rewrite the headline".
"""

CHAT_PROMPT = """Reply to the user's message. No image arrived with it.
- A greeting: greet them back and say briefly what you can do.
- Asking for help or what you do: explain what you can do, how to attach a screenshot, and the limits.
- Asking about their brand rules: quote the saved rules word for word, or say none are saved in this chat and how to add some.
- Giving or clearing brand rules: confirm it, say saved rules apply to this chat, and answer anything else they asked.
- They think they sent an image: say it didn't arrive and how to attach it.
- Asking to export, for a PDF, a Markdown file, or an action list for a designer or coding agent (this is NOT a preview, even if you offered a preview earlier): if export is available and something can be exported, make the export. If they haven't been told how their data is stored (private download links, deleted after about 24 hours), tell them and ask them to confirm first. If export isn't available or there's nothing to export, say so.
- Asking for a preview (an edited image of the screen), or accepting your preview offer (but a request to export is never a preview request): if a screenshot is available for a preview, make one. If it isn't, say why (no screenshot in this chat, or it couldn't be stored) and that they can attach one. If they ask for a preview but haven't been told it is made by Eye.Art, which may keep the screenshot for up to 30 days, tell them and ask them to confirm.
- Referring to a screenshot by number: you can't see the image again, only your last review and the numbering given below. If your last review or one of the earlier reviews below covers that screenshot, answer from it. Otherwise say you have no review of it and ask them to attach it again. Never describe a screenshot you haven't seen.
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


def call_model(ctx: Context, messages: list, max_tokens: int = MAX_TOKENS, timeout: float | None = None) -> str:
    try:
        response = (client if timeout is None else client.with_options(timeout=timeout)).chat.completions.create(
            model=MODEL,
            messages=messages,
            max_tokens=max_tokens,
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


def save_for_chat(ctx: Context, sender: str, kind: str, value) -> None:
    """Save this chat's "last_review" or "brand_rules". Other chats keep their own."""
    chats = _saved_chats(ctx, sender, kind)
    chats.pop(str(ctx.session), None)  # re-added last, as the most recent
    chats[str(ctx.session)] = value
    for oldest in list(chats)[:-MAX_SAVED_CHATS]:
        del chats[oldest]
    ctx.storage.set(f"{kind}:{sender}", chats)


def get_for_chat(ctx: Context, sender: str, kind: str):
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


def chat_screenshots(ctx: Context, sender: str) -> list[str]:
    """Ids of every screenshot kept in this chat, oldest first. Screenshot N is item N."""
    saved = get_for_chat(ctx, sender, "screenshots")
    return list(saved) if isinstance(saved, list) else []


def add_screenshots(ctx: Context, sender: str, ids: list[str]) -> None:
    """Keep new screenshots at the end of this chat's list. Numbers never shift:
    nothing is dropped (callers refuse new ones once the list is full)."""
    kept = chat_screenshots(ctx, sender)
    kept += [i for i in ids if i not in kept]
    save_for_chat(ctx, sender, "screenshots", kept)


def over_screenshot_limit(ctx: Context, sender: str, stored: list[str | None]) -> bool:
    """True if these images would not all fit in this chat's list."""
    kept = chat_screenshots(ctx, sender)
    new = {i for i in stored if i and i not in kept}
    return len(kept) + len(new) > MAX_SAVED_SCREENSHOTS


def screenshot_numbers(ctx: Context, sender: str, stored: list[str | None]) -> list[int | None]:
    """The number each image of a new message gets: None if it can't be kept."""
    kept = chat_screenshots(ctx, sender)
    numbers, next_number = [], len(kept) + 1
    for shot_id in stored:
        if shot_id is None:
            numbers.append(None)
        elif shot_id in kept:
            numbers.append(kept.index(shot_id) + 1)
        else:
            numbers.append(next_number)
            next_number += 1
    return numbers


MAX_EARLIER_REVIEWS_CHARS = 6000  # earlier reviews put in a follow-up's prompt


def earlier_reviews(
    ctx: Context, sender: str, last_review: str | None, limit: int = MAX_EARLIER_REVIEWS_CHARS
) -> str:
    """Reviews of the chat's other screenshots, newest first, labeled by number."""
    saved = get_for_chat(ctx, sender, "reviews")
    if not isinstance(saved, dict):
        return ""
    groups: dict[str, list[int]] = {}
    for number, text in saved.items():
        if text != last_review:
            groups.setdefault(text, []).append(int(number))
    parts, used = [], 0
    for text, numbers in sorted(groups.items(), key=lambda g: -max(g[1])):
        label = f"Review of {'screenshot' if len(numbers) == 1 else 'screenshots'} {', '.join(map(str, sorted(numbers)))}"
        if used + len(text) > limit:
            break
        parts.append(f"{label}:\n{text}")
        used += len(text)
    return "\n\n".join(parts)


def save_review(ctx: Context, sender: str, numbers: list[int], review: str) -> None:
    """Keep this review under the number of each screenshot it covered."""
    saved = get_for_chat(ctx, sender, "reviews")
    saved = dict(saved) if isinstance(saved, dict) else {}
    for number in numbers:
        saved[str(number)] = review
    save_for_chat(ctx, sender, "reviews", saved)


def save_preview(ctx: Context, sender: str, screenshot_id: str, url: str) -> None:
    """Keep a preview's link and the screenshot number it was made from, for the export."""
    shots = chat_screenshots(ctx, sender)
    number = shots.index(screenshot_id) + 1 if screenshot_id in shots else None
    previews = get_for_chat(ctx, sender, "previews")
    previews = list(previews) if isinstance(previews, list) else []
    previews.append({"url": url, "screenshot": number})
    save_for_chat(ctx, sender, "previews", previews[-MAX_SAVED_SCREENSHOTS:])


def screenshots_status(count: int, latest: list[int] | None = None) -> str:
    if not count:
        return "Screenshots kept in this chat: none"
    line = f"Screenshots kept in this chat: {count}, numbered 1 to {count} in the order they were sent"
    if latest:
        line += f". Your last review covered {'screenshot' if len(latest) == 1 else 'screenshots'} {', '.join(map(str, latest))}"
    return line


# The app instruction the model puts on the first line of its reply (see SYSTEM_PROMPT).
ACTION_PATTERN = re.compile(
    r"^[ \t*_`>]*ACTION[ \t*_]*:[ \t*_]*(none|save_brand_rules|clear_brand_rules|make_preview|export)\b(.*)$\n?",
    re.IGNORECASE | re.MULTILINE,
)


ENDING_MARKER = "<<<ending>>>"
_ENDING_LINE = re.compile(r"eye\.art|ask me anything|export this chat", re.IGNORECASE)


def split_ending(reply: str) -> tuple[str, str]:
    """(review to save, reply to send). The model puts ENDING_MARKER before its closing
    lines; the marker is removed from the reply. Without a marker, trailing lines that
    are the preview offer, the "ask me anything" line or the export line are cut from
    the saved review only."""
    if ENDING_MARKER in reply:
        body, _, ending = reply.partition(ENDING_MARKER)
        body, ending = body.rstrip(), ending.strip()
        return body, f"{body}\n\n{ending}" if ending else body
    lines = reply.rstrip().split("\n")
    while lines and (not lines[-1].strip() or _ENDING_LINE.search(lines[-1])):
        lines.pop()
    body = "\n".join(lines).rstrip()
    return (body or reply), reply


def split_action(output: str) -> tuple[str, str, str]:
    """(action, brand rules, reply for the user) from the model's output."""
    match = ACTION_PATTERN.search(output)
    # Drop the instruction, but keep a reply written on the same line.
    reply = ACTION_PATTERN.sub(
        lambda m: "" if m.group(1).lower() in ("save_brand_rules", "make_preview", "export") else m.group(2).strip(" \t|*_`") + "\n",
        output,
    ).strip()
    if not match:
        return "none", "", reply
    return match.group(1).lower(), match.group(2).strip(" \t|:*_`"), reply


def export_enabled() -> bool:
    return bool(EXPORT_SERVICE_URL and EXPORT_API_KEY)


def screenshot_limit_reply() -> str:
    return SCREENSHOT_LIMIT_REPLY if export_enabled() else SCREENSHOT_LIMIT_NO_EXPORT_REPLY


def has_exportable(ctx: Context, sender: str) -> bool:
    return bool(chat_screenshots(ctx, sender) or get_for_chat(ctx, sender, "last_review"))


def export_status(ctx: Context, sender: str) -> str:
    if not export_enabled():
        return "Export status: not available"
    return "Export status: available, " + (
        "something can be exported" if has_exportable(ctx, sender) else "nothing to export yet"
    )


def log_turn(ctx: Context, sender: str, user_text: str, attached: int, reply: str) -> None:
    """Keep what was said in this chat, so an export can include what the user asked for."""
    saved = get_for_chat(ctx, sender, "chat_log")
    entries = list(saved) if isinstance(saved, list) else []
    if attached:
        user_text = f"[sent {attached} screenshot{'s' if attached > 1 else ''}] {user_text}".strip()
    entries += [["user", user_text[:800]], ["agent", reply[:1200]]]
    save_for_chat(ctx, sender, "chat_log", entries[-MAX_LOG_ENTRIES:])


IMAGE_REF = re.compile(r"!\[([^\]]*)\]\((screenshot|preview):(\d+)\)")


def clean_image_refs(markdown: str, screenshots: set[int], previews: int) -> str:
    """Drop image placements for screenshots or previews that don't exist."""
    def keep(match: re.Match) -> str:
        number = int(match.group(3))
        ok = number in screenshots if match.group(2) == "screenshot" else 1 <= number <= previews
        return match.group(0) if ok else ""
    return IMAGE_REF.sub(keep, markdown)


def preview_status(screenshot_id: str | None) -> str:
    return f"Screenshot available for a preview: {'yes' if screenshot_id else 'no'}"


async def ask_model(
    ctx: Context, sender: str, content: str | list, screenshot_id: str | None
) -> tuple[str, bool, tuple[str, str] | None]:
    """(reply, True if the model answered, ("preview", instructions) or ("export", title)
    to do after the reply, or None), after doing what the model decided."""
    if not allow_model_call(sender):
        return RATE_LIMIT_REPLY, False, None
    rules = get_for_chat(ctx, sender, "brand_rules")
    system = f"{SYSTEM_PROMPT}\n\n{export_status(ctx, sender)}\n\nBrand rules saved in this chat: " + (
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
        return reply, True, ("preview", detail)
    elif action == "export":
        if not export_enabled():
            return EXPORT_UNAVAILABLE_REPLY, True, None
        if not has_exportable(ctx, sender):
            return EXPORT_NOTHING_REPLY, True, None
        if sender in _exports_in_flight:
            return EXPORT_BUSY_REPLY, True, None
        if not _allow(_export_calls, sender, MAX_EXPORTS_PER_HOUR):
            return EXPORT_LIMIT_REPLY, True, None
        _exports_in_flight.add(sender)  # claimed now; run_export releases it
        return reply, True, ("export", detail or "Design review")
    return reply, True, None


async def run_review(
    ctx: Context,
    sender: str,
    note: str,
    images: list,
    screenshot_id: str | None,
    stored: list[str | None] | None = None,
) -> tuple[str, tuple[str, str] | None]:
    """Review the screenshots; screenshot_id is the stored one a preview can edit and
    stored has each image's storage id (None if it can't be kept)."""
    stored = stored if stored is not None else [None] * len(images)
    numbers = screenshot_numbers(ctx, sender, stored)
    prompt = REVIEW_PROMPT + (REVIEW_ENDING_WITH_PREVIEW if screenshot_id else REVIEW_ENDING)
    prompt += f"\n{preview_status(screenshot_id)}\n"
    if export_enabled():
        prompt += (
            "Add one more short line at the very end: you can also ask me to export this chat "
            "as an action list, a PDF for a designer or a Markdown file for a coding agent.\n"
        )
    labels = [f"image {i} is screenshot {n}" for i, n in enumerate(numbers, 1) if n]
    if labels:
        prompt += (
            f"The images are numbered in this chat: {'; '.join(labels)}. "
            "When you review more than one, say which screenshot each point is about.\n"
        )
    if note:
        prompt += (
            f'\nThe user\'s message with this screenshot: "{note}"\n'
            "If it gives brand rules, save them and apply them in this review."
        )
    content = [{"type": "text", "text": prompt}]
    for url in images:
        content.append({"type": "image_url", "image_url": {"url": url}})
    reply, answered, followup = await ask_model(ctx, sender, content, screenshot_id)
    review = reply
    if answered and reply not in SYSTEM_NOTICES:
        # The chat's own closing lines (preview offer, "ask me anything") stay in the
        # message but are not part of the saved review, so exports never show them.
        review, reply = split_ending(reply)
        save_for_chat(ctx, sender, "last_review", review)
        keep = [i for i in stored if i]
        if keep:
            add_screenshots(ctx, sender, keep)
        # Numbers the last review covers, so follow-ups can say which it is about.
        kept = chat_screenshots(ctx, sender)
        covered = [kept.index(i) + 1 for i in keep if i in kept]
        if covered:
            save_review(ctx, sender, covered, review)
            save_for_chat(ctx, sender, "last_review_shots", covered)
        else:
            clear_for_chat(ctx, sender, "last_review_shots")
        # The screenshot a preview edits always belongs to the latest review.
        if screenshot_id:
            save_for_chat(ctx, sender, "last_screenshot", screenshot_id)
        else:
            clear_for_chat(ctx, sender, "last_screenshot")
        # Said after saving, so the note isn't part of the saved review.
        unkept = [i for i, ref in enumerate(stored, 1) if ref is None]
        if unkept:
            which = "this screenshot" if len(images) == 1 else f"image {', '.join(map(str, unkept))}"
            reply += (
                f"\n\nNote: I couldn't keep {which} (it is over 2 MB, or I couldn't download it), "
                "so it was reviewed but can't be previewed or exported."
            )
    return reply, followup


async def run_chat(ctx: Context, sender: str, message: str) -> tuple[str, tuple[str, str] | None]:
    """Answer a message that came without a screenshot."""
    review = get_for_chat(ctx, sender, "last_review")
    screenshot_id = get_for_chat(ctx, sender, "last_screenshot")
    count = len(chat_screenshots(ctx, sender))
    covered = get_for_chat(ctx, sender, "last_review_shots")
    earlier = earlier_reviews(ctx, sender, review)
    prompt = (
        f"{CHAT_PROMPT}\n\n"
        f"Your last review in this chat:\n{review or 'none yet'}\n"
        f"{earlier or ''}{chr(10) * 2 if earlier else ''}"
        f"{preview_status(screenshot_id)}\n"
        f"{screenshots_status(count, covered if isinstance(covered, list) else None)}\n\n"
        f'The user\'s message: "{message}"'
    )
    reply, _, followup = await ask_model(ctx, sender, prompt, screenshot_id)
    return reply, followup


async def build_reply(
    ctx: Context, sender: str, text: str, attachments: list[ResourceContent]
) -> tuple[str, tuple[str, str] | None]:
    """(reply text, ("preview", ...) or ("export", ...) to do after it, or None). Runs under
    the reply deadline."""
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
        stored: list[str | None] = []  # storage id of each image; None for a web link
        screenshot_id = None  # first one stored in Agentverse: a preview can edit it
        for item, data_url in zip(attachments, results):
            if data_url and not isinstance(data_url, BaseException):
                # Scheme, host and metadata keys only: shows how each chat client sends images.
                ref = getattr(data_url, "ref", str(item.resource_id)) if data_url.startswith("data:") else None
                kind = (
                    "web link, passed to the model" if ref is None
                    else "web link, downloaded" if ref.startswith("link:")
                    else "stored in Agentverse"
                )
                ctx.logger.info(f"Attachment {kind}: {describe_attachment(item)}")
                images.append(data_url)
                stored.append(ref)  # None: can't be kept for previews or exports
                if screenshot_id is None and ref:
                    screenshot_id = ref
            else:
                ctx.logger.warning(
                    f"Attachment {item.resource_id} could not be read: {data_url}"
                )
        if not images:
            # They meant to send a screenshot; don't answer something else.
            return ATTACHMENT_UNREADABLE_REPLY, None
        if over_screenshot_limit(ctx, sender, stored):
            return screenshot_limit_reply(), None
        return await run_review(ctx, sender, text[:MAX_TEXT_CHARS], images, screenshot_id, stored)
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
        save_preview(ctx, sender, screenshot_id, url)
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


EXPORT_PROMPT = """Write the action list for this chat, for a designer or a coding agent who has not seen it. It will be turned into a slide deck (PDF) and a Markdown file.

Use only what the reviews and the chat below say. Don't invent problems, numbers or colors.
Format, in plain markdown, in this order:
- One short summary paragraph, no heading. Name each screen by what it is, as shown in the screenshot (its product or page name), never by a name a fix suggests.
- Then one section per screenshot that has a review, in screenshot order, headed "## Screenshot N: what the screen is". Under it, its actions as a numbered list that keeps counting across sections (the second section continues the number). Within a section, most important first.
- Each action is: a bold one-line title, then three bullets: "Where:" (the exact element), "Change:" (one exact fix with the text, hex colors, px sizes or spacing to use), "Why:" (one line).
- One action per problem. Merge actions that fix the same thing, and don't add a generic "all text" or "all spacing" action when specific ones already cover it.
- Every Change is one decision: no alternatives ("or"), and never "consider", "ensure" or "immediately". If a review hedged, pick the option that fits the screen.
- Include every change the user asked for in the chat.
- Don't place images: each screenshot and its preview are added automatically after the list.
- Never copy the chat's own lines: preview offers, "ask me anything", export tips.
- End with a "## Brand rules" section only if brand rules are saved, listing exactly those rules and nothing else. Colors a review suggested are not brand rules.
No ACTION line. Reply in the user's language."""

# Image placements the service doesn't know about are removed; the service adds any
# screenshot or preview the list doesn't place after the list.


def export_request_text(ctx: Context, sender: str, shots: list[str], previews: list) -> str:
    parts = [EXPORT_PROMPT, f"\nScreenshots in this chat: {len(shots)}, numbered 1 to {len(shots)}."]
    if previews:
        parts.append(
            "Previews made: " + "; ".join(
                f"preview {k}" + (f" (of screenshot {p['screenshot']})" if p.get("screenshot") else "")
                for k, p in enumerate(previews, 1)
            ) + "."
        )
    reviews = earlier_reviews(ctx, sender, None, limit=12000)
    parts.append(f"\nReviews by screenshot:\n{reviews or 'none'}")
    log = get_for_chat(ctx, sender, "chat_log")
    lines = [f"{'User' if role == 'user' else 'You'}: {text}" for role, text in (log if isinstance(log, list) else [])]
    kept, used = [], 0
    for line in reversed(lines):  # newest first, so the cap drops the oldest
        if used + len(line) > 12000:
            break
        kept.append(line)
        used += len(line)
    parts.append("\nThe chat so far:\n" + ("\n".join(reversed(kept)) or "none"))
    return "\n".join(parts)


async def build_export(ctx: Context, sender: str, title: str) -> str:
    """Write the action list, upload the screenshots, ask the service for the files.
    Returns the message with the download links."""
    shots = chat_screenshots(ctx, sender)
    previews = get_for_chat(ctx, sender, "previews")
    previews = [p for p in previews if isinstance(p, dict) and p.get("url")] if isinstance(previews, list) else []
    reviews = get_for_chat(ctx, sender, "reviews")
    reviews = dict(reviews) if isinstance(reviews, dict) else {}
    rules = get_for_chat(ctx, sender, "brand_rules")
    if not allow_model_call(sender):
        return RATE_LIMIT_REPLY
    system = "You are Design Reviewer, a senior product designer. Reply in plain markdown." + (
        f"\nSaved brand rules for this chat:\n{rules}" if rules else ""
    )
    output = await asyncio.to_thread(
        call_model,
        ctx,
        [{"role": "system", "content": system},
         {"role": "user", "content": export_request_text(ctx, sender, shots, previews)}],
        max_tokens=EXPORT_MAX_TOKENS,
        timeout=EXPORT_MODEL_TIMEOUT_SECONDS,
    )
    _, _, action_list = split_action(output.replace("\r\n", "\n"))
    if not action_list:
        raise export_client.ExportError("the model wrote no action list")

    session = export_client.new_session_id()
    slots = asyncio.Semaphore(4)

    async def send_screenshot(number: int, screenshot_id: str) -> None:
        async with slots:
            data_url = await asyncio.to_thread(fetch_stored_image, ctx.agent.identity, screenshot_id)
            data, mime_type = export_client.decode_data_url(data_url)
            await asyncio.to_thread(
                export_client.upload_screenshot,
                EXPORT_SERVICE_URL, EXPORT_API_KEY, session, number, data, mime_type,
            )

    results = await asyncio.gather(
        *(send_screenshot(n, sid) for n, sid in enumerate(shots, 1)), return_exceptions=True
    )
    sent = {n for n, result in enumerate(results, 1) if not isinstance(result, BaseException)}
    skipped = [n for n in range(1, len(shots) + 1) if n not in sent]
    for number in skipped:
        ctx.logger.warning(f"Screenshot {number} not exported: {type(results[number - 1]).__name__}")

    payload = {
        "session": session,
        "title": title[:100],
        "action_list": clean_image_refs(action_list, sent, len(previews)),
        "reviews": {str(k): str(v) for k, v in reviews.items()},
        "previews": [
            {"url": p["url"], **({"screenshot": p["screenshot"]} if isinstance(p.get("screenshot"), int) else {})}
            for p in previews
        ],
        "client_id": export_client.client_id(sender),
    }
    result = await asyncio.to_thread(export_client.request_export, EXPORT_SERVICE_URL, EXPORT_API_KEY, payload)
    text = (
        "Your export is ready:\n\n"
        f"- [Download the PDF (for a designer)]({result['pdf_url']})\n"
        f"- [Download the ZIP with Markdown and images (for a coding agent)]({result['zip_url']})\n\n"
        "The links work for about 24 hours, then the files are deleted."
    )
    if skipped:
        text += f"\n\nScreenshot{'s' if len(skipped) > 1 else ''} {', '.join(map(str, skipped))} couldn't be included."
    warnings = result.get("warnings")
    if isinstance(warnings, list) and warnings:
        text += "\n\nNote: " + "; ".join(str(w)[:150] for w in warnings[:3])
    return text


async def run_export(ctx: Context, sender: str, title: str) -> None:
    """Make the export and send the links as a new message."""
    try:
        text = await asyncio.wait_for(build_export(ctx, sender, title), timeout=EXPORT_DEADLINE_SECONDS)
    except Exception as exc:
        ctx.logger.warning(f"Export failed: {type(exc).__name__}: {str(exc)[:200]}")
        text = EXPORT_FAILED_REPLY
    finally:
        _exports_in_flight.discard(sender)
    await ctx.send(sender, create_text_chat(text))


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
        reply, followup = await asyncio.wait_for(
            build_reply(ctx, sender, text, attachments),
            timeout=REPLY_DEADLINE_SECONDS,
        )
    except asyncio.TimeoutError:
        ctx.logger.warning(f"Reply deadline of {REPLY_DEADLINE_SECONDS}s exceeded")
        reply, followup = ERROR_REPLY, None
    try:
        await ctx.send(sender, create_text_chat(reply))
    except BaseException:
        if followup:  # claimed in ask_model, never started
            (_previews_in_flight if followup[0] == "preview" else _exports_in_flight).discard(sender)
        raise
    if reply not in SYSTEM_NOTICES:
        log_turn(ctx, sender, text, len(attachments), reply)
    # A preview or an export takes longer than the reply deadline: it follows as its own
    # message. Awaited here, not run as a background task: a hosted agent stops a handler's
    # background work as soon as the handler returns, so it never arrived.
    if followup:
        kind, detail = followup
        if kind == "export":
            await run_export(ctx, sender, detail)
        else:
            await run_preview(ctx, sender, detail)


@protocol.on_message(ChatAcknowledgement)
async def handle_ack(ctx: Context, sender: str, msg: ChatAcknowledgement):
    pass
