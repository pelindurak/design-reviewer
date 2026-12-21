"""The look of one PDF: the default style, or the user's brand colors and fonts.

The request's `brand` object is optional: {"primary", "text", "background",
"heading_font", "body_font"}. Colors are hex codes; fonts are Google Fonts family
names, downloaded from Google Fonts only. Anything missing, unreadable or
unavailable keeps the default.
"""
import io
import os
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass

import reportlab
from reportlab.lib.fonts import addMapping
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

COLOR_KEYS = ("primary", "text", "background")
FONT_KEYS = ("heading_font", "body_font")
HEX = re.compile(r"#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})")
FAMILY = re.compile(r"[A-Za-z][A-Za-z0-9 ]{0,39}")
FONT_URL = re.compile(r"src:\s*url\((https://fonts\.gstatic\.com/[^)\s]+\.ttf)\)")
MAX_FONT_BYTES = 3_000_000
FONT_TIMEOUT_SECONDS = 5

_FONT_DIR = os.path.join(os.path.dirname(reportlab.__file__), "fonts")


def _register(name: str, source) -> set[int]:
    """Register one face and return the characters it has."""
    font = TTFont(name, source)
    pdfmetrics.registerFont(font)
    return set(font.face.charToGlyph)


for _name, _file in (("Vera", "Vera.ttf"), ("Vera-Bold", "VeraBd.ttf"), ("Vera-Italic", "VeraIt.ttf"), ("Vera-BoldItalic", "VeraBI.ttf")):
    _register(_name, os.path.join(_FONT_DIR, _file))
pdfmetrics.registerFontFamily("Vera", normal="Vera", bold="Vera-Bold", italic="Vera-Italic", boldItalic="Vera-BoldItalic")
VERA_GLYPHS = set(TTFont("check", os.path.join(_FONT_DIR, "Vera.ttf")).face.charToGlyph)


@dataclass(frozen=True)
class Theme:
    ink: str = "#111214"
    paper: str = "#f4f1ea"
    accent: str = "#ff4f2b"
    accent_deep: str = "#e03d1b"   # the big number on an accent slide
    accent_text: str = "#ff4f2b"   # accent-colored text and marks on paper
    on_accent: str = "#111214"     # text on an accent slide
    cover_accent: str = "#ff4f2b"  # accent on the dark cover
    link: str = "#c2410c"
    regular: str = "Vera"
    bold: str = "Vera-Bold"
    italic: str = "Vera-Italic"
    glyphs: frozenset = frozenset(VERA_GLYPHS)


DEFAULT = Theme()


# ---------------------------------------------------------------- colors

def _rgb(code: str) -> tuple:
    code = code.lstrip("#")
    if len(code) == 3:
        code = "".join(c * 2 for c in code)
    return tuple(int(code[i:i + 2], 16) for i in (0, 2, 4))


def _code(rgb) -> str:
    return "#" + "".join(f"{round(v):02x}" for v in rgb)


def _luminance(code: str) -> float:
    def channel(v):
        v /= 255
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4

    r, g, b = (channel(v) for v in _rgb(code))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    low, high = sorted((_luminance(a), _luminance(b)))
    return (high + 0.05) / (low + 0.05)


def _mix(code: str, other: str, amount: float) -> str:
    return _code(x + (y - x) * amount for x, y in zip(_rgb(code), _rgb(other)))


def _readable(code: str, background: str, ratio: float, toward: str) -> str:
    """The color, moved toward `toward` until it stands out enough from the background."""
    for step in range(11):
        mixed = _mix(code, toward, step / 10)
        if contrast(mixed, background) >= ratio:
            return mixed
    return toward


def _colors(given: dict) -> dict:
    out = {}
    paper = given.get("background", "")
    # White cards and dark text are part of the layout, so only a light background fits.
    if paper and _luminance(paper) >= 0.6:
        out["paper"] = _code(_rgb(paper))
    paper = out.get("paper", DEFAULT.paper)
    ink = given.get("text", "")
    if ink and contrast(ink, paper) >= 7:
        out["ink"] = _code(_rgb(ink))
    ink = out.get("ink", DEFAULT.ink)
    primary = given.get("primary", "")
    if primary:
        accent = _code(_rgb(primary))
        on_accent = max(("#ffffff", ink), key=lambda c: contrast(c, accent))
        out.update(
            accent=accent,
            on_accent=on_accent,
            accent_deep=_mix(accent, "#000000" if on_accent == "#ffffff" else "#ffffff", 0.18),
            accent_text=_readable(accent, paper, 3, ink),
            cover_accent=_readable(accent, ink, 2.5, "#ffffff"),
            link=_readable(accent, "#ffffff", 4.5, "#000000"),
        )
    return out


# ---------------------------------------------------------------- fonts

def _download(url: str, limit: int) -> bytes:
    # A plain client gets TrueType files from Google Fonts, which ReportLab can read.
    request = urllib.request.Request(url, headers={"User-Agent": "design-reviewer-export"})
    with urllib.request.urlopen(request, timeout=FONT_TIMEOUT_SECONDS) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError("font file too large")
    return data


def fetch_font(family: str, weight: int) -> bytes:
    """One weight of a Google Fonts family as TrueType. Raises if it isn't there."""
    # The css2 API gives the whole font (Latin Extended too); the older one leaves it out.
    query = urllib.parse.urlencode({"family": f"{family}:wght@{weight}"})
    css = _download(f"https://fonts.googleapis.com/css2?{query}", 100_000).decode()
    match = FONT_URL.search(css)
    if not match:
        raise ValueError("no TrueType file")
    return _download(match.group(1), MAX_FONT_BYTES)


_loaded: dict[str, tuple] = {}


def _load_family(family: str, fetch) -> tuple[str, str, frozenset]:
    """(regular face, bold face, characters both have) for a family."""
    key = family.lower()
    if key not in _loaded:
        regular = "brand-" + key.replace(" ", "-")
        bold = regular + "-bold"
        glyphs = _register(regular, io.BytesIO(fetch(family, 400)))
        try:
            glyphs &= _register(bold, io.BytesIO(fetch(family, 700)))
        except Exception:  # some display families have one weight only
            bold = regular
        for is_bold in (0, 1):
            for is_italic in (0, 1):
                addMapping(regular, is_bold, is_italic, bold if is_bold else regular)
        if bold != regular:
            addMapping(bold, 0, 0, bold)
            addMapping(bold, 1, 0, bold)
        _loaded[key] = (regular, bold, frozenset(glyphs))
    return _loaded[key]


def make_theme(given: dict | None, text: str, warnings: list, fetch=fetch_font) -> Theme:
    """The theme for one document. `text` is everything the PDF will print: a font that
    lacks one of its letters is not used."""
    given = given or {}
    fields = _colors({k: v for k, v in given.items() if k in COLOR_KEYS and HEX.fullmatch(v or "")})
    letters = {ord(c) for c in text if c.isalpha() and ord(c) in VERA_GLYPHS}
    families = {}
    for key in FONT_KEYS:
        family = " ".join((given.get(key) or "").split())
        if not FAMILY.fullmatch(family):
            continue
        try:
            loaded = _load_family(family, fetch)
        except Exception:
            warnings.append(f"The font {family} isn't available, so the default font is used")
            continue
        if not letters <= loaded[2]:
            warnings.append(f"The font {family} lacks letters in this document, so the default font is used")
            continue
        families[key] = loaded
    # One family given: it is used for both.
    heading = families.get("heading_font") or families.get("body_font")
    body = families.get("body_font") or families.get("heading_font")
    if heading and body:
        fields.update(regular=body[0], bold=heading[1], italic=body[0], glyphs=heading[2] & body[2])
    return Theme(**fields)
