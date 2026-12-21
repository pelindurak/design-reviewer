# Developing Design Reviewer

Design Reviewer is a [Fetch.ai](https://fetch.ai) uAgent hosted on Agentverse. It uses the Chat Protocol, so it works in the Agentverse chat and ASI:One, and runs reviews on [ASI:One](https://asi1.ai). The product guide is [README.md](README.md). This page is for people working on the code.

## Design notes

- **Attachment downloads are pinned to `https://agentverse.ai/v1/storage`.** The download authenticates with a signed agent attestation that's valid for an hour, so the storage host is never taken from the sender-controlled resource URI. If storage doesn't have the file, the attachment's `https` link is used. ASI:One sends images as links on `res.cloudinary.com` (seen in the logs), so links on the hosts in `LINK_IMAGE_HOSTS` ([`fetch-agent/http_client.py`](fetch-agent/http_client.py)) are downloaded: plain `https`, standard port, no login in the link, no redirects, 5-second timeout, 8 MB cap, image type checked from the bytes. Up to 2 MB the image is kept like a stored screenshot (its ref is `link:` plus the link, downloaded again for exports), and the user is told when one can't be kept. Links on any other host are passed to the model and never fetched. Full links are never logged, only the host.
- **Nothing blocks the event loop.** Downloads and model calls run in worker threads, and every reply is capped by an 18-second deadline with a clean fallback message.
- **Per-sender limits:** 30 messages per hour (every message is a model call), 2 screenshots per message, 1,000-character brand rules and 1,500-character messages. Tune them in [`fetch-agent/config.py`](fetch-agent/config.py).
- **No hardcoded conversation.** Every message is answered by ASI:One, including greetings, help and brand rules. The model starts each reply with a hidden `ACTION:` line that tells the app to save or clear brand rules. The only fixed replies are system notices: hourly limit, failure, unreadable attachment, brand rules too long.
- **Every new chat starts fresh.** The last review and the brand rules are saved with their session ID (`ctx.session`) and ignored in any other session. Going back to a chat brings its own back. The 20 most recently saved chats are kept per sender (`MAX_SAVED_CHATS`).
- **Previews are removed for now.** The agent doesn't offer or make them. The export service still accepts them (below), but the agent doesn't send any.
- **A review's closing lines are kept out of the saved review.** The model puts a line with only `<<<ending>>>` before the "ask me anything" line and the export tip. `split_ending` in [`fetch-agent/protocols.py`](fetch-agent/protocols.py) removes the marker from the reply the user sees and saves only the part before it, so exports never contain chat lines. If the model forgets the marker, trailing lines that mention "ask me anything" or "export this chat" are cut from the saved review instead.
- **Session start and end frames** from ASI:One are acknowledged but not answered.
- **Screenshots are kept and numbered per chat.** Every screenshot stored in Agentverse is added to a `screenshots` list (up to 20 per chat; past that the agent refuses new screenshots with `SCREENSHOT_LIMIT_REPLY` and never drops old ones), so "screenshot 2" means the second one sent. Reviews are told each image's number; follow-ups are told the count and which numbers the last review covered. The model can't see old images again, so each review is also saved under the numbers of the screenshots it covered (`reviews`), and a follow-up gets the last review plus earlier ones (newest first, up to 6000 characters). Linked (https) images get no number. This list is what an export will include.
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

`export-service/` is a small Python service the agent calls to turn a chat into a slide-deck PDF in a brand-guideline style (for designers) and a zip (`action-list.md` plus `images/`, for coding agents). It only formats what the agent sends.

The PDF is a 16:9 slide deck styled like a brand guideline ([`export-service/pdf_render.py`](export-service/pdf_render.py)). It reads the action list as a document: `#` and the date become the cover, text before the first `##` a statement slide, each `##` an orange divider, each numbered item an action slide (its `Where:` / `Change:` / `Why:` bullets as cards, with a color chip for every hex code), a bullet list under a `##` a card grid (brand rules), images picture slides, and `###` / `####` the screenshot and review slides. Text that doesn't fit continues on the next slide. The agent's export prompt asks for one section per screen, actions numbered across sections, and no image placements, because the service adds each screenshot itself.

It runs on **Vercel** (one WSGI app, `export-service/app.py`, files in Vercel Blob) or locally (`local_server.py`, files on disk). Both call the same code in `service.py`. Vercel limits one request to 4.5 MB, so the agent **uploads each screenshot on its own** and then sends a small JSON request. ReportLab (PDF, with the Vera font it ships, so Turkish and other Latin text works), Pillow and markdown-it-py build the files.

```bash
cd export-service
uv venv .venv && uv pip install -r requirements.txt --python .venv/Scripts/python.exe   # .venv/bin/python on macOS / Linux
.venv/Scripts/python tests/test_brand.py         # brand colors and fonts, no network
.venv/Scripts/python tests/test_export.py        # real HTTP, mockup images, fake Blob, no network
EXPORT_API_KEY=local-key PUBLIC_BASE_URL=http://127.0.0.1:8080 .venv/Scripts/python local_server.py
```

**What the agent sends** (every call has the header `Authorization: Bearer <EXPORT_API_KEY>`):

1. `POST /api/upload?session=<id>&number=<N>` once per screenshot. The body is the raw image bytes and `Content-Type` is its type (`image/png`, `image/jpeg`, `image/webp` or `image/gif`). Up to 20 per session, each under 2 MB. `session` is a random string of 22 to 64 characters (`A-Z a-z 0-9 - _`) that the agent makes up for this export, for example `secrets.token_urlsafe(16)`. Sending a number again replaces it.
2. `POST /api/preview?client_id=<hashed sender>` (optional `client_id`) once per generated preview. The body is the raw image bytes and `Content-Type` is `image/png`, `image/jpeg` or `image/webp`. Up to 4.4 MB (under Vercel's 4.5 MB request limit); the image is checked from its bytes and, if the stored file would pass 2 MB, saved as JPEG. Response: `{"url": "https://..."}`, a public link under `out/previews/` that is deleted after about 24 hours with everything else. Limits: 10 per `client_id` and 200 overall per hour (429). Nothing about the image or `client_id` is logged.
3. `POST /api/export` with a small JSON body (under 1 MB):

```json
{
  "session": "<the same id>",
  "title": "Landing page review",
  "action_list": "Markdown written by the agent. Place images with ![alt](screenshot:2) or ![alt](preview:1).",
  "reviews": {"1": "review text saved for screenshot 1"},
  "previews": [{"url": "https://<store>.public.blob.vercel-storage.com/out/previews/...", "screenshot": 1}],
  "labels": {"screenshots": "Screenshots", "screenshot": "Screenshot", "preview": "Preview", "review": "Review"},
  "client_id": "hashed sender, for the per-user limit",
  "brand": {"primary": "#0F766E", "text": "#111214", "background": "#ffffff", "heading_font": "Inter", "body_font": "Inter"}
}
```

- `brand` styles the PDF with the user's brand; every key is optional ([`export-service/brand.py`](export-service/brand.py)). Colors are hex codes; shades are adjusted so text stays readable, and only a light background and dark text are used. Fonts are Google Fonts family names, downloaded from Google Fonts; one that isn't there, or lacks letters the document needs, falls back to Vera with a warning. The agent has the export model read these from the saved brand rules (a `BRAND:` line it strips from the list).
- Only `action_list` is required. `labels` lets the agent translate the few headings the service adds; they default to English.
- `screenshot:N` is screenshot number N; `preview:K` is the K-th item of `previews` (1-based). Screenshots and previews not placed in the list are added after it with their review, so nothing the agent sends is lost.
- Previews hosted by this service (the url returned by `/api/preview`: https, host ending `.public.blob.vercel-storage.com`, or the `PUBLIC_BASE_URL` host on local runs; no login in the link, no redirects, 8 MB cap) are copied into the files at export time. A preview that can't be copied stays a link and adds a warning.
- Response: `{"pdf_url", "zip_url", "expires_at", "warnings": []}`. The uploaded screenshots are deleted after the export. Errors are `{"error": "..."}` with 400 (invalid), 401 (key), 413 (too big), 429 (limit: 10 per `client_id` and 120 overall per hour, counted per server instance), 503 (busy or storage full).
- Logs hold only status and counts, never tokens, text or images.

**How the agent uses it** ([`fetch-agent/export_client.py`](fetch-agent/export_client.py), `run_export` in [`fetch-agent/protocols.py`](fetch-agent/protocols.py)). The model starts an export with `ACTION: export | <title>`, only when `EXPORT_SERVICE_URL` and `EXPORT_API_KEY` are set, the chat has something to export, and the user has been told their data is stored at private links for about 24 hours. The reply goes out first. Then, in the same handler a second model call writes the action list from the saved reviews and a short log of the chat (`chat_log`, last 30 messages), the screenshots are downloaded from Agentverse storage and uploaded one by one (4 at a time), and the service's PDF and zip links are sent as a second message. Image placements for previews, or screenshots that don't exist, are removed from the list; a screenshot that fails to upload is left out and the user is told. Limits: 5 exports per sender per hour, one at a time, 240 seconds each. Set the secrets with `avctl hosting secret set EXPORT_SERVICE_URL` and `avctl hosting secret set EXPORT_API_KEY`. With either missing, the agent says export isn't available and the chat-limit notice doesn't mention it.

**Deploy on Vercel** (Root Directory `export-service`):

1. Import the GitHub repo as a new Vercel project and set the Root Directory to `export-service`.
2. Storage tab: create a **Blob** store with **Public** access and connect it to the project. This adds `BLOB_READ_WRITE_TOKEN`. Links are public but unguessable (a random suffix in every address).
3. Settings, Environment Variables: add `EXPORT_API_KEY` (long random string; the agent sends it) and `CRON_SECRET` (another random string).
4. Deploy: push to GitHub, or run `vercel deploy --prod --yes` from the **repo root** with the [Vercel CLI](https://vercel.com/docs/cli) (not from `export-service/`, because the Root Directory setting is applied to the upload). Check `/api/health` afterwards. A daily cron job (`/api/cleanup`, 04:00 UTC) deletes Blob files older than 24 hours, and every export also cleans up, so a link can live a little past 24 hours when nothing else runs.
