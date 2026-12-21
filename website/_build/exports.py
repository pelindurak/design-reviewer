"""Builds the sample export files the demo links to, with the real export service code: a PDF
slide deck and a zip per sample, plus a "-brand" pair in the demo's brand colors and fonts, and the slide images the demo shows.
Usage, from the repo root, with the export service's Python (needs network for the brand fonts, and
`uv pip install pypdfium2` in that environment for the slide images):
export-service/.venv/Scripts/python website/_build/exports.py website"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "..", "export-service")]
import pypdfium2  # noqa: E402

import exporter  # noqa: E402
from content import BRAND, BRAND_LIST, SAMPLES  # noqa: E402

# PDF pages shown in the demo: cover, first section divider, first action.
SLIDES = (0, 2, 4)
SLIDE_WIDTH = 480

root = sys.argv[1]
out = os.path.join(root, "assets", "exports")
os.makedirs(out, exist_ok=True)


def action_list(s, branded):
    """The sample's review in the format the agent asks the model to write."""
    primary = "#0F766E (your brand color)" if branded else s["default_primary"]
    fill = lambda t: t.replace("{{primary}}", primary)
    lines = [fill(s["verdict"]), "", f"## Screenshot 1: {s['title']}", ""]
    for i, f in enumerate(s["fixes"], 1):
        lines += [f"{i}. **{fill(f['el'])}**", f"    - Where: {fill(f['el'])}",
                  f"    - Change: {fill(f['fix'])}", f"    - Why: {fill(f['problem'])}"]
    lines += ["", "## Smaller notes", ""]
    lines += [f"- **{key}:** {fill(value)}" for key, value in s["notes"].items()]
    lines += [f"- **What works:** {fill(s['works'])}"]
    if branded:
        lines += ["", "## Brand rules", ""] + [f"- {rule}" for rule in BRAND_LIST]
    return "\n".join(lines)


for s in SAMPLES:
    with open(os.path.join(root, "assets", "samples", f"{s['id']}-before.png"), "rb") as fh:
        screenshot = exporter.clean_upload(fh.read(), "image/png", "The sample")
    for branded in (False, True):
        body = {"title": f"{s['title']}: what to fix", "action_list": action_list(s, branded)}
        if branded:
            body["brand"] = BRAND
        export = exporter.parse_request(body, {1: screenshot})
        pdf, archive = exporter.build_files(export)
        if export.warnings:
            sys.exit(f"{s['id']}: {export.warnings}")
        suffix = "-brand" if branded else ""
        for name, data in ((f"{s['id']}-action-list{suffix}.pdf", pdf), (f"{s['id']}-for-coding-agents{suffix}.zip", archive)):
            with open(os.path.join(out, name), "wb") as fh:
                fh.write(data)
        document = pypdfium2.PdfDocument(pdf)
        for number, index in enumerate(SLIDES, 1):
            page = document[index]
            image = page.render(scale=SLIDE_WIDTH / page.get_width()).to_pil().convert("RGB")
            image.save(os.path.join(out, f"{s['id']}-slide-{number}{suffix}.jpg"), quality=85)
print(sorted(os.listdir(out)))
