"""A message flood doesn't slow reviews, and every usage ping is sent (accurate count).

No real network calls: downloads, model calls and HTTP are faked."""
import asyncio
import os
import sys
import threading
import time
from unittest import mock

AGENT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "agent")
sys.path.insert(0, AGENT_DIR)

import http_client  # noqa: E402

ok = 0


def check(name, cond, detail=""):
    global ok
    assert cond, f"FAIL {name}: {detail}"
    ok += 1
    print("PASS", name)


sent = []
lock = threading.Lock()
release = threading.Event()


class Resp:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def slow_urlopen(req, timeout):
    release.wait(timeout=5)  # hang like a slow server until released
    with lock:
        sent.append((threading.current_thread().name, req.data))
    return Resp()


N = 200
with mock.patch.object(http_client, "MS_PROJECT_ID", "p"), \
     mock.patch.object(http_client, "MS_INGEST_KEY", "k"), \
     mock.patch.object(http_client.urllib.request, "urlopen", slow_urlopen):

    async def flood_then_review():
        for i in range(N):
            http_client.track_usage(f"agent1user{i}")
        # Review-style blocking calls on the default pool must start at once.
        start = time.perf_counter()
        await asyncio.gather(*(asyncio.to_thread(time.sleep, 0.05) for _ in range(8)))
        return time.perf_counter() - start

    took = asyncio.run(flood_then_review())
    check("reviews not delayed while pings are stuck", took < 0.5, f"{took:.2f}s")

    release.set()
    deadline = time.time() + 10
    while len(sent) < N and time.time() < deadline:
        time.sleep(0.05)
    check(f"all {N} pings sent, none dropped", len(sent) == N, len(sent))
    check("every sender counted exactly once", len({d for _, d in sent}) == N)
    check("pings ran on the ping threads", all(n.startswith("usage-ping") for n, _ in sent))

print(f"\nAll {ok} checks passed.")
