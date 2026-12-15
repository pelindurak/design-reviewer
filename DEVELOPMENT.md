# Developing Design Reviewer

Design Reviewer is a [Fetch.ai](https://fetch.ai) uAgent hosted on Agentverse. It uses the Chat Protocol, so it works in the Agentverse chat and ASI:One, and runs reviews on [ASI:One](https://asi1.ai). The product guide is [README.md](README.md). This page is for people working on the code.

## Design notes

- **Attachment downloads are pinned to `https://agentverse.ai/v1/storage`.** The download authenticates with a signed agent attestation that's valid for an hour, so the storage host is never taken from the sender-controlled resource URI. If storage doesn't have the file, the attachment's `https` link is passed to the model; the agent never fetches it.
- **Nothing blocks the event loop.** Downloads and model calls run in worker threads, and every reply is capped by an 18-second deadline with a clean fallback message.
- **Per-sender limits:** 30 messages per hour (every message is a model call), 2 screenshots per message, 1,000-character brand rules and 1,500-character messages. Tune them in [`agent/config.py`](agent/config.py).
- **No hardcoded conversation.** Every message is answered by ASI:One, including greetings, help and brand rules. The model starts each reply with a hidden `ACTION:` line that tells the app to save or clear brand rules. The only fixed replies are system notices: hourly limit, failure, unreadable attachment, brand rules too long.
- **Every new chat starts fresh.** The last review and the brand rules are saved with their session ID (`ctx.session`) and ignored in any other session. Going back to a chat brings its own back. The 20 most recently saved chats are kept per sender (`MAX_SAVED_CHATS`).
- **Session start and end frames** from ASI:One are acknowledged but not answered.
- **Usage telemetry** (Merry Shipmas) sends only an HMAC of the sender, never the raw address. Every message with text or an attachment is counted; blank messages and session frames are not. The code is the organizers' [`agent/fetch_users_ping.py`](agent/fetch_users_ping.py), kept unmodified. Pings run in the default worker threads, shared with downloads and model calls. Set `MS_TELEMETRY_DEBUG=1` to log each result; otherwise failures are silent. It's disabled unless `MS_PROJECT_ID` and `MS_INGEST_KEY` are set.

## Run locally

Requires [uv](https://docs.astral.sh/uv/) and an [ASI:One API key](https://asi1.ai). The project needs Python 3.10–3.12, and uv installs it if needed.

```bash
cd agent
uv sync
cp .env.example .env        # then fill in ASI_ONE_API_KEY
uv run --env-file .env python agent.py
```

Running locally starts the agent under a new local identity, not the hosted address.

## Tests

The tests use no network or API key: downloads, model calls and HTTP are all faked.

```bash
# from the repo root, after `uv sync` in agent/
agent/.venv/Scripts/python tests/run_all.py   # Windows
agent/.venv/bin/python tests/run_all.py       # macOS / Linux
```

## Deploy to Agentverse

Uses [avctl](https://github.com/fetchai/avctl).

```bash
avctl auth login
cd agent
# Optional: Merry Shipmas usage ping (prompts for the value)
avctl hosting secret set MS_PROJECT_ID
avctl hosting secret set MS_INGEST_KEY
avctl hosting deploy --name "Design Reviewer"
avctl hosting logs
```

- `deploy` uploads the `.py` files and `.env`, and syncs the profile README (`agent/README.md`), description and starter prompts from `.avctl/config.toml`. **Keep real keys out of `.env`:** use hosted secrets.
- Agentverse injects `ASI1_API_KEY` and `ASI1_BASE_URL`, so no model key is needed when hosted.
- `.avctl/config.toml` points to this agent's address. To deploy your own copy, remove the `address` line so avctl creates a new agent.
