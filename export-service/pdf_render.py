"""Markdown to PDF with ReportLab. Handles what a written action list needs:
headings, paragraphs, bold/italic/code/links, lists, quotes, code blocks, tables,
rules and images. Uses the Vera font that ships with ReportLab, so no font is
downloaded; characters it lacks are replaced with "?".
"""
import io
import os
import re
import textwrap
from xml.sax.saxutils import escape

import reportlab
from markdown_it import MarkdownIt
from markdown_it.tree import SyntaxTreeNode
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    HRFlowable,
    Image,
    KeepTogether,
    ListFlowable,
    ListItem,
    Paragraph,
    Preformatted,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

_FONT_DIR = os.path.join(os.path.dirname(reportlab.__file__), "fonts")
for _name, _file in (("Vera", "Vera.ttf"), ("Vera-Bold", "VeraBd.ttf"), ("Vera-Italic", "VeraIt.ttf"), ("Vera-BoldItalic", "VeraBI.ttf")):
    pdfmetrics.registerFont(TTFont(_name, os.path.join(_FONT_DIR, _file)))
pdfmetrics.registerFontFamily("Vera", normal="Vera", bold="Vera-Bold", italic="Vera-Italic", boldItalic="Vera-BoldItalic")
_GLYPHS = TTFont("check", os.path.join(_FONT_DIR, "Vera.ttf")).face.charToGlyph

PAGE_W, PAGE_H = A4
MARGIN = 20 * mm
CONTENT_W = PAGE_W - 2 * MARGIN
MAX_IMAGE_H = 125 * mm
INK, MUTED, RULE = colors.HexColor("#1f2933"), colors.HexColor("#6b7280"), colors.HexColor("#d1d5db")


def _style(name, **kw):
    base = dict(fontName="Vera", fontSize=10, leading=14.5, textColor=INK, spaceAfter=6)
    base.update(kw)
    return ParagraphStyle(name, **base)


STYLES = {
    "body": _style("body"),
    "h1": _style("h1", fontName="Vera-Bold", fontSize=22, leading=27, spaceAfter=4, spaceBefore=0),
    "h2": _style("h2", fontName="Vera-Bold", fontSize=15, leading=19, spaceBefore=14, spaceAfter=6),
    "h3": _style("h3", fontName="Vera-Bold", fontSize=12, leading=16, spaceBefore=10, spaceAfter=4),
    "h4": _style("h4", fontName="Vera-Bold", fontSize=10, leading=14, spaceBefore=8, spaceAfter=3, textColor=MUTED),
    "caption": _style("caption", fontSize=8, leading=11, textColor=MUTED, spaceAfter=10),
    "date": _style("date", textColor=MUTED, spaceAfter=14),
    "quote": _style("quote", fontName="Vera-Italic", textColor=MUTED),
    "cell": _style("cell", fontSize=9, leading=12, spaceAfter=0),
    "code": ParagraphStyle("code", fontName="Courier", fontSize=8.5, leading=11, textColor=INK, backColor=colors.HexColor("#f3f4f6"), borderPadding=5, spaceAfter=8, spaceBefore=2),
}


def clean(text: str) -> str:
    """Replace characters the font lacks, and control characters."""
    return "".join(c if (ord(c) in _GLYPHS and c >= " ") or c in "\n\t" else "?" for c in text)


def _inline(node: SyntaxTreeNode) -> list:
    """Markup strings and image nodes, in order, for an inline node."""
    parts: list = []
    buf: list[str] = []

    def walk(n: SyntaxTreeNode):
        t = n.type
        if t == "text":
            buf.append(escape(clean(n.content)))
        elif t in ("softbreak",):
            buf.append(" ")
        elif t == "hardbreak":
            buf.append("<br/>")
        elif t == "code_inline":
            buf.append(f'<font name="Courier" backColor="#eef0f2">{escape(clean(n.content))}</font>')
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
                buf.append(f'<a href="{escape(href, {chr(34): "&quot;"})}" color="#1d4ed8"><u>')
            for c in n.children:
                walk(c)
            if ok:
                buf.append("</u></a>")
        elif t == "image":
            parts.append("".join(buf))
            buf.clear()
            parts.append(n)
        elif t in ("html_inline",):
            buf.append(escape(clean(n.content)))
        else:
            for c in n.children:
                walk(c)

    for child in node.children:
        walk(child)
    parts.append("".join(buf))
    return parts


class Renderer:
    def __init__(self, images: dict[str, bytes]):
        self.images = images

    def _image(self, node: SyntaxTreeNode) -> list:
        data = self.images.get(node.attrs.get("src", ""))
        alt = "".join(c.content for c in node.walk() if c.type == "text").strip()
        if data is None:
            return [Paragraph(escape(clean(alt)), STYLES["caption"])] if alt else []
        w, h = ImageReader(io.BytesIO(data)).getSize()
        scale = min(CONTENT_W / w, MAX_IMAGE_H / h)
        img = Image(io.BytesIO(data), width=w * scale, height=h * scale)
        img.hAlign = "LEFT"
        block = [img] + ([Paragraph(escape(clean(alt)), STYLES["caption"])] if alt else [Spacer(1, 8)])
        return [KeepTogether(block)]

    def _paragraph(self, node: SyntaxTreeNode, style: str = "body") -> list:
        out = []
        for part in _inline(node):
            if isinstance(part, str):
                if part.strip():
                    out.append(Paragraph(part, STYLES[style]))
            else:
                out += self._image(part)
        return out

    def block(self, node: SyntaxTreeNode) -> list:
        t = node.type
        if t == "heading":
            level = min(int(node.tag[1]), 4)
            flows = self._paragraph(node.children[0], f"h{level}")
            for f in flows[:1]:
                f.keepWithNext = True
            return flows
        if t == "paragraph":
            return self._paragraph(node.children[0])
        if t in ("bullet_list", "ordered_list"):
            items = [ListItem(self.blocks(li.children) or [Spacer(1, 1)]) for li in node.children]
            kwargs = dict(bulletFontName="Vera", bulletFontSize=10, leftIndent=16, bulletDedent=14)
            if t == "ordered_list":
                start = int((node.attrs or {}).get("start", 1))
                return [ListFlowable(items, bulletType="1", start=start, bulletFormat="%s.", **kwargs), Spacer(1, 4)]
            return [ListFlowable(items, bulletType="bullet", start="•", **kwargs), Spacer(1, 4)]
        if t in ("fence", "code_block"):
            lines = []
            for line in clean(node.content.rstrip("\n")).split("\n"):
                lines += textwrap.wrap(line, 95, replace_whitespace=False, drop_whitespace=False) or [""]
            return [Preformatted("\n".join(lines), STYLES["code"])]
        if t == "blockquote":
            inner = self.blocks(node.children)
            for f in inner:
                if isinstance(f, Paragraph):
                    f.style = STYLES["quote"]
            table = Table([[inner]], colWidths=[CONTENT_W])
            table.setStyle(TableStyle([("LINEBEFORE", (0, 0), (0, -1), 2, RULE), ("LEFTPADDING", (0, 0), (-1, -1), 10)]))
            return [table, Spacer(1, 6)]
        if t == "hr":
            return [HRFlowable(width="100%", color=RULE, spaceBefore=6, spaceAfter=8)]
        if t == "table":
            return self._table(node)
        if t == "html_block":
            text = node.content.strip()
            return [Paragraph(escape(clean(text)), STYLES["body"])] if text else []
        return []

    def _table(self, node: SyntaxTreeNode) -> list:
        rows = []
        for section in node.children:  # thead, tbody
            for tr in section.children:
                cells = []
                for cell in tr.children:
                    markup = "".join(p for p in _inline(cell.children[0]) if isinstance(p, str)) if cell.children else ""
                    if section.type == "thead":
                        markup = f"<b>{markup}</b>"
                    cells.append(Paragraph(markup, STYLES["cell"]))
                rows.append(cells)
        if not rows:
            return []
        columns = max(len(r) for r in rows)
        rows = [r + [""] * (columns - len(r)) for r in rows]
        table = Table(rows, colWidths=[CONTENT_W / columns] * columns, repeatRows=1)
        table.setStyle(TableStyle([
            ("GRID", (0, 0), (-1, -1), 0.5, RULE), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f3f4f6")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ]))
        return [table, Spacer(1, 8)]

    def blocks(self, nodes) -> list:
        flows = []
        for n in nodes:
            flows += self.block(n)
        return flows


def render_pdf(markdown: str, images: dict[str, bytes], title: str) -> bytes:
    """Build the PDF. images maps the Markdown's image paths to their bytes."""
    tree = SyntaxTreeNode(MarkdownIt("commonmark").enable(["table", "strikethrough"]).parse(markdown))
    flows = Renderer(images).blocks(tree.children)
    # The document's second line is its date: give it a quiet style.
    for f in flows[1:2]:
        if isinstance(f, Paragraph) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", f.text or ""):
            f.style = STYLES["date"]
    out = io.BytesIO()

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont("Vera", 8)
        canvas.setFillColor(MUTED)
        canvas.drawString(MARGIN, 10 * mm, clean(title)[:90])
        canvas.drawRightString(PAGE_W - MARGIN, 10 * mm, str(doc.page))
        canvas.restoreState()

    doc = SimpleDocTemplate(
        out, pagesize=A4, leftMargin=MARGIN, rightMargin=MARGIN, topMargin=MARGIN, bottomMargin=18 * mm,
        title=clean(title), author="Design Reviewer",
    )
    doc.build(flows or [Spacer(1, 1)], onFirstPage=footer, onLaterPages=footer)
    return out.getvalue()
