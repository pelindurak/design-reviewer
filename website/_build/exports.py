"""Builds the sample export files the demo links to: a PDF action list and a zip for coding agents, per sample.
Usage: python3 exports.py <website root>"""
import base64, html, io, os, re, sys, zipfile
from playwright.sync_api import sync_playwright
sys.path.insert(0, os.path.dirname(__file__))
from content import SAMPLES, review_markdown

root = sys.argv[1]
out = os.path.join(root, "assets", "exports")
os.makedirs(out, exist_ok=True)
PRIMARY = None  # exports use each sample's default suggestion


def md_inline(t):
    t = html.escape(t)
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)


def page_html(s, img_b64):
    p = s["default_primary"]
    fixes = "".join(
        f"<li><b>{md_inline(f['el'])}</b><div class=pr>{md_inline(f['problem'])}</div><div class=fx><span>Fix</span>{md_inline(f['fix'].replace('{{primary}}', p))}</div></li>"
        for f in s["fixes"])
    notes = "".join(f"<div class=note><b>{html.escape(k)}</b><p>{md_inline(v)}</p></div>" for k, v in s["notes"].items())
    return f"""<!doctype html><meta charset=utf-8><style>
@page {{ size: 1280px 720px; margin: 0 }}
* {{ box-sizing: border-box }} body {{ margin:0; font-family: Inter, Arial, sans-serif; color:#0f172a }}
.slide {{ width:1280px; height:720px; padding:56px 64px; page-break-after: always; position:relative; overflow:hidden }}
.cover {{ background: linear-gradient(135deg,#0b1033,#2b2a7a 60%,#1b6f86); color:#fff }}
.cover h1 {{ font-size:56px; margin:150px 0 12px; font-weight:800 }} .cover p {{ font-size:22px; color:#cdd3f5; margin:0 }}
.tag {{ font-size:15px; font-weight:700; letter-spacing:.08em; color:#f6b26b }}
.foot {{ position:absolute; bottom:40px; left:64px; font-size:14px; color:#9aa3d6 }}
h2 {{ font-size:30px; margin:0 0 6px }} .verdict {{ font-size:17px; color:#334155; margin:0 0 24px; max-width:1100px }}
.row {{ display:flex; gap:36px }} .shot {{ flex:0 0 460px }} .shot img {{ width:100%; border:1px solid #e2e8f0; border-radius:10px; max-height:520px; object-fit:contain; object-position:top }}
ol {{ margin:0; padding-left:22px; font-size:15px; line-height:1.45 }} li {{ margin-bottom:16px }} .pr {{ color:#475569; margin-top:3px }}
.fx {{ margin-top:6px; background:#eef2ff; border-radius:8px; padding:8px 10px }} .fx span {{ font-weight:700; color:#3730a3; margin-right:6px }}
.grid {{ display:grid; grid-template-columns:1fr 1fr; gap:22px }} .note {{ border:1px solid #e2e8f0; border-radius:12px; padding:18px 20px }}
.note b {{ font-size:17px }} .note p {{ margin:6px 0 0; font-size:15px; line-height:1.5; color:#334155 }}
.works {{ margin-top:22px; background:#ecfdf5; border-radius:12px; padding:16px 20px; font-size:15px; color:#065f46 }}
</style>
<div class="slide cover"><div class=tag>DESIGN REVIEWER · ACTION LIST</div><h1>{html.escape(s['title'])}: what to fix</h1><p>{html.escape(s['subtitle'])} · {html.escape(s['note'])}</p>
<div class=foot>Sample export from the Design Reviewer demo. The real export is generated from your own chat.</div></div>
<div class=slide><h2>Top 3 fixes, in order</h2><p class=verdict>{md_inline(s['verdict'])}</p>
<div class=row><div class=shot><img src="data:image/png;base64,{img_b64}"></div><ol>{fixes}</ol></div></div>
<div class=slide><h2>Notes</h2><p class=verdict>Smaller changes after the top 3.</p><div class=grid>{notes}</div><div class=works><b>What works:</b> {md_inline(s['works'])}</div></div>
"""


with sync_playwright() as pw:
    b = pw.chromium.launch(executable_path="/usr/bin/google-chrome")
    for s in SAMPLES:
        img = os.path.join(root, "assets", "samples", f"{s['id']}-before.png")
        data = open(img, "rb").read()
        pg = b.new_page()
        pg.set_content(page_html(s, base64.b64encode(data).decode()))
        pg.wait_for_timeout(200)
        pg.pdf(path=os.path.join(out, f"{s['id']}-action-list.pdf"), width="1280px", height="720px", print_background=True)
        md = (f"# Action list: {s['title']}\n\n_Sample export from the Design Reviewer demo._\n\n"
              f"Screenshot: `screenshots/{s['file']}`\nNote from the user: {s['note']}\n\n"
              f"Apply these changes in order. Keep everything else the same.\n\n"
              + review_markdown(s, s["default_primary"]) + "\n")
        with zipfile.ZipFile(os.path.join(out, f"{s['id']}-for-coding-agents.zip"), "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("action-list.md", md)
            z.writestr(f"screenshots/{s['file']}", data)
    b.close()
print(sorted(os.listdir(out)))
