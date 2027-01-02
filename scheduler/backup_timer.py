"""Backup timer (SC-120): start the main run when GitHub's own timer is late.

GitHub starts scheduled workflows on a best-effort basis. On 1/1 it started the main run twice in 17 hours, so every
site but Workday went unread for up to 8 hours. The Workday job runs on Render, on time, every 15 minutes, so it looks
at when the main run last started and, if that was too long ago, asks GitHub to start one. GitHub still does the run,
one at a time. Without GITHUB_DISPATCH_TOKEN this does nothing, and nothing here can fail a run.

If GitHub refuses (an expired key, say), the health channel hears about it at most once a day. The time of that warning is
kept in ats_cooloff under its own name, with no pause, so that it needs no new table."""
import os

import requests

from db.db import get_ats_cooloffs, get_conn, minutes_since_main_run, save_ats_cooloff
from scheduler.notify import notify_health_alerts

LATE_AFTER_MINUTES = 20  # the main run is due every 15, and this job looks every 15
NOTICE_KEY = "backup_timer"
WARN_EVERY_HOURS = 24
DISPATCH_URL = "https://api.github.com/repos/tedunruh/job-discovery-mvp/actions/workflows/collect.yml/dispatches"


def _warn(status):
    """Tell the health channel, unless it was told within the last day."""
    conn = get_conn()
    try:
        told = get_ats_cooloffs(conn).get(NOTICE_KEY, {}).get("alerted_hours")
        if told is not None and told < WARN_EVERY_HOURS:
            return
        if notify_health_alerts([f"The main collector is late and GitHub would not start it (status {status}). "
                                 f"The key GITHUB_DISPATCH_TOKEN on the Render Workday job may have expired."]):
            save_ats_cooloff(conn, NOTICE_KEY, 0, 0, alerted=True)
            conn.commit()
    finally:
        conn.close()


def start_main_run_if_late():
    """True if a run was asked for."""
    token = os.environ.get("GITHUB_DISPATCH_TOKEN", "").strip()
    if not token:
        return False
    try:
        conn = get_conn()
        try:
            since = minutes_since_main_run(conn)
        finally:
            conn.close()
        if since is not None and since <= LATE_AFTER_MINUTES:
            return False
        response = requests.post(DISPATCH_URL, json={"ref": "main"}, timeout=15,
                                 headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})
        if not response.ok:
            print(f"backup timer: GitHub would not start the main run (status {response.status_code})")
            _warn(response.status_code)
            return False
    except Exception as e:  # noqa: BLE001 - the Workday run matters more than this
        print(f"backup timer: could not check or start the main run: {type(e).__name__}")
        return False
    waited = "never" if since is None else f"{since:.0f} minutes ago"
    print(f"backup timer: the main run last started {waited}, so asked GitHub to start one")
    return True
