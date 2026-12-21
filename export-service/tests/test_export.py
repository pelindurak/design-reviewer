"""Export service checks. Real HTTP on a local port, the repo's mockup images, a fake
preview download and a fake Vercel Blob: no network calls.

Run from export-service/:   .venv/Scripts/python tests/test_export.py
"""
import contextlib
import datetime as dt
import http.client
import io
import json
import pathlib
import re
import sys
import tempfile
import threading
import urllib.error
import urllib.request
import zipfile
from types import SimpleNamespace

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
MOCKUPS = HERE.parents[1] / "tests" / "mockups"

import config  # noqa: E402
import exporter  # noqa: E402
import pdf_render  # noqa: E402
import local_server as server  # noqa: E402
from service import Service  # noqa: E402
from storage_blob import BlobStorage  # noqa: E402
from storage_local import LocalStorage  # noqa: E402

KEY = "test-key"
SESSION = "s" * 22
BLOB_HOST = "https://store.public.blob.vercel-storage.com"
PREVIEW_URL = BLOB_HOST + "/out/previews/preview-abc.png"
fetched = []


def check(name, cond, detail=""):
    assert cond, f"FAIL {name}: {detail}"
    print("PASS", name)


def raw(file="01-bad-landing.png"):
    return (MOCKUPS / file).read_bytes()


def pic(file="01-bad-landing.png"):
    return exporter.clean_upload(raw(file), "image/png", "x")


def fake_fetch(url):
    fetched.append(url)
    if url.endswith("broken"):
        raise OSError("expired")
    return raw("02-good-landing.png")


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
    "session": SESSION,
    "reviews": {"1": "Verdict: weak CTA.", "2": "Verdict: form too long.", "9": "no such screenshot"},
    "previews": [
        {"url": PREVIEW_URL, "screenshot": 1},
        {"url": BLOB_HOST + "/out/previews/broken", "screenshot": 2},
        {"url": "https://evil.example.com/x.png", "screenshot": 3},
    ],
    "client_id": "abc",
}
UPLOADS = {1: "01-bad-landing.png", 2: "03-bad-mobile-signup.png", 3: "05-bad-pricing.png"}
SHOTS = {n: pic(f) for n, f in UPLOADS.items()}


# ---- validation and building, without HTTP ----
def rejects(call, fragment):
    try:
        call()
    except exporter.RequestError as exc:
        return fragment in str(exc)
    return False


check("needs an action list", rejects(lambda: exporter.parse_request({}, {}), "action_list is required"))
check("rejects non-objects", rejects(lambda: exporter.parse_request([], {}), "JSON object"))
check("rejects too many screenshots", rejects(lambda: exporter.parse_request({"action_list": "x"}, {n: SHOTS[1] for n in range(1, 22)}), "At most"))
check("rejects other types", rejects(lambda: exporter.clean_upload(raw(), "application/pdf", "x"), "unsupported"))
check("rejects fake images", rejects(lambda: exporter.clean_upload(b"hello", "image/png", "x"), "not a readable"))
check("rejects big screenshots", rejects(lambda: exporter.clean_upload(b"\0" * (config.MAX_IMAGE_BYTES + 1), "image/png", "x"), "under"))
check("rejects long lists", rejects(lambda: exporter.parse_request({"action_list": "x" * (config.MAX_ACTION_LIST_CHARS + 1)}, {}), "longer than"))

parsed = exporter.parse_request(json.loads(json.dumps(BODY)), SHOTS)
previews = exporter.load_previews(parsed, fake_fetch)
markdown, files = exporter.build_document(parsed, previews)
check("title and date lead", markdown.startswith("# Landing page review\n\n20"), markdown[:60])
check("inline screenshot points at images/", "![Screenshot 1](images/screenshot-01.png)" in markdown)
check("inline preview copied", "![Preview with the fix](images/preview-01.png)" in markdown and "images/preview-01.png" in files)
check("screenshots not placed inline go in the appendix",
      "![Screenshot 2](images/screenshot-02.png)" in markdown and "![Screenshot 3](images/screenshot-03.png)" in markdown)
check("screenshot 1 is not repeated", markdown.count("images/screenshot-01.png") == 1)
check("reviews sit with their screenshot", markdown.index("Verdict: weak CTA.") < markdown.index("### Screenshot 2") < markdown.index("Verdict: form too long."))
check("failed preview stays a link", "[Preview 2](" + BLOB_HOST + "/out/previews/broken)" in markdown)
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
check("pdf pages are 16:9 slides", pdf.count(b"/MediaBox [ 0 0 960 540 ]") == pdf.count(b"/Type /Page\n") and pdf.count(b"/Type /Page\n") >= 4, pdf.count(b"/Type /Page\n"))
long_list = "Intro paragraph. " * 40 + "\n\n## Section\n\n" + "\n".join(
    f"{n}. **Fix number {n} with a long title that goes on for quite a while to test wrapping**\n   - Where: " + "the element " * 30
    + f"\n   - Change: set it to `#12345{n % 10}` " + "and keep going " * 60 + "\n   - Why: " + "because " * 40
    for n in range(1, 25)) + "\n\n## Rules\n\n" + "\n".join(f"- Rule {n}: use #0056b3 " + "text " * 50 for n in range(30)) + "\n\n" + "\n\n".join("Paragraph " + "words " * 200 for _ in range(6))
stress = pdf_render.render_pdf("# Big\n\n2026-12-18\n\n" + long_list + "\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n```\ncode\n```\n", {}, "Big")
check("long and odd content still makes a deck", stress[:5] == b"%PDF-" and stress.count(b"/Type /Page\n") > 30, stress.count(b"/Type /Page\n"))
check("empty and odd markdown does not crash", pdf_render.render_pdf("", {}, "x")[:5] == b"%PDF-" and pdf_render.render_pdf("just text", {}, "x")[:5] == b"%PDF-")
check("font covers Turkish, unknown glyphs become '?'", pdf_render.clean("şğıİ → ✓") == "şğıİ -> ?")

jpeg = io.BytesIO()
exporter.Image.open(MOCKUPS / "06-good-mobile-home.png").convert("RGB").save(jpeg, "JPEG")
mixed = exporter.parse_request(
    {"action_list": "![x](screenshot:1) ![y](screenshot:7)", "labels": {"screenshot": "Ekran", "screenshots": "Ekranlar"}},
    {1: exporter.clean_upload(jpeg.getvalue(), "image/jpeg", "x")},
)
md, fl = exporter.build_document(mixed, {})
check("JPEG kept as JPEG", "images/screenshot-01.jpg" in fl and fl["images/screenshot-01.jpg"][:2] == b"\xff\xd8")
check("missing reference becomes plain text and a warning", "![y]" not in md and any("missing screenshot 7" in w for w in mixed.warnings))
check("labels come from the request", "## Ekranlar" in md and "### Ekran 1" in md)


# ---- local storage ----
with tempfile.TemporaryDirectory() as tmp:
    now = [1000.0]
    store = LocalStorage(tmp, ttl=100, base_url="http://x", clock=lambda: now[0])
    store.save_image(SESSION, 1, "image/png", b"one")
    store.save_image(SESSION, 1, "image/png", b"uno")
    check("re-upload replaces the screenshot", store.load_images(SESSION) == {1: (b"uno", "image/png")})
    links = store.save_output({"design-review.pdf": b"a", "design-review.zip": b"b"})
    token = links["design-review.pdf"].split("/")[-2]
    check("token is long and unguessable", len(token) == 32)
    check("file readable before expiry", store.output_path(token, "design-review.pdf") is not None)
    check("path tricks refused", store.output_path("../" + token[3:], "design-review.pdf") is None and store.output_path(token, "meta.json") is None)
    now[0] = 1101.0
    check("expired file is gone", store.output_path(token, "design-review.pdf") is None)
    check("cleanup removes expired screenshots and exports", store.cleanup() == 2 and not list((pathlib.Path(tmp) / "out").iterdir()))


# ---- Vercel Blob storage, against a fake of its SDK ----
class FakeSdk:
    """Same calls as vercel.blob.sync, with blobs in memory."""

    def __init__(self):
        self.blobs, self.count = {}, 0
        self.time = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)

    def put_blob(self, pathname, body, *, access, content_type=None, add_random_suffix=False, **kw):
        assert access == "public" and add_random_suffix, "blobs must be public with a random suffix"
        self.count += 1
        stem, dot, ext = pathname.rpartition(".")
        path = f"{stem}-r{self.count}{dot}{ext}"
        url = f"https://store.public.blob.vercel-storage.com/{path}"
        self.blobs[url] = SimpleNamespace(url=url, pathname=path, body=bytes(body), uploaded_at=self.time + dt.timedelta(seconds=self.count))
        return SimpleNamespace(url=url, download_url=url + "?download=1")

    def query_blobs(self, *, prefix=None, **kw):
        return [b for b in list(self.blobs.values()) if not prefix or b.pathname.startswith(prefix)]

    def get_blob(self, url, *, access):
        return SimpleNamespace(body=self.blobs[url].body)

    def delete_blob(self, urls):
        for u in ([urls] if isinstance(urls, str) else urls):
            self.blobs.pop(u, None)


sdk = FakeSdk()
blob = BlobStorage(ttl=100, sdk=sdk, clock=lambda: sdk.time + dt.timedelta(seconds=sdk.count + 50))
blob.save_image(SESSION, 1, "image/png", b"first")
blob.save_image(SESSION, 2, "image/jpeg", b"second")
blob.save_image(SESSION, 1, "image/png", b"newest")
blob.save_image("o" * 22, 1, "image/png", b"other session")
loaded = blob.load_images(SESSION)
check("blob: newest upload per number, own session only", loaded == {1: (b"newest", "image/png"), 2: (b"second", "image/jpeg")}, loaded)
out = blob.save_output({"design-review.pdf": b"%PDF", "design-review.zip": b"PK"})
check("blob: output links are download links", all(u.endswith("?download=1") for u in out.values()), out)
blob.delete_session(SESSION)
check("blob: deleting a session leaves others", blob.load_images(SESSION) == {} and len(blob.load_images("o" * 22)) == 1)
before = len(sdk.blobs)
sdk.blobs[next(iter(sdk.blobs))].uploaded_at = sdk.time - dt.timedelta(seconds=1000)  # one old blob
check("blob: cleanup removes only old blobs", blob.cleanup() == 1 and len(sdk.blobs) == before - 1, (before, len(sdk.blobs)))


# ---- HTTP (local adapter around the same Service the Vercel functions use) ----
def call(base, method, path, body=None, key=KEY, data=None, content_type="application/json"):
    payload = data if data is not None else (json.dumps(body).encode() if body is not None else None)
    request = urllib.request.Request(base + path, data=payload, method=method)
    if key:
        request.add_header("Authorization", f"Bearer {key}")
    request.add_header("Content-Type", content_type)
    try:
        with urllib.request.urlopen(request) as response:
            return response.status, response.read(), response.headers
    except urllib.error.HTTPError as err:
        return err.code, err.read(), err.headers


def upload(base, session, number, data, key=KEY, content_type="image/png"):
    return call(base, "POST", f"/upload?session={session}&number={number}", data=data, key=key, content_type=content_type)


def asjson(result):
    return json.loads(result[1])


with tempfile.TemporaryDirectory() as tmp:
    now = [1000.0]
    store = LocalStorage(tmp, ttl=config.TTL_SECONDS, clock=lambda: now[0])
    svc = Service(store, KEY, cron_secret="cron-secret", fetch=fake_fetch)
    srv = server.make_server("127.0.0.1", 0, svc, store)
    port = srv.server_address[1]
    store.base_url = f"http://127.0.0.1:{port}"
    base = store.base_url
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    log = io.StringIO()
    with contextlib.redirect_stderr(log):
        check("health", asjson(call(base, "GET", "/health", key=None)) == {"ok": True})
        check("upload needs the key", upload(base, SESSION, 1, raw(), key=None)[0] == 401)
        check("upload refuses a wrong key", upload(base, SESSION, 1, raw(), key="nope")[0] == 401)
        check("upload refuses bad sessions", upload(base, "short", 1, raw())[0] == 400)
        check("upload refuses bad numbers", upload(base, SESSION, "x", raw())[0] == 400 and upload(base, SESSION, 0, raw())[0] == 400)
        check("upload refuses non-images", upload(base, SESSION, 1, b"not an image")[0] == 400)
        check("upload refuses other types", upload(base, SESSION, 1, raw(), content_type="application/pdf")[0] == 400)
        check("upload refuses oversize", upload(base, SESSION, 1, b"\0" * (config.MAX_IMAGE_BYTES + 1))[0] == 413)
        for n, f in UPLOADS.items():
            assert upload(base, SESSION, n, raw(f))[0] == 200
        check("screenshots uploaded one by one", sorted(store.load_images(SESSION)) == [1, 2, 3], store.load_images(SESSION).keys())

        check("export needs the key", call(base, "POST", "/export", BODY, key=None)[0] == 401)
        check("bad JSON is a 400", call(base, "POST", "/export", data=b"{nope")[0] == 400)
        check("validation errors are 400s", call(base, "POST", "/export", {"session": SESSION})[0] == 400)
        conn = http.client.HTTPConnection("127.0.0.1", port)
        conn.putrequest("POST", "/export")
        conn.putheader("Authorization", f"Bearer {KEY}")
        conn.putheader("Content-Length", str(config.MAX_JSON_BYTES + 1))
        conn.endheaders()
        check("oversize export request is a 413", conn.getresponse().status == 413)
        conn.close()

        result = call(base, "POST", "/export", BODY)
        out = asjson(result)
        check("export succeeds with links and warnings", result[0] == 200 and out["pdf_url"].startswith(base + "/d/") and len(out["warnings"]) == 3, out)
        check("screenshots are deleted after the export", store.load_images(SESSION) == {})
        got_pdf = call(base, "GET", out["pdf_url"][len(base):], key=None)
        got_zip = call(base, "GET", out["zip_url"][len(base):], key=None)
        check("pdf downloads as an attachment", got_pdf[0] == 200 and got_pdf[1][:5] == b"%PDF-" and "attachment" in got_pdf[2]["Content-Disposition"] and got_pdf[2]["X-Content-Type-Options"] == "nosniff")
        check("pdf holds all the uploaded screenshots", got_pdf[1].count(b"/Subtype /Image") == 4)
        check("zip downloads", got_zip[0] == 200 and "action-list.md" in zipfile.ZipFile(io.BytesIO(got_zip[1])).namelist())
        check("unknown token is 404", call(base, "GET", "/d/" + "A" * 32 + "/design-review.pdf", key=None)[0] == 404)
        now[0] += config.TTL_SECONDS + 1
        check("link stops working after 24 hours", call(base, "GET", out["pdf_url"][len(base):], key=None)[0] == 404)

        check("cleanup refuses strangers", call(base, "POST", "/cleanup", data=b"", key=None)[0] == 401)
        check("cleanup accepts the cron secret", call(base, "POST", "/cleanup", data=b"", key="cron-secret")[0] == 200)

        # Per-user rate limit: the 10th export in an hour passes, the 11th doesn't.
        small = {"action_list": "1. fix it", "client_id": "limited"}
        codes = [call(base, "POST", "/export", small)[0] for _ in range(config.RATE_PER_CLIENT_PER_HOUR + 1)]
        check("per-user rate limit", codes[:-1] == [200] * config.RATE_PER_CLIENT_PER_HOUR and codes[-1] == 429, codes)
        check("other users unaffected", call(base, "POST", "/export", {**small, "client_id": "other"})[0] == 200)

        # POST /preview
        def preview(data, key=KEY, content_type="image/png", client="pc"):
            return call(base, "POST", f"/preview?client_id={client}" if client else "/preview", data=data, key=key, content_type=content_type)

        check("preview needs the key", preview(raw(), key=None)[0] == 401 and preview(raw(), key="nope")[0] == 401)
        check("preview refuses other types", preview(raw(), content_type="image/gif")[0] == 400 and preview(raw(), content_type="application/pdf")[0] == 400)
        check("preview refuses non-images", preview(b"not an image")[0] == 400)
        conn = http.client.HTTPConnection("127.0.0.1", port)
        conn.putrequest("POST", "/preview")
        conn.putheader("Authorization", f"Bearer {KEY}")
        conn.putheader("Content-Length", str(config.MAX_PREVIEW_UPLOAD_BYTES + 1))
        conn.endheaders()
        check("preview refuses oversize", conn.getresponse().status == 413)
        conn.close()
        result = preview(raw(), client=None)
        url = asjson(result).get("url", "")
        check("preview returns a url", result[0] == 200 and url.startswith(base + "/d/") and url.endswith("/preview.png"), result)
        got = call(base, "GET", url[len(base):], key=None)
        check("preview link serves the image", got[0] == 200 and got[1][:4] == b"\x89PNG" and got[2]["Content-Type"] == "image/png")
        big = io.BytesIO()
        noise = exporter.Image.frombytes("RGB", (1024, 1024), __import__("os").urandom(1024 * 1024 * 3))
        noise.save(big, "PNG")
        check("test image is a big PNG", config.MAX_IMAGE_BYTES < len(big.getvalue()) <= config.MAX_PREVIEW_UPLOAD_BYTES + 3_000_000, len(big.getvalue()))
        if len(big.getvalue()) <= config.MAX_PREVIEW_UPLOAD_BYTES:
            result = preview(big.getvalue())
            check("big preview is accepted and stored as JPEG", result[0] == 200 and asjson(result)["url"].endswith("/preview.jpg"), result[:2])
        photo = io.BytesIO()
        noise.save(photo, "JPEG", quality=90)
        check("jpeg preview accepted", preview(photo.getvalue(), content_type="image/jpeg")[0] == 200)
        before = list((pathlib.Path(tmp) / "out").iterdir())
        now[0] += config.TTL_SECONDS + 1
        check("cleanup finds stored previews", store.cleanup() >= len(before) and not list((pathlib.Path(tmp) / "out").iterdir()), len(before))
        user_codes = [preview(raw(), client="limited-p")[0] for _ in range(config.PREVIEW_RATE_PER_CLIENT_PER_HOUR + 1)]
        check("preview per-user rate limit", user_codes[:-1] == [200] * config.PREVIEW_RATE_PER_CLIENT_PER_HOUR and user_codes[-1] == 429, user_codes)
        check("preview: other users unaffected", preview(raw(), client="other-p")[0] == 200)
    srv.shutdown()
    logged = log.getvalue()
    token = out["pdf_url"].split("/")[-2]
    check("logs hold no tokens, sessions, screenshots or text",
          token not in logged and "limited-p" not in logged and SESSION not in logged and "Şu başlığı" not in logged and "<token>" in logged, logged[:300])

try:
    Service(LocalStorage(tempfile.mkdtemp(), 1), "")
    check("refuses to run without a key", False)
except ValueError:
    check("refuses to run without a key", True)

# The Vercel entrypoint (WSGI): same Service, called the way Vercel calls it.
import app as vercel_app  # noqa: E402

with tempfile.TemporaryDirectory() as tmp:
    store = LocalStorage(tmp, ttl=config.TTL_SECONDS, base_url="https://example.test")
    wsgi = vercel_app.make_app(lambda: Service(store, KEY, "cron-secret", fake_fetch))
    shared = Service(store, KEY, "cron-secret", fake_fetch)
    wsgi = vercel_app.make_app(lambda: shared)

    def wsgi_call(method, path, body=b"", query="", key=KEY, content_type="image/png"):
        env = {"REQUEST_METHOD": method, "PATH_INFO": path, "QUERY_STRING": query, "CONTENT_TYPE": content_type,
               "CONTENT_LENGTH": str(len(body)) if body else "", "wsgi.input": io.BytesIO(body)}
        if key:
            env["HTTP_AUTHORIZATION"] = f"Bearer {key}"
        seen = {}
        out = b"".join(wsgi(env, lambda status, headers: seen.update(status=int(status.split()[0]))))
        return seen["status"], (json.loads(out) if out else {})

    check("wsgi: health", wsgi_call("GET", "/health", key=None) == (200, {"ok": True}))
    check("wsgi: unknown path", wsgi_call("GET", "/nope", key=None)[0] == 404)
    check("wsgi: upload needs the key", wsgi_call("POST", "/api/upload", raw(), f"session={SESSION}&number=1", key=None)[0] == 401)
    check("wsgi: upload works", wsgi_call("POST", "/api/upload", raw(), f"session={SESSION}&number=1")[0] == 200)
    check("wsgi: bad session", wsgi_call("POST", "/api/upload", raw(), "session=x&number=1")[0] == 400)
    check("wsgi: export works under /api", wsgi_call("POST", "/api/export", json.dumps(BODY).encode(), content_type="application/json")[0] == 200)
    check("wsgi: preview needs the key", wsgi_call("POST", "/api/preview", raw(), key=None)[0] == 401)
    check("wsgi: preview works", wsgi_call("POST", "/api/preview", raw(), "client_id=w")[0] == 200)
    check("wsgi: preview oversize body", wsgi_call("POST", "/api/preview", b"x" * (config.MAX_PREVIEW_UPLOAD_BYTES + 1))[0] == 413)
    check("wsgi: export is POST only", wsgi_call("GET", "/api/export")[0] == 405)
    check("wsgi: cleanup refuses strangers", wsgi_call("GET", "/api/cleanup", key=None)[0] == 401)
    check("wsgi: cleanup accepts the cron secret", wsgi_call("GET", "/api/cleanup", key="cron-secret")[0] == 200)
    check("wsgi: oversize body", wsgi_call("POST", "/api/export", b"x" * (config.MAX_JSON_BYTES + 1))[0] == 413)

# Previews are copied only from this service's own storage, never through a redirect.
import email.message  # noqa: E402
import urllib.error  # noqa: E402
from unittest import mock  # noqa: E402

for good in [BLOB_HOST + "/out/previews/p.png", "https://other-store.public.blob.vercel-storage.com/out/previews/p.jpg"]:
    check(f"preview host: {good[:30]} allowed", exporter._preview_url_ok(good))
for name, bad in [
    ("eye.art", "https://eye.art/api/images/a"),
    ("another host", "https://evil.example/out/previews/p.png"),
    ("plain http", BLOB_HOST.replace("https", "http") + "/p.png"),
    ("a login in the link", "https://user:pw@store.public.blob.vercel-storage.com/p.png"),
    ("a port", "https://store.public.blob.vercel-storage.com:8443/p.png"),
    ("a lookalike host", "https://store.public.blob.vercel-storage.com.evil.example/p.png"),
    ("a bare suffix lookalike", "https://xpublic.blob.vercel-storage.com.example/p.png"),
]:
    check(f"preview host: {name} refused", not exporter._preview_url_ok(bad), bad)
config.PUBLIC_BASE_URL = "http://127.0.0.1:8080"
check("preview host: local PUBLIC_BASE_URL allowed", exporter._preview_url_ok("http://127.0.0.1:8080/d/tok/preview.png"))
check("preview host: other local port refused", not exporter._preview_url_ok("http://127.0.0.1:9999/d/tok/preview.png"))
config.PUBLIC_BASE_URL = ""
check("preview host: nothing local without PUBLIC_BASE_URL", not exporter._preview_url_ok("http://127.0.0.1:8080/d/tok/preview.png"))


def redirect_to(target, code=308):
    headers = email.message.Message()
    headers["Location"] = target
    return urllib.error.HTTPError(BLOB_HOST + "/a", code, "Redirect", headers, None)


def redirecting(url):
    raise redirect_to("https://evil.example/x.png")


with mock.patch.object(exporter, "_download", redirecting):
    redirected = exporter.parse_request({"action_list": "x", "previews": [{"url": PREVIEW_URL}]}, {})
    check("preview: a redirect is not followed, stays a link with a warning",
          exporter.load_previews(redirected) == {} and any("Preview 1 could not be copied" in w for w in redirected.warnings), redirected.warnings)

with mock.patch.object(exporter, "_download", lambda url: b"image-bytes"):
    check("preview: allowed link is downloaded", exporter.fetch_preview(PREVIEW_URL) == b"image-bytes")

# ---- Blob: preview upload ----
sdk2 = FakeSdk()
blob2 = BlobStorage(ttl=100, sdk=sdk2, clock=lambda: sdk2.time + dt.timedelta(seconds=sdk2.count + 500))
link = blob2.save_preview("image/png", b"png")
check("blob: preview is a public https link under out/previews/",
      link.startswith("https://") and ".public.blob.vercel-storage.com/out/previews/preview-" in link and exporter._preview_url_ok(link), link)
check("blob: cleanup covers previews", blob2.cleanup() == 1 and not sdk2.blobs)

print("\nAll export service checks passed.")
