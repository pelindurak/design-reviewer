# Developing Design Reviewer

Design Reviewer is a [Fetch.ai](https://fetch.ai) uAgent hosted on Agentverse. It uses the Chat Protocol, so it works in the Agentverse chat and ASI:One, and runs reviews on [ASI:One](https://asi1.ai). The product guide is [README.md](README.md). This page is for people working on the code.

## Design notes

- **Attachment downloads are pinned to `https://agentverse.ai/v1/storage`.** The download authenticates with a signed agent attestation that's valid for an hour, so the storage host is never taken from the sender-controlled resource URI. If storage doesn't have the file, the attachment's `https` link is passed to the model; the agent never fetches it.
- **Nothing blocks the event loop.** Downloads and model calls run in worker threads, and every reply is capped by an 18-second deadline with a clean fallback message.
- **Per-sender limits:** 30 messages per hour (every message is a model call), 2 screenshots per message, 1,000-character brand rules and 1,500-character messages. Tune them in [`fetch-agent/config.py`](fetch-agent/config.py).
- **No hardcoded conversation.** Every message is answered by ASI:One, including greetings, help and brand rules. The model starts each reply with a hidden `ACTION:` line that tells the app to save or clear brand rules. The only fixed replies are system notices: hourly limit, failure, unreadable attachment, brand rules too long.
- **Every new chat starts fresh.** The last review and the brand rules are saved with their session ID (`ctx.session`) and ignored in any other session. Going back to a chat brings its own back. The 20 most recently saved chats are kept per sender (`MAX_SAVED_CHATS`).
- **Previews come from [Eye.Art](https://shelled.ai/mcp)** (Shelled AI), a public MCP server at `https://eye.art/api/eye-mcp` that needs no key. The model starts a preview with `ACTION: make_preview | <edit instructions>`, only when a stored screenshot exists in this chat (`last_screenshot`, saved with the latest review). The reply goes out first; then the edit (`eye_art_edit_image`, then `eye_art_image_status` every 3 seconds) is awaited inside the same message handler and sent as a second message with a markdown image and link, because it takes about 30 seconds, past the reply deadline. It must not run as a background task: a hosted agent stops a handler's background work when the handler returns, so the preview never arrived. Only screenshots downloaded from Agentverse storage are sent; https links never are. Limits: 5 per sender per hour, one at a time per sender, 3 at once overall, and 150 seconds per edit ([`fetch-agent/config.py`](fetch-agent/config.py)). Eye.Art rate-limits by network address, which all users share. The agent can't upload images to Agentverse storage without an API token, so the preview is linked rather than attached.
- **Session start and end frames** from ASI:One are acknowledged but not answered.
- **Screenshots are kept and numbered per chat.** Every screenshot stored in Agentverse is added to a `screenshots` list (up to 20 per chat; past that the agent refuses new screenshots with `SCREENSHOT_LIMIT_REPLY` and never drops old ones), so "screenshot 2" means the second one sent. Reviews are told each image's number; follow-ups are told the count and which numbers the last review covered. The model can't see old images again, so each review is also saved under the numbers of the screenshots it covered (`reviews`), and a follow-up gets the last review plus earlier ones (newest first, up to 6000 characters). Preview links are saved with the screenshot number they came from (`previews`). Linked (https) images get no number. This list is what an export will include.
- **Usage telemetry** (Merry Shipmas) sends only an HMAC of the sender, never the raw address. Every message with text or an attachment is counted; blank messages and session frames are not. The code is the organizers' [`fetch-agent/fetch_users_ping.py`](fetch-agent/fetch_users_ping.py), kept unmodified. Pings run in the default worker threads, shared with downloads and model calls. Set `MS_TELEMETRY_DEBUG=1` to log each result; otherwise failures are silent. It's disabled unless `MS_PROJECT_ID` and `MS_INGEST_KEY` are set.

## Run locally

Requires [uv](https://docs.astral.sh/uv/) and an [ASI:One API key](https://asi1.ai). The project needs Python 3.10–3.12, and uv installs it if needed.

```bash
cd fetch-agent
uv sync
cp .env.example .env        # then fill in ASI_ONE_API_KEY
uv run --env-file .env python agent.py
```

Running locally starts the agent under a new local identity, not the hosted address.

## Tests

The tests use no network or API key: downloads, model calls and HTTP are all faked. `tests/mockups/` holds sample screenshots (good and bad pages, with their HTML in `src/`) to attach when trying the live agent by hand.

```bash
# from the repo root, after `uv sync` in fetch-agent/
fetch-agent/.venv/Scripts/python tests/run_all.py   # Windows
fetch-agent/.venv/bin/python tests/run_all.py       # macOS / Linux
```

## Deploy to Agentverse

Uses [avctl](https://github.com/fetchai/avctl).

```bash
avctl auth login
cd fetch-agent
# Optional: Merry Shipmas usage ping (prompts for the value)
avctl hosting secret set MS_PROJECT_ID
avctl hosting secret set MS_INGEST_KEY
avctl hosting deploy --name "Design Reviewer"
avctl hosting logs
```

- `deploy` uploads the `.py` files and `.env`, and syncs the profile README (`fetch-agent/README.md`), description and starter prompts from `.avctl/config.toml`. **Keep real keys out of `.env`:** use hosted secrets.
- Agentverse injects `ASI1_API_KEY` and `ASI1_BASE_URL`, so no model key is needed when hosted.
- `.avctl/config.toml` points to this agent's address. To deploy your own copy, remove the `address` line so avctl creates a new agent.

## Export service

`export-service/` is a small Python service the agent calls to turn a chat into a PDF (for designers) and a zip (`action-list.md` plus `images/`, for coding agents). It only formats what the agent sends. It is not wired to the agent yet.

**Why a container, not Vercel or Cloudflare functions:** download links must outlive the request and expire after about 24 hours, which serverless functions can't do without extra storage and a cleanup job. A single container with a disk volume is simpler, runs identically on a laptop, and uses only the standard library for the server. ReportLab (PDF, with the Vera font it ships, so Turkish and other Latin text works), Pillow and markdown-it-py are the only dependencies.

```bash
cd export-service
uv venv .venv && uv pip install -r requirements.txt --python .venv/Scripts/python.exe   # .venv/bin/python on macOS / Linux
.venv/Scripts/python tests/test_export.py        # real HTTP, mockup images, no network
EXPORT_API_KEY=local-key PUBLIC_BASE_URL=http://127.0.0.1:8080 .venv/Scripts/python server.py
```

**Deploy:** any host that runs a Dockerfile with a persistent volume (Fly.io, Railway, Render with a disk). Mount the volume at `/data`, then set secrets `EXPORT_API_KEY` (long random string; the agent sends it) and `PUBLIC_BASE_URL` (the public https address, no trailing slash). Without a persistent volume, links stop working when the host restarts. Settings are in `export-service/config.py` and `.env.example`.

**`POST /export`**, header `Authorization: Bearer <EXPORT_API_KEY>`, JSON body (all text is the agent's own; at most 60 MB, 20 screenshots under 2 MB each):

```json
{
  "title": "Landing page review",
  "action_list": "Markdown written by the agent. Place images with ![alt](screenshot:2) or ![alt](preview:1).",
  "screenshots": [{"number": 1, "mime_type": "image/png", "data": "<base64>"}],
  "reviews": {"1": "review text saved for screenshot 1"},
  "previews": [{"url": "https://eye.art/api/images/...", "screenshot": 1}],
  "labels": {"screenshots": "Screenshots", "screenshot": "Screenshot", "preview": "Preview", "review": "Review"},
  "client_id": "hashed sender, for the per-user limit"
}
```

- Only `action_list` is required. `labels` lets the agent translate the few headings the service adds; they default to English.
- `screenshot:N` is screenshot number N; `preview:K` is the K-th item of `previews` (1-based). Screenshots and previews not placed in the list are added after it with their review, so nothing the agent sends is lost.
- Eye.Art previews (https, host `eye.art` only, no redirects) are copied into the files at export time. A preview that can't be copied stays a link and adds a warning.
- Response: `{"pdf_url", "zip_url", "expires_at", "warnings": []}`. Errors are `{"error": "..."}` with 400 (invalid), 401 (key), 413 (too big), 429 (limit: 10 per `client_id` and 120 overall per hour), 503 (busy or storage full).
- Logs hold only status and counts, never tokens, text or images.
