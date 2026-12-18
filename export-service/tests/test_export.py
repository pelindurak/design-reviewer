"""Export service checks. Real HTTP on a local port, with the repo's mockup images and a
fake preview download: no network calls.

Run from export-service/:   .venv/Scripts/python tests/test_export.py
"""
import base64
import http.client
import contextlib
import io
import json
import pathlib
import re
import sys
import threading
import urllib.error
import urllib.request
import zipfile

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
MOCKUPS = HERE.parents[1] / "tests" / "mockups"

import config  # noqa: E402
import exporter  # noqa: E402
import pdf_render  # noqa: E402
import server  # noqa: E402
from store import Store  # noqa: E402
import tempfile  # noqa: E402

KEY = "test-key"


def check(name, cond, detail=""):
    assert cond, f"FAIL {name}: {detail}"
    print("PASS", name)


def shot(number, file="01-bad-landing.png", mime="image/png"):
    data = base64.b64encode((MOCKUPS / file).read_bytes()).decode()
    return {"number": number, "mime_type": mime, "data": data}


PNG_PREVIEW = (MOCKUPS / "02-good-landing.png").read_bytes()
PREVIEW_URL = "https://eye.art/api/images/895d38ac-36ad-4fc5-8533-ccbaa1b773e5"
fetched = []


def fake_fetch(url):
    fetched.append(url)
    if url.endswith("broken"):
        raise OSError("expired")
    return PNG_PREVIEW


ACTION_LIST = """# Action list

## 1. Make the main button stand out (high)
Change the button to solid teal `#0F766E` with white text. Şu başlığı büyüt: “Ücretsiz dene”.

![Screenshot 1](screenshot:1)

![Preview with the fix](preview:1)

- keep the **headline** short
- link: [docs](https://example.com)

| Item | Fix |
|---|---|
| Hero | Bigger |
"""

BODY = {
    "title": "Landing page review",
    "action_list": ACTION_LIST,
    "screenshots": [shot(1), shot(2, "03-bad-mobile-signup.png"), shot(3, "05-bad-pricing.png")],
    "reviews": {"1": "Verdict: weak CTA.", "2": "Verdict: form too long.", "9": "no such screenshot"},
    "previews": [
        {"url": PREVIEW_URL, "screenshot": 1},
        {"url": "https://eye.art/api/images/broken", "screenshot": 2},
        {"url": "https://evil.example.com/x.png", "screenshot": 3},
    ],
    "client_id": "abc",
}


def call(base, method, path, body=None, key=KEY, raw=None):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    request = urllib.request.Request(base + path, data=data, method=method)
    if key:
        request.add_header("Authorization", f"Bearer {key}")
    request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request) as response:
            return response.status, response.read(), response.headers
    except urllib.error.HTTPError as err:
        return err.code, err.read(), err.headers


def asjson(result):
    return json.loads(result[1])


# ---- validation and building, without HTTP ----
def rejects(body, fragment):
    try:
        exporter.parse_request(body)
    except exporter.RequestError as exc:
        return fragment in str(exc)
    return False


check("needs an action list", rejects({"screenshots": []}, "action_list is required"))
check("rejects non-objects", rejects([], "JSON object"))
check("rejects too many screenshots", rejects({"action_list": "x", "screenshots": [shot(1)] * 21}, "At most"))
check("rejects duplicate numbers", rejects({"action_list": "x", "screenshots": [shot(1), shot(1)]}, "twice"))
check("rejects other types", rejects({"action_list": "x", "screenshots": [shot(1, mime="application/pdf")]}, "unsupported"))
check("rejects bad base64", rejects({"action_list": "x", "screenshots": [{"number": 1, "mime_type": "image/png", "data": "%%%"}]}, "base64"))
check("rejects fake images", rejects({"action_list": "x", "screenshots": [{"number": 1, "mime_type": "image/png", "data": base64.b64encode(b"hello").decode()}]}, "not a readable"))
big = base64.b64encode(b"\0" * (config.MAX_IMAGE_BYTES + 1)).decode()
check("rejects big screenshots", rejects({"action_list": "x", "screenshots": [{"number": 1, "mime_type": "image/png", "data": big}]}, "over"))
check("rejects long lists", rejects({"action_list": "x" * (config.MAX_ACTION_LIST_CHARS + 1)}, "longer than"))

parsed = exporter.parse_request(json.loads(json.dumps(BODY)))
previews = exporter.load_previews(parsed, fake_fetch)
markdown, files = exporter.build_document(parsed, previews)
check("title and date lead", markdown.startswith("# Landing page review\n\n20"), markdown[:60])
check("inline screenshot points at images/", "![Screenshot 1](images/screenshot-01.png)" in markdown)
check("inline preview copied", "![Preview with the fix](images/preview-01.png)" in markdown and "images/preview-01.png" in files)
check("screenshots not placed inline go in the appendix",
      "![Screenshot 2](images/screenshot-02.png)" in markdown and "![Screenshot 3](images/screenshot-03.png)" in markdown)
check("screenshot 1 is not repeated", markdown.count("images/screenshot-01.png") == 1)
check("reviews sit with their screenshot", markdown.index("Verdict: weak CTA.") < markdown.index("### Screenshot 2") < markdown.index("Verdict: form too long."))
check("failed preview stays a link", f"[Preview 2](https://eye.art/api/images/broken)" in markdown)
check("disallowed preview host is never fetched", all("evil" not in u for u in fetched), fetched)
check("warnings explain what was left out",
      any("Preview 2" in w for w in parsed.warnings) and any("Preview 3" in w for w in parsed.warnings) and any("Review 9" in w for w in parsed.warnings),
      parsed.warnings)

archive = zipfile.ZipFile(io.BytesIO(exporter.build_zip(markdown, files)))
check("zip holds the list and its images", set(archive.namelist()) == {"action-list.md", *files}, archive.namelist())
check("zip links resolve to files", all(m in archive.namelist() for m in re.findall(r"\]\((images/[^)]+)\)", archive.read("action-list.md").decode())))
check("image types are PNG", archive.read("images/screenshot-01.png")[:4] == b"\x89PNG")

pdf = pdf_render.render_pdf(markdown, files, "Landing page review")
check("pdf is a PDF with the images in it", pdf[:5] == b"%PDF-" and pdf.count(b"/Subtype /Image") == 4, pdf.count(b"/Subtype /Image"))
check("font covers Turkish, unknown glyphs become '?'", pdf_render.clean("şğıİ → ✓") == "şğıİ ? ?")

# Other image types are converted, and labels can be translated.
jpeg = io.BytesIO()
exporter.Image.open(MOCKUPS / "06-good-mobile-home.png").convert("RGB").save(jpeg, "JPEG")
mixed = exporter.parse_request({
    "action_list": "![x](screenshot:1) ![y](screenshot:7)", "labels": {"screenshot": "Ekran", "screenshots": "Ekranlar"},
    "screenshots": [{"number": 1, "mime_type": "image/jpeg", "data": base64.b64encode(jpeg.getvalue()).decode()}],
})
md, fl = exporter.build_document(mixed, {})
check("JPEG kept as JPEG", "images/screenshot-01.jpg" in fl and fl["images/screenshot-01.jpg"][:2] == b"\xff\xd8")
check("missing reference becomes plain text and a warning", "![y]" not in md and any("missing screenshot 7" in w for w in mixed.warnings))
check("labels come from the request", "## Ekranlar" in md)

# ---- storage ----
with tempfile.TemporaryDirectory() as tmp:
    now = [1000.0]
    store = Store(tmp, ttl=100, clock=lambda: now[0])
    token, expires = store.save({"design-review.pdf": b"a", "design-review.zip": b"b"})
    check("token is long and unguessable", len(token) == 32 and expires == 1100.0)
    check("file readable before expiry", store.path(token, "design-review.pdf") is not None)
    check("path tricks refused", store.path("../" + token[3:], "design-review.pdf") is None and store.path(token, "meta.json") is None)
    now[0] = 1101.0
    check("expired file is gone", store.path(token, "design-review.pdf") is None)
    check("cleanup removes expired exports", store.cleanup() == 1 and not list(pathlib.Path(tmp).iterdir()))

# ---- HTTP ----
with tempfile.TemporaryDirectory() as tmp:
    now = [1000.0]
    store = Store(tmp, ttl=config.TTL_SECONDS, clock=lambda: now[0])
    srv = server.make_server("127.0.0.1", 0, KEY, store, "", fake_fetch)
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    log = io.StringIO()
    with contextlib.redirect_stderr(log):
        check("health", asjson(call(base, "GET", "/health", key=None)) == {"ok": True})
        check("no key refused", call(base, "POST", "/export", BODY, key=None)[0] == 401)
        check("wrong key refused", call(base, "POST", "/export", BODY, key="nope")[0] == 401)
        check("bad JSON is a 400", call(base, "POST", "/export", raw=b"{nope")[0] == 400)
        check("empty body refused", call(base, "POST", "/export", raw=b"")[0] in (411, 413))
        check("validation errors are 400s", call(base, "POST", "/export", {"screenshots": []})[0] == 400)
        # Claim a huge body without sending it: the service must refuse before reading.
        conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1])
        conn.putrequest("POST", "/export")
        conn.putheader("Authorization", f"Bearer {KEY}")
        conn.putheader("Content-Length", str(config.MAX_REQUEST_BYTES + 1))
        conn.endheaders()
        check("oversize request is a 413", conn.getresponse().status == 413)
        conn.close()

        result = call(base, "POST", "/export", BODY)
        out = asjson(result)
        check("export succeeds with links and warnings", result[0] == 200 and out["pdf_url"].startswith(base + "/d/") and len(out["warnings"]) == 3, out)
        got_pdf = call(base, "GET", out["pdf_url"][len(base):], key=None)
        got_zip = call(base, "GET", out["zip_url"][len(base):], key=None)
        check("pdf downloads as an attachment", got_pdf[0] == 200 and got_pdf[1][:5] == b"%PDF-" and "attachment" in got_pdf[2]["Content-Disposition"] and got_pdf[2]["X-Content-Type-Options"] == "nosniff")
        check("zip downloads", got_zip[0] == 200 and "action-list.md" in zipfile.ZipFile(io.BytesIO(got_zip[1])).namelist())
        check("unknown token is 404", call(base, "GET", "/d/" + "A" * 32 + "/design-review.pdf", key=None)[0] == 404)
        now[0] += config.TTL_SECONDS + 1
        check("link stops working after 24 hours", call(base, "GET", out["pdf_url"][len(base):], key=None)[0] == 404)

        # Per-user rate limit: the 10th export in an hour passes, the 11th doesn't.
        small = {"action_list": "1. fix it", "client_id": "limited"}
        codes = [call(base, "POST", "/export", small)[0] for _ in range(config.RATE_PER_CLIENT_PER_HOUR + 1)]
        check("per-user rate limit", codes[:-1] == [200] * config.RATE_PER_CLIENT_PER_HOUR and codes[-1] == 429, codes)
        check("other users unaffected", call(base, "POST", "/export", {**small, "client_id": "other"})[0] == 200)
    srv.shutdown()
    logged = log.getvalue()
    check("logs hold no tokens, screenshots or text",
          out["pdf_url"].split("/")[-2] not in logged and "Şu başlığı" not in logged and BODY["screenshots"][0]["data"][:40] not in logged and "<token>" in logged, logged[:300])

try:
    server.make_server("127.0.0.1", 0, "", Store(tempfile.mkdtemp(), 1))
    check("refuses to run without a key", False)
except ValueError:
    check("refuses to run without a key", True)

print("\nAll export service checks passed.")
