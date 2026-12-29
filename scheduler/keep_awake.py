"""SC-110: keep the free website from falling asleep.

Render puts it to sleep after 15 idle minutes, and the next visitor waits behind Render's "waking up" page. GitHub's
runs also visit it (scripts/keep_awake.sh) but start too irregularly to prevent that. The Workday job runs on Render,
on time, every 15 minutes, so it visits the site too: when it starts, every few minutes while it runs, and when it ends.
Same waking hours as the script. Only on Render, and nothing here can fail a run."""
import os
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from zoneinfo import ZoneInfo

import requests

import config

ZONE = ZoneInfo("America/Chicago")
FROM_HOUR = 6            # until midnight
EVERY_SECONDS = 5 * 60
# A quiet run lasts seconds. Ending at once would leave the visits 15 minutes apart, which is Render's limit, so the
# last one is held back until this long after the start.
HOLD_SECONDS = 2 * 60


def _wanted():
    return bool(os.environ.get("RENDER")) and datetime.now(ZONE).hour >= FROM_HOUR


def visit():
    try:
        code = requests.get(f"{config.BASE_URL}/login", timeout=5).status_code
    except Exception as e:  # noqa: BLE001 - a sleeping site times out here; the request still wakes it
        code = type(e).__name__
    print(f"keep-awake: visited the site -> {code}")


@contextmanager
def while_running():
    if not _wanted():
        yield
        return
    started, stop = time.monotonic(), threading.Event()

    def beat():
        visit()
        while not stop.wait(EVERY_SECONDS):
            visit()

    thread = threading.Thread(target=beat, daemon=True)
    thread.start()
    try:
        yield
    finally:
        time.sleep(max(0, HOLD_SECONDS - (time.monotonic() - started)))
        stop.set()
        thread.join(timeout=6)
        visit()
