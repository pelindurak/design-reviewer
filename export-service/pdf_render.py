"""Markdown to a slide-deck PDF (16:9) with ReportLab, styled like a brand guideline.

The action list is read as a document and laid out as slides:
  - `# Title` and the date line become the cover;
  - the paragraphs before the first `##` become a statement slide;
  - each `##` heading gets a divider slide;
  - each item of a numbered list becomes an action slide (big number, title, and its
    "Label: value" bullets as cards, with a swatch for every hex color in it);
  - a bullet list under a `##` heading becomes a grid of cards (brand rules);
  - images become picture slides; `###` headings with images and `####` text become
    the screenshot and review slides;
  - anything else becomes columns of text.
Colors and fonts come from the theme (brand.py): the default uses the Vera font that
ships with ReportLab; characters the font lacks are replaced with "?". Wording comes only from the document itself.
"""
import io
import re
from contextvars import ContextVar
from xml.sax.saxutils import escape

from markdown_it import MarkdownIt
from markdown_it.tree import SyntaxTreeNode
from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfgen import canvas as pdfcanvas
from reportlab.platypus import Flowable, ListFlowable, ListItem, Paragraph, Preformatted, Spacer, Table, TableStyle, HRFlowable

import brand

# The look of the document being rendered (per thread: requests can run side by side).
_THEME: ContextVar[brand.Theme] = ContextVar("theme", default=brand.DEFAULT)

# Slide geometry, in points (a 13.33 x 7.5 inch slide).
SW, SH = 960, 540
M = 56
TOP = SH - 96      # top of the content area
BOT = 68           # bottom of the content area
CW = SW - 2 * M

MUTED = colors.HexColor("#6b685f")
RULE = colors.HexColor("#d8d3c7")
CARD = colors.white
DARK_MUTED = colors.HexColor("#9c988d")
DARK_RULE = colors.HexColor("#2d2e33")


def T() -> brand.Theme:
    return _THEME.get()


def C(name: str):
    """A color of the current theme."""
    return colors.HexColor(getattr(T(), name))


def themes() -> dict:
    return {
        "light": dict(bg=C("paper"), fg=C("ink"), sub=MUTED, line=RULE),
        "dark": dict(bg=C("ink"), fg=C("paper"), sub=DARK_MUTED, line=DARK_RULE),
        "accent": dict(bg=C("accent"), fg=C("on_accent"), sub=C("on_accent"), line=C("accent_deep")),
    }


HEX = re.compile(r"#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b")
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
LABELED = re.compile(r"^\s*(?:<[bi]>)*\s*([^:<>]{1,28}?)\s*:\s*(?:</[bi]>)*\s*(.*)$", re.S)


def clean(text: str) -> str:
    """Replace characters the font lacks, and control characters."""
    glyphs = T().glyphs
    for symbol, plain in (("→", "->"), ("←", "<-"), ("≥", ">="), ("≤", "<=")):
        if ord(symbol) not in glyphs:
            text = text.replace(symbol, plain)
    return "".join(c if (ord(c) in glyphs and c >= " ") or c in "\n\t" else "?" for c in text)


def _pstyle(name, size, leading=None, font=None, color=None, after=6, before=0):
    font, color = font or T().regular, color or C("ink")
    return ParagraphStyle(name, fontName=font, fontSize=size, leading=leading or size * 1.45,
                          textColor=color, spaceAfter=after, spaceBefore=before)


def text_styles(size: float) -> dict:
    """Styles for running text, scaled from a base font size."""
    return {
        "body": _pstyle("body", size, size * 1.5, after=size * 0.55),
        "h1": _pstyle("h1", size * 1.9, size * 2.2, T().bold, after=size * 0.4, before=size * 0.6),
        "h2": _pstyle("h2", size * 1.5, size * 1.8, T().bold, after=size * 0.4, before=size * 0.6),
        "h3": _pstyle("h3", size * 1.2, size * 1.5, T().bold, after=size * 0.3, before=size * 0.5),
        "h4": _pstyle("h4", size, size * 1.4, T().bold, MUTED, after=size * 0.3, before=size * 0.4),
        "quote": _pstyle("quote", size, size * 1.5, T().italic, MUTED),
        "cell": _pstyle("cell", size * 0.85, size * 1.2, after=0),
        "code": ParagraphStyle("code", fontName="Courier", fontSize=size * 0.8, leading=size, textColor=C("ink"),
                               backColor=colors.HexColor("#ebe7dd"), borderPadding=4, spaceAfter=size * 0.6),
    }


# ---------------------------------------------------------------- markdown helpers

def _inline(node: SyntaxTreeNode) -> list:
    """Markup strings and image nodes, in order, for an inline node."""
    parts: list = []
    buf: list[str] = []

    def walk(n: SyntaxTreeNode):
        t = n.type
        if t == "text":
            buf.append(escape(clean(n.content)))
        elif t == "softbreak" or t == "hardbreak":
            buf.append("<br/>")
        elif t == "code_inline":
            buf.append(f'<font name="Courier" backColor="#ebe7dd">{escape(clean(n.content))}</font>')
        elif t in ("strong", "em", "s"):
            tag = {"strong": "b", "em": "i", "s": "strike"}[t]
            buf.append(f"<{tag}>")
            for c in n.children:
                walk(c)
            buf.append(f"</{tag}>")
        elif t == "link":
            href = n.attrs.get("href", "")
            ok = re.match(r"(https?://|mailto:)", href, re.I)
            if ok:
                buf.append(f'<a href="{escape(href, {chr(34): "&quot;"})}" color="{T().link}"><u>')
            for c in n.children:
                walk(c)
            if ok:
                buf.append("</u></a>")
        elif t == "image":
            parts.append("".join(buf))
            buf.clear()
            parts.append(n)
        elif t == "html_inline":
            buf.append(escape(clean(n.content)))
        else:
            for c in n.children:
                walk(c)

    for child in node.children:
        walk(child)
    parts.append("".join(buf))
    return parts


def _plain(node: SyntaxTreeNode) -> str:
    return clean("".join(c.content for c in node.walk() if c.type in ("text", "code_inline"))).strip()


def _markup(node: SyntaxTreeNode) -> str:
    """The inline markup of a paragraph or heading, images left out."""
    inline = node.children[0] if node.children else None
    if inline is None:
        return ""
    return "".join(p for p in _inline(inline) if isinstance(p, str)).strip()


def _images_in(node: SyntaxTreeNode) -> list:
    inline = node.children[0] if node.children else None
    return [p for p in _inline(inline) if not isinstance(p, str)] if inline is not None else []


def _hexes(text: str) -> list[str]:
    seen: list[str] = []
    for h in HEX.findall(text):
        if h.lower() not in [s.lower() for s in seen]:
            seen.append(h)
    return seen[:6]


def _color(hex_code: str):
    try:
        if len(hex_code) == 4:  # "#333": ReportLab would read it as a number, not as shorthand
            hex_code = "#" + "".join(c * 2 for c in hex_code[1:])
        return colors.HexColor(hex_code)
    except (ValueError, TypeError):
        return None


# ---------------------------------------------------------------- flowables

class Swatches(Flowable):
    """A row of color chips, one per hex code."""

    def __init__(self, hexes):
        super().__init__()
        self.hexes = [h for h in hexes if _color(h)]

    def wrap(self, w, h):
        self.width = w
        self.height = 62
        return w, 62

    def draw(self):
        c = self.canv
        for i, h in enumerate(self.hexes):
            x = i * 76
            c.setFillColor(_color(h))
            c.setStrokeColor(RULE)
            c.setLineWidth(0.6)
            c.roundRect(x, 20, 64, 36, 5, stroke=1, fill=1)
            c.setFillColor(MUTED)
            c.setFont(T().regular, 7.5)
            c.drawString(x, 6, h.upper())

    def getSpaceAfter(self):
        return 6

    def getSpaceBefore(self):
        return 0


class Card(Flowable):
    """A labelled block of text. The emphasized one is a white card with an accent bar."""

    PAD = 14

    def __init__(self, label: str, markup: str, size: float, emphasized: bool = False):
        super().__init__()
        self.label = clean(label).upper()
        self.emphasized = emphasized
        style = _pstyle("card", size, size * 1.45, T().bold if emphasized else T().regular, C("ink") if emphasized else colors.HexColor("#3d3b36"), after=0)
        self.para = Paragraph(markup or " ", style)

    def wrap(self, w, h):
        self.width = w
        inner = w - 2 * self.PAD - (6 if self.emphasized else 0)
        self.ph = self.para.wrap(inner, 1e6)[1]
        self.label_h = 14 if self.label else 0
        self.height = self.PAD + self.label_h + self.ph + self.PAD
        return w, self.height

    def draw(self):
        c = self.canv
        x = self.PAD + (6 if self.emphasized else 0)
        if self.emphasized:
            c.setFillColor(CARD)
            c.setStrokeColor(RULE)
            c.setLineWidth(0.6)
            c.roundRect(0, 0, self.width, self.height, 6, stroke=1, fill=1)
            c.setFillColor(C("accent"))
            c.rect(0, 0, 5, self.height, stroke=0, fill=1)
        else:
            c.setStrokeColor(RULE)
            c.setLineWidth(0.6)
            c.line(0, self.height, self.width, self.height)
        if self.label:
            c.setFillColor(MUTED)
            spaced(c, x, self.height - self.PAD - 8, self.label, T().bold, 7.5, 1.3)
        self.para.drawOn(c, x, self.PAD)

    def getSpaceAfter(self):
        return 10

    def getSpaceBefore(self):
        return 0


# ---------------------------------------------------------------- slides

class Slide:
    def __init__(self, label: str = "", kind: str = "light", chrome: bool = True):
        self.label, self.kind, self.chrome = label, kind, chrome
        self.ops: list = []

    def op(self, fn):
        self.ops.append(fn)

    def place(self, flow: Flowable, x: float, y_top: float, h: float):
        self.ops.append(lambda c, f=flow, x=x, y=y_top - h: f.drawOn(c, x, y))

    def draw(self, c, number: int, total: int, title: str):
        t = themes()[self.kind]
        c.setFillColor(t["bg"])
        c.rect(0, 0, SW, SH, stroke=0, fill=1)
        for fn in self.ops:
            fn(c)
        if not self.chrome:
            return
        c.setStrokeColor(t["line"])
        c.setLineWidth(0.6)
        c.line(M, SH - 60, SW - M, SH - 60)
        c.line(M, 50, SW - M, 50)
        c.setFillColor(t["fg"])
        spaced(c, M, SH - 46, clean(self.label).upper()[:80], T().bold, 7.5, 1.4)
        c.setFillColor(t["sub"])
        spaced(c, SW - M, SH - 46, "DESIGN REVIEWER", T().bold, 7.5, 1.4, right=True)
        spaced(c, M, 31, clean(title)[:90], T().regular, 7.5, 0.4)
        spaced(c, SW - M, 31, f"{number:02d} / {total:02d}", T().regular, 7.5, 0.4, right=True)


def _fit_image(data: bytes, max_w: float, max_h: float):
    reader = ImageReader(io.BytesIO(data))
    w, h = reader.getSize()
    scale = min(max_w / w, max_h / h)
    return reader, w * scale, h * scale


def spaced(c, x, y, text, font, size, space, right=False):
    """Draw letter-spaced text (the canvas has no letter-spacing call of its own)."""
    if right:
        x -= pdfmetrics.stringWidth(text, font, size) + space * len(text)
    t = c.beginText(x, y)
    t.setFont(font, size)
    t.setCharSpace(space)
    t.textOut(text)
    t.setCharSpace(0)  # the setting would otherwise carry on into the following text
    c.drawText(t)


_CANV = pdfcanvas.Canvas(io.BytesIO())


def _wrap(flow, width, height=1e6):
    """Measure a flowable (some, like lists, need a canvas to do it)."""
    return flow.wrapOn(_CANV, width, height)


def fill(make_slide, flows, x, col_w, columns, gutter, top=TOP, bottom=BOT) -> list:
    """Place flowables top to bottom, column by column, onto as many slides as needed."""
    slides = [make_slide()]
    col, y = 0, top
    queue = list(flows)

    def advance():
        nonlocal col, y
        col += 1
        y = top
        if col >= columns:
            col = 0
            slides.append(make_slide())

    while queue:
        f = queue.pop(0)
        cx = x + col * (col_w + gutter)
        before = f.getSpaceBefore() if y != top else 0
        avail = y - before - bottom
        _, h = _wrap(f, col_w, 1e6)
        if h <= avail + 0.5:
            slides[-1].place(f, cx, y - before, h)
            y -= before + h + f.getSpaceAfter()
            continue
        parts = []
        try:
            parts = f.split(col_w, avail)
        except Exception:  # not every flowable can be split
            parts = []
        if len(parts) >= 2:
            _, ph = _wrap(parts[0], col_w, avail)
            if ph <= avail + 0.5:
                slides[-1].place(parts[0], cx, y - before, ph)
                queue = parts[1:] + queue
                advance()
                continue
        if y == top:  # empty column and still too tall: draw it anyway
            slides[-1].place(f, cx, y, h)
            y = bottom
            continue
        queue.insert(0, f)
        advance()
    return slides


class _Para:
    """A paragraph of ready markup, standing in for a markdown node."""

    type = "paragraph"

    def __init__(self, markup: str):
        self.markup = markup


class Renderer:
    """Running text: paragraphs, lists, quotes, code, tables and rules."""

    def __init__(self, size: float = 11.5, cards: bool = False):
        self.s = text_styles(size)
        self.size = size
        self.cards = cards  # "**Label:** text" paragraphs become cards
        self.first_card = True

    def _paragraph(self, node: SyntaxTreeNode, style: str = "body") -> list:
        out = []
        for part in _inline(node):
            if isinstance(part, str) and part.strip():
                out.append(Paragraph(part, self.s[style]))
        return out

    def block(self, node) -> list:
        if isinstance(node, _Para):
            m = LABELED.match(node.markup) if self.cards and node.markup.lstrip().startswith("<b>") else None
            if m and m.group(2):
                first, self.first_card = self.first_card, False
                return [Card(re.sub(r"<[^>]+>", "", m.group(1)), m.group(2), self.size * (1.25 if first else 1.05), first)]
            return [Paragraph(node.markup, self.s["body"])]
        t = node.type
        if t == "heading":
            return self._paragraph(node.children[0], f"h{min(int(node.tag[1]), 4)}")
        if t == "paragraph":
            return self._paragraph(node.children[0])
        if t in ("bullet_list", "ordered_list"):
            items = [ListItem(self.blocks(li.children) or [Spacer(1, 1)]) for li in node.children]
            kwargs = dict(bulletFontName=T().regular, bulletFontSize=self.size * 0.9, leftIndent=22, bulletDedent=20)
            if t == "ordered_list":
                start = int((node.attrs or {}).get("start", 1))
                return [ListFlowable(items, bulletType="1", start=start, bulletFormat="%s.", **kwargs), Spacer(1, 4)]
            return [ListFlowable(items, bulletType="bullet", start="•", **kwargs), Spacer(1, 4)]
        if t in ("fence", "code_block"):
            lines = []
            import textwrap
            for line in clean(node.content.rstrip("\n")).split("\n"):
                lines += textwrap.wrap(line, 70, replace_whitespace=False, drop_whitespace=False) or [""]
            return [Preformatted("\n".join(lines), self.s["code"])]
        if t == "blockquote":
            inner = self.blocks(node.children)
            for f in inner:
                if isinstance(f, Paragraph):
                    f.style = self.s["quote"]
            table = Table([[inner]], colWidths=[380])
            table.setStyle(TableStyle([("LINEBEFORE", (0, 0), (0, -1), 2, C("accent")), ("LEFTPADDING", (0, 0), (-1, -1), 10)]))
            return [table, Spacer(1, 6)]
        if t == "hr":
            return [HRFlowable(width="100%", color=RULE, spaceBefore=6, spaceAfter=8)]
        if t == "table":
            return self._table(node)
        if t == "html_block":
            text = node.content.strip()
            return [Paragraph(escape(clean(text)), self.s["body"])] if text else []
        return []

    def _table(self, node: SyntaxTreeNode) -> list:
        rows = []
        for section in node.children:
            for tr in section.children:
                cells = []
                for cell in tr.children:
                    markup = "".join(p for p in _inline(cell.children[0]) if isinstance(p, str)) if cell.children else ""
                    cells.append(Paragraph(f"<b>{markup}</b>" if section.type == "thead" else markup, self.s["cell"]))
                rows.append(cells)
        if not rows:
            return []
        columns = max(len(r) for r in rows)
        rows = [r + [""] * (columns - len(r)) for r in rows]
        table = Table(rows, colWidths=[380 / columns] * columns, repeatRows=1)
        table.setStyle(TableStyle([
            ("GRID", (0, 0), (-1, -1), 0.5, RULE), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#ebe7dd")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ]))
        return [table, Spacer(1, 8)]

    def blocks(self, nodes) -> list:
        flows = []
        for n in nodes:
            flows += self.block(n)
        return flows


class Deck:
    def __init__(self, images: dict[str, bytes], title: str):
        self.images, self.title = images, title
        self.slides: list[Slide] = []
        self.action_count = 0
        self.section_count = 0

    # ---- cover and dividers

    def cover(self, title: str, date: str):
        s = Slide(kind="dark", chrome=False)
        size = 58 if len(title) <= 22 else 44 if len(title) <= 50 else 34
        para = Paragraph(escape(clean(title)), _pstyle("cover", size, size * 1.08, T().bold, C("paper"), after=0))
        _, h = _wrap(para, 660, 1e6)

        def art(c):
            c.setFillColor(C("cover_accent"))
            c.circle(SW - 70, SH - 40, 250, stroke=0, fill=1)
            c.setFillColor(C("ink"))
            c.circle(SW - 70, SH - 40, 150, stroke=0, fill=1)
            c.setFillColor(C("paper"))
            c.circle(SW - 70, SH - 40, 58, stroke=0, fill=1)
            c.setFillColor(C("cover_accent"))
            c.rect(M, 170 + h + 34, 46, 5, stroke=0, fill=1)
            c.setFillColor(DARK_MUTED)
            spaced(c, M, 170 + h + 54, "DESIGN REVIEWER", T().bold, 8, 1.6)
            if date:
                spaced(c, M, 90, clean(date), T().bold, 8, 1.6)

        s.op(art)
        s.place(para, M, 170 + h, h)
        self.slides.append(s)

    def divider(self, title: str):
        self.section_count += 1
        s = Slide(kind="accent", chrome=False)
        size = 46 if len(title) <= 40 else 34
        para = Paragraph(escape(clean(title)), _pstyle("div", size, size * 1.1, T().bold, C("on_accent"), after=0))
        _, h = _wrap(para, 720, 1e6)
        number = f"{self.section_count:02d}"

        def art(c):
            c.setFillColor(C("accent_deep"))
            c.setFont(T().bold, 230)
            c.drawRightString(SW - M + 10, SH - 250, number)
            c.setFillColor(C("on_accent"))
            c.rect(M, 150 + h + 24, 46, 5, stroke=0, fill=1)

        s.op(art)
        s.place(para, M, 150 + h, h)
        self.slides.append(s)

    # ---- text

    def text(self, label: str, flows: list, columns: int = 2):
        if flows:
            self.slides += fill(lambda: Slide(label), flows, M, (CW - 32) / columns, columns, 32)

    # ---- actions

    def action(self, label: str, title_markup: str, rows: list, extra: list):
        self.action_count += 1
        number = f"{self.action_count:02d}"
        title_plain = re.sub(r"<[^>]+>", "", title_markup)
        tsize = 28 if len(title_plain) <= 40 else 23 if len(title_plain) <= 75 else 19
        tpara = Paragraph(title_markup or " ", _pstyle("at", tsize, tsize * 1.18, T().bold, C("ink"), after=0))
        _, th = _wrap(tpara, 290, 1e6)
        all_text = " ".join(re.sub(r"<[^>]+>", " ", v) for _, v in rows) + " " + " ".join(extra)
        hexes = _hexes(all_text)

        def flows_at(scale):
            size = 15 * scale
            out = []
            emphasize = 1 if len(rows) >= 3 else -1
            for i, (lab, val) in enumerate(rows):
                out.append(Card(lab, val, size * (1.25 if i == emphasize else 1), i == emphasize))
                if i == emphasize and hexes:
                    out.append(Swatches(hexes))
            if rows and emphasize < 0 and hexes:
                out.append(Swatches(hexes))
            for text in extra:
                out.append(Card("", text, size))
            return out

        for scale in (1.0, 0.9, 0.8, 0.7):
            flows = flows_at(scale)
            if sum(_wrap(f, SW - 2 * M - 350, 1e6)[1] + f.getSpaceAfter() for f in flows) <= TOP - BOT:
                break

        def make():
            s = Slide(label)

            def art(c):
                c.setFillColor(C("accent_text"))
                c.setFont(T().bold, 92)
                c.drawString(M - 4, TOP - 70, number)
                c.setStrokeColor(RULE)
                c.setLineWidth(0.6)
                c.line(M + 318, BOT, M + 318, TOP)

            s.op(art)
            s.place(tpara, M, TOP - 100, th)
            return s

        self.slides += fill(make, flows, M + 350, SW - M - (M + 350), 1, 0)

    # ---- card grid (brand rules and the like)

    def cards(self, label: str, items: list):
        size = 13.5
        slides = [Slide(label)]
        col, y = 0, TOP
        cw = (CW - 20) / 2
        row_h = 0
        pending: list = []

        def flush_row():
            nonlocal y, col, row_h, pending
            for item in pending:
                item()
            y -= row_h + 14
            col, row_h, pending = 0, 0, []

        for markup in items:
            hexes = _hexes(re.sub(r"<[^>]+>", " ", markup))
            has_swatch = bool(_color(hexes[0])) if hexes else False
            left = 92 if has_swatch else 24
            para = Paragraph(markup or " ", _pstyle("cg", size, size * 1.45, after=0))
            _, ph = _wrap(para, cw - left - 20, 1e6)
            h = max(92, ph + 36)
            if col == 0 and y - max(row_h, h) < BOT:
                slides.append(Slide(label))
                y = TOP
            elif col == 1 and y - max(row_h, h) < BOT:
                flush_row()
                slides.append(Slide(label))
                y = TOP
            x = M + col * (cw + 20)
            slide = slides[-1]

            def draw(c, x=x, y0=y, h=h, hexes=hexes, has_swatch=has_swatch, para=para, ph=ph, left=left):
                c.setFillColor(CARD)
                c.setStrokeColor(RULE)
                c.setLineWidth(0.6)
                c.roundRect(x, y0 - h, cw, h, 6, stroke=1, fill=1)
                if has_swatch:
                    c.setFillColor(_color(hexes[0]))
                    c.setStrokeColor(RULE)
                    c.roundRect(x + 16, y0 - h + 24, 56, 46, 5, stroke=1, fill=1)
                    c.setFillColor(MUTED)
                    c.setFont(T().regular, 7.5)
                    c.drawString(x + 16, y0 - h + 10, hexes[0].upper())
                else:
                    c.setFillColor(C("accent"))
                    c.rect(x, y0 - h, 5, h, stroke=0, fill=1)
                para.drawOn(c, x + left, y0 - h + (h - ph) / 2)

            slide.op(draw)
            row_h = max(row_h, h)
            col += 1
            if col == 2:
                y -= row_h + 14
                col, row_h = 0, 0
        self.slides += slides

    # ---- pictures

    def figure(self, label: str, pictures: list):
        """pictures: list of (bytes, caption)."""
        if not pictures:
            return
        s = Slide(label)
        n = len(pictures)
        gap = 28
        cell_w = (CW - gap * (n - 1)) / n
        cap_h = 22 if n > 1 else 0
        max_h = TOP - BOT + 14 - cap_h
        x = M
        for data, caption in pictures:
            try:
                reader, w, h = _fit_image(data, cell_w, max_h)
            except Exception:
                continue
            ox = x + (cell_w - w) / 2 if n == 1 else x
            top = TOP + 14 - max(0, (max_h - h) / 2)

            def draw(c, reader=reader, w=w, h=h, ox=ox, top=top, caption=caption):
                c.setFillColor(RULE)
                c.rect(ox + 5, top - h - 5, w, h, stroke=0, fill=1)
                c.setFillColor(colors.white)
                c.rect(ox, top - h, w, h, stroke=0, fill=1)
                c.drawImage(reader, ox, top - h, w, h, mask="auto")
                c.setStrokeColor(RULE)
                c.setLineWidth(0.6)
                c.rect(ox, top - h, w, h, stroke=1, fill=0)
                if caption and n > 1:
                    c.setFillColor(MUTED)
                    spaced(c, ox, top - h - 18, clean(caption).upper()[:50], T().bold, 7.5, 1.2)

            s.op(draw)
            x += cell_w + gap
        self.slides.append(s)


# ---------------------------------------------------------------- markdown to deck

def _action_item(node: SyntaxTreeNode):
    """(title markup, [(label, value markup)], [extra text markup], [image nodes]) for a list item."""
    title, rows, extra, images = "", [], [], []
    for child in node.children:
        if child.type == "paragraph":
            for part in _inline(child.children[0]):
                if not isinstance(part, str):
                    images.append(part)
            text = _markup(child)
            if not title:
                title = re.sub(r"</?b>", "", text)
            elif text:
                extra.append(text)
        elif child.type in ("bullet_list", "ordered_list"):
            for li in child.children:
                para = next((c for c in li.children if c.type == "paragraph"), None)
                if para is None:
                    continue
                images += _images_in(para)
                text = _markup(para)
                m = LABELED.match(text)
                rows.append((re.sub(r"<[^>]+>", "", m.group(1)), m.group(2)) if m and m.group(2) else ("", text))
    return title, rows, extra, images


def build_deck(markdown: str, images: dict[str, bytes], title: str) -> Deck:
    tree = SyntaxTreeNode(MarkdownIt("commonmark").enable(["table", "strikethrough"]).parse(markdown))
    nodes = list(tree.children)
    deck = Deck(images, title)

    doc_title, date, i = title, "", 0
    if nodes and nodes[0].type == "heading" and nodes[0].tag == "h1":
        doc_title = _plain(nodes[0].children[0]) or title
        i = 1
        if i < len(nodes) and nodes[i].type == "paragraph" and DATE.fullmatch(_plain(nodes[i].children[0])):
            date = _plain(nodes[i].children[0])
            i += 1
    deck.cover(doc_title, date)

    label, sub = "", ""
    buf: list = []        # nodes of running text waiting to be laid out
    pics: list = []       # (bytes, caption) waiting for a picture slide

    def picture(node) -> tuple | None:
        src = node.attrs.get("src", "")
        data = images.get(src)
        alt = "".join(c.content for c in node.walk() if c.type == "text").strip()
        return (data, alt) if data else None

    def flush_text():
        nonlocal buf
        if buf:
            big = deck.section_count == 0 and not sub
            size = 11.5
            if big:
                for size in (26, 22, 19, 16, 14, 12):
                    flows = Renderer(size).blocks(buf)
                    if sum(_wrap(f, 720, 1e6)[1] + f.getSpaceAfter() for f in flows) <= TOP - BOT:
                        break
                deck.slides += fill(lambda: Slide(label), flows, M, 720, 1, 0)
            else:
                deck.text(label, Renderer(13, cards=True).blocks(buf), 2)
            buf = []

    def flush_pics():
        nonlocal pics
        if pics:
            deck.figure(label, pics)
            pics = []

    for node in nodes[i:]:
        t = node.type
        if t == "heading":
            flush_text()
            flush_pics()
            text = _plain(node.children[0])
            level = int(node.tag[1])
            if level <= 2:
                deck.divider(text)
                label, sub = text, ""
            elif level == 3:
                label, sub = text, text
            else:
                label = f"{sub} — {text}" if sub else text
            continue
        if t == "paragraph":
            for part in _inline(node.children[0]):
                if isinstance(part, str):
                    if part.strip():
                        flush_pics()
                        buf.append(_Para(part))
                else:
                    flush_text()
                    pic = picture(part)
                    if pic:
                        pics.append(pic)
            continue
        flush_pics()
        if t == "ordered_list" and not sub:
            flush_text()
            for item in node.children:
                a_title, rows, extra, item_images = _action_item(item)
                deck.action(label, a_title, rows, extra)
                for img in item_images:
                    pic = picture(img)
                    if pic:
                        deck.figure(label, [pic])
            continue
        if t == "bullet_list" and not sub and deck.section_count > 0:
            flush_text()
            items = []
            for li in node.children:
                para = next((c for c in li.children if c.type == "paragraph"), None)
                if para is not None:
                    items.append(_markup(para))
            deck.cards(label, items)
            continue
        buf.append(node)
    flush_text()
    flush_pics()
    return deck


def render_pdf(markdown: str, images: dict[str, bytes], title: str, theme: brand.Theme = brand.DEFAULT) -> bytes:
    """Build the PDF. images maps the Markdown's image paths to their bytes."""
    token = _THEME.set(theme)
    try:
        deck = build_deck(markdown, images, title)
        out = io.BytesIO()
        c = pdfcanvas.Canvas(out, pagesize=(SW, SH))
        c.setTitle(clean(title))
        c.setAuthor("Design Reviewer")
        total = len(deck.slides)
        for n, slide in enumerate(deck.slides, 1):
            slide.draw(c, n, total, deck.title)
            c.showPage()
        c.save()
        return out.getvalue()
    finally:
        _THEME.reset(token)
