"""Try a deployed export service with two mockup screenshots. Makes real calls.

  $env:EXPORT_URL = "https://<your-project>.vercel.app"
  $env:EXPORT_API_KEY = "<the key set in Vercel>"
  .venv/Scripts/python tests/live_check.py

The key is read from the environment and never printed.
"""
import json
import os
import pathlib
import secrets
import sys
import urllib.error
import urllib.request

URL = os.environ.get("EXPORT_URL", "").rstrip("/")
KEY = os.environ.get("EXPORT_API_KEY", "")
MOCKUPS = pathlib.Path(__file__).resolve().parents[2] / "tests" / "mockups"
if not URL or not KEY:
    sys.exit("Set EXPORT_URL and EXPORT_API_KEY first.")


def call(method, path, data=None, content_type="application/json", key=KEY):
    request = urllib.request.Request(URL + path, data=data, method=method)
    request.add_header("Content-Type", content_type)
    request.add_header("User-Agent", "export-live-check")
    if key:
        request.add_header("Authorization", f"Bearer {key}")
    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as err:
        return err.code, err.read()
    except urllib.error.URLError as err:
        sys.exit(f"Could not reach {URL} ({err.reason}). Check EXPORT_URL: it must be the real https address, with no < >.")


def step(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f"  {detail}" if detail and not ok else ""))
    if not ok:
        sys.exit(1)


status, body = call("GET", "/health", key="")
step("health", status == 200, (status, body[:200]))
status, _ = call("POST", "/api/export", b"{}", key="wrong-key")
step("wrong key is refused", status == 401, status)

session = secrets.token_urlsafe(16)
for number, name in ((1, "01-bad-landing.png"), (2, "03-bad-mobile-signup.png")):
    status, body = call("POST", f"/api/upload?session={session}&number={number}", (MOCKUPS / name).read_bytes(), "image/png")
    step(f"upload screenshot {number}", status == 200, (status, body[:300]))

action_list = (
    "Two screens need work: the landing page (screenshot 1) and the signup form (screenshot 2).\n\n"
    "## Screenshot 1: Landing page\n\n"
    "1. **Make the main button stand out**\n"
    "   - Where: the hero button.\n"
    "   - Change: solid `#0F766E` fill, white text, 48px tall.\n"
    "   - Why: it blends into the page.\n\n"
    "## Screenshot 2: Signup form\n\n"
    "2. **Shorten the form**\n"
    "   - Where: the signup fields.\n"
    "   - Change: keep three fields: name, email, password.\n"
    "   - Why: a long form loses people.\n\n"
    "## Brand rules\n\n- Primary button color: #0F766E with white text."
)
status, body = call("POST", "/api/export", json.dumps({
    "session": session, "title": "Live check", "action_list": action_list,
    "reviews": {"1": "**Verdict:** weak CTA.\n\n**What works:** clear headline.", "2": "**Verdict:** form too long."},
}).encode())
step("export", status == 200, (status, body[:300]))
links = json.loads(body)
print("warnings:", links["warnings"], "| expires:", links["expires_at"])
for key in ("pdf_url", "zip_url"):
    with urllib.request.urlopen(urllib.request.Request(links[key], headers={"User-Agent": "export-live-check"}), timeout=60) as response:
        data = response.read()
    step(f"download {key}", len(data) > 1000, len(data))
    print(f"     {len(data)} bytes, {links[key].split('?')[0].rsplit('/', 1)[-1]}")
print("\nAll live checks passed. Open the links to look at the files:")
print(links["pdf_url"])
print(links["zip_url"])
