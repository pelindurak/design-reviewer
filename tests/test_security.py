"""Security fixes: attachment downloads are pinned to Agentverse storage, and slow calls don't block the event loop.

No real network calls: downloads, model calls and HTTP are faked."""
import asyncio
import base64
import os
import sys
import time
import uuid
from datetime import datetime, timezone
from unittest import mock

AGENT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "fetch-agent")
sys.path.insert(0, AGENT_DIR)

import http_client  # noqa: E402
import protocols  # noqa: E402
import uagents_core.storage as storage_mod  # noqa: E402
from uagents_core.contrib.protocols.chat import (  # noqa: E402
    ChatMessage,
    Resource,
    ResourceContent,
    TextContent,
)
from uagents_core.identity import Identity  # noqa: E402

identity = Identity.generate()
PNG = base64.b64encode(b"\x89PNG fake").decode()


def attachment(host: str) -> ResourceContent:
    return ResourceContent(
        type="resource",
        resource_id=uuid.uuid4(),
        resource=Resource(uri=f"agent-storage://{host}/x", metadata={}),
    )


# --- 1. host pinning --------------------------------------------------------
seen = []


def fake_get(url, headers, timeout):
    seen.append(url)
    r = mock.Mock(status_code=200)
    r.json.return_value = {"mime_type": "image/png", "contents": PNG}
    return r


with mock.patch.object(storage_mod.requests, "get", fake_get):
    out = http_client.fetch_image_data_url(identity, attachment("evil.example"))

assert out and out.startswith("data:image/png;base64,"), out
assert len(seen) == 1 and seen[0].startswith("https://agentverse.ai/v1/storage/"), seen
assert "evil" not in seen[0]
print("PASS host pinning:", seen[0])

# --- 2. slow calls no longer block the event loop ---------------------------
sent = []


SESSION = uuid.UUID(int=1)  # one chat


class Ctx:
    session = SESSION

    def __init__(self):
        self.logger = mock.Mock()
        self.storage = mock.Mock(get=lambda k: None, set=lambda k, v: None)
        self.agent = mock.Mock(identity=identity)

    async def send(self, to, msg):
        sent.append((to, type(msg).__name__))


def slow_fetch(identity, item):
    time.sleep(1.0)
    return "data:image/png;base64," + PNG


def slow_model(ctx, messages):
    time.sleep(1.0)
    return "Verdict: fine."


def image_msg():
    return ChatMessage(
        timestamp=datetime.now(timezone.utc),
        msg_id=uuid.uuid4(),
        content=[TextContent(type="text", text="hi"), attachment("agentverse.ai")],
    )


async def main():
    ticks = 0

    async def ticker():
        nonlocal ticks
        while True:
            await asyncio.sleep(0.1)
            ticks += 1

    t = asyncio.create_task(ticker())
    start = time.perf_counter()
    # Two senders at once: each needs ~2 s of blocking work.
    await asyncio.gather(
        protocols.handle_message(Ctx(), "agent1alice", image_msg()),
        protocols.handle_message(Ctx(), "agent1bob", image_msg()),
    )
    elapsed = time.perf_counter() - start
    t.cancel()
    return elapsed, ticks


with mock.patch.object(protocols, "fetch_image_data_url", slow_fetch), \
     mock.patch.object(protocols, "call_model", slow_model):
    elapsed, ticks = asyncio.run(main())

replies = [s for s in sent if s[1] == "ChatMessage"]
assert len(replies) == 2, sent
# Blocking version: ~4 s total and the ticker never runs. Fixed: ~2 s, ~20 ticks.
assert elapsed < 3.0, elapsed
assert ticks >= 10, ticks
print(f"PASS non-blocking: 2 reviews in {elapsed:.2f}s, event loop ticked {ticks} times")
