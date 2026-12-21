"""Brand styling: colors stay readable, bad input keeps the default, fonts fall back. No network."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import reportlab

import brand
import exporter
import pdf_render

VERA = open(os.path.join(os.path.dirname(reportlab.__file__), "fonts", "Vera.ttf"), "rb").read()


def check(name, ok):
    print(("PASS " if ok else "FAIL ") + name)
    assert ok, name


def missing(family, weight):
    raise ValueError("not found")


check("no brand keeps the default", brand.make_theme(None, "text", []) == brand.DEFAULT)
check("invalid colors are ignored", brand.make_theme({"primary": "red", "background": "#12"}, "", []) == brand.DEFAULT)
for code in ("#0F766E", "#FFE600", "#001133", "#ffffff"):
    t = brand.make_theme({"primary": code}, "", [])
    check(f"{code} stays readable", brand.contrast(t.on_accent, t.accent) >= 4
          and brand.contrast(t.accent_text, t.paper) >= 3 and brand.contrast(t.link, "#ffffff") >= 4.5)
dark = brand.make_theme({"background": "#101010", "text": "#eeeeee"}, "", [])
check("a dark background and light text keep the default", dark == brand.DEFAULT)

warnings = []
theme = brand.make_theme({"body_font": "Missing Font"}, "text", warnings, fetch=missing)
check("an unavailable font falls back with a warning", theme.regular == "Vera" and len(warnings) == 1)
warnings = []
theme = brand.make_theme({"body_font": "../etc/passwd"}, "text", warnings, fetch=missing)
check("a bad family name is never fetched", theme.regular == "Vera" and not warnings)
theme = brand.make_theme({"body_font": "Test Sans"}, "text", [], fetch=lambda f, w: VERA)
check("an available font is used", theme.regular == "brand-test-sans" and theme.bold == "brand-test-sans-bold")

pdf = pdf_render.render_pdf("# Title\n\nSome **bold** text.\n\n## Part\n\n1. **Fix**\n    - Change: #0F766E\n", {}, "Title",
                            brand.make_theme({"primary": "#0F766E", "body_font": "Test Sans"}, "Title", [], fetch=missing))
check("a branded PDF renders", pdf.startswith(b"%PDF"))
request = exporter.parse_request({"action_list": "x", "brand": {"primary": "#0F766E", "other": "y"}}, {})
check("only known brand keys are kept", request.brand == {"primary": "#0F766E"})
print("\nAll brand checks passed.")
