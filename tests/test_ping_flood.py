"""A message flood doesn't block the event loop, and every usage ping is sent.

No real network calls: downloads, model calls and HTTP are faked."""
import asyncio
import os
import sys
import threading
import time
from unittest import mock

AGENT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "fetch-agent")
sys.path.insert(0, AGENT_DIR)

import fetch_users_ping  # noqa: E402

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
with mock.patch.dict(os.environ, {"MS_PROJECT_ID": "p", "MS_INGEST_KEY": "k", "MS_USERS_ENDPOINT": ""}), \
     mock.patch.object(fetch_users_ping.urllib.request, "urlopen", slow_urlopen):

    async def flood():
        start = time.perf_counter()
        for i in range(N):
            fetch_users_ping.track_shipmas_user(f"agent1user{i}")
        await asyncio.sleep(0)
        took = time.perf_counter() - start
        release.set()
        return took

    took = asyncio.run(flood())  # waits for the default pool to finish
    check("event loop not blocked while pings are stuck", took < 0.5, f"{took:.2f}s")
    check(f"all {N} pings sent, none dropped", len(sent) == N, len(sent))
    check("every sender counted exactly once", len({d for _, d in sent}) == N)

print(f"\nAll {ok} checks passed.")
