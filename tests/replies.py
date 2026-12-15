"""Judge what a reply communicates, not how it is worded.

Each checker looks for the facts a user needs, in any phrasing, so rewording a reply
does not break a test but dropping information does. test_replies.py tests the checkers."""
import re

import protocols


def _has(pattern, reply):
    return re.search(pattern, reply or "", re.IGNORECASE) is not None


_IMAGE = r"(?:screen\s?shots?|images?|pictures?|photos?|png|jpe?g)"
_NEGATIVE = (r"(?:\bno\b|\bnot\b|\bnone\b|\bnothing\b|n['’]t\b|\bcannot\b|\bunable\b|\bfailed\b|"
             r"\bwithout\b|\bmissing\b|\bnever\b)")


def greets(reply):
    """The reply opens with a greeting."""
    return _has(r"^\W*(?:hi|hello|hey|hiya|howdy|welcome|greetings|good (?:morning|afternoon|evening|day))\b", reply)


def asks_for_screenshot(reply):
    return _has(rf"\b(?:attach|send|share|upload|add|drop)\w*\b[^.?!\n]{{0,60}}\b{_IMAGE}\b", reply)


def missing_help_topics(reply):
    """The help menu topics the reply leaves out; empty for a full menu."""
    images, calls = protocols.MAX_IMAGES_PER_MESSAGE, protocols.MAX_MODEL_CALLS_PER_HOUR
    topics = {
        "attach a screenshot": asks_for_screenshot(reply),
        "file types": _has(r"\bpng\b", reply) and _has(r"\bjpe?g\b", reply),
        "follow-ups": _has(r"follow[- ]?ups?|ask (?:me )?(?:anything|questions)", reply),
        "save brand rules": _has(r"brand rules:", reply),
        "show brand rules": _has(r"(?:show|view|see) (?:my |your )?brand rules", reply),
        "clear brand rules": _has(r"(?:clear|delete|reset) (?:my |your )?brand rules", reply),
        "screenshot limit": _has(rf"\b{images}\b[^.\n]{{0,30}}{_IMAGE}", reply),
        "hourly limit": _has(rf"\b{calls}\b[^.\n]{{0,60}}\bhour", reply),
    }
    return [topic for topic, present in topics.items() if not present]


def is_help_menu(reply):
    return not missing_help_topics(reply)


def says_image_missing(reply):
    """No image arrived, or it could not be opened."""
    return any(_has(_NEGATIVE, s) and _has(rf"{_IMAGE}|attachment|file", s)
               for s in re.split(r"(?<=[.?!])\s|\n", reply or ""))


def says_no_review(reply, fix_number=None):
    """There is no earlier review (to take this numbered fix from)."""
    return (_has(rf"{_NEGATIVE}[^.?!\n]{{0,60}}\breview", reply)
            and (fix_number is None or _has(rf"\b{fix_number}\b", reply)))


def says_failed(reply):
    return _has(r"fail|timed? ?out|went wrong|error|problem|could ?n['’]t", reply) and _has(r"again|retry", reply)


def says_rate_limited(reply):
    return (_has(r"limit", reply) and _has(rf"\b{protocols.MAX_MODEL_CALLS_PER_HOUR}\b", reply)
            and _has(r"hour", reply))


def says_rules_saved(reply):
    return _has(r"\b(?:saved|stored|remember\w*|noted)\b", reply) and _has(r"brand rules", reply) \
        and not says_nothing_saved(reply)


def says_nothing_saved(reply):
    return _has(r"nothing (?:was |has been )?(?:saved|stored)|(?:not|n['’]t) (?:been )?(?:saved?|stored?)", reply)


def says_no_rules(reply):
    return _has(rf"{_NEGATIVE}[^.?!\n]{{0,40}}\b(?:brand )?rules", reply) and _has(r"brand rules:", reply)


def says_rules_cleared(reply):
    return _has(r"clear|delet|remov|reset", reply) and _has(r"rules", reply) and not says_no_rules(reply)


def says_rules_too_long(reply):
    return (_has(r"too long|shorten|under|at most|maximum", reply)
            and str(protocols.MAX_BRAND_RULES_CHARS) in reply.replace(",", "")
            and says_nothing_saved(reply))
