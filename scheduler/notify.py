import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests

import config

NTFY_URL = "https://ntfy.sh"

# SC-55: alert links go through Scout so a tap can be counted. Scout's site sleeps overnight on the free plan
# (scripts/keep_awake.sh keeps it awake from 6 AM to midnight Central), and a sleeping site would make the first tap
# wait about a minute, so outside those hours alerts keep the job's own link and those opens are not counted.
DASHBOARD_URL = config.BASE_URL
TRACKED_FROM_HOUR = int(os.environ.get("KEEP_AWAKE_FROM_HOUR", "6"))

# For the "Discovered" label in notifications only - purely display, doesn't
# affect anything stored (all timestamps in the DB stay UTC). cron-job.org's
# schedule is configured in this zone, so it's a reasonable stand-in for
# "the user's local time" for a single-user personal tool.
LOCAL_TZ = ZoneInfo("America/Chicago")


def _format_discovered_at(dt):
    return dt.astimezone(LOCAL_TZ).strftime("%b %-d, %-I:%M %p %Z")


def tracking_allowed(now=None):
    """Is Scout's site awake right now, so an alert can link through it? (Same hours as keep_awake.sh.)"""
    return (now or datetime.now(timezone.utc)).astimezone(LOCAL_TZ).hour >= TRACKED_FROM_HOUR


def alert_link(token):
    return f"{DASHBOARD_URL}/a/{token}"


def checkin_link(token, grouped):
    """Where a tap on a check-in push goes (SC-73): through Scout, like a new-role alert, so the tap is counted, and on to
    the Applications tab (to the one row for a single job). No token (or the site asleep): the tab itself."""
    if not token:
        return f"{DASHBOARD_URL}/?tab=applications"
    return f"{DASHBOARD_URL}/a/{token}/checkin" + ("?all=1" if grouped else "")


def health_topic():
    """The owner's channel name. A pasted "ntfy.sh/name" address works too: sent as it is, ntfy refuses it."""
    return os.environ.get("NTFY_HEALTH_TOPIC", "").strip().rstrip("/").rsplit("/", 1)[-1]


def _post(payload, label):
    """POST to ntfy. Returns True on success; False (and prints) on any network
    error or non-2xx response - callers use this to raise a health alert rather
    than failing silently."""
    try:
        resp = requests.post(NTFY_URL, json=payload, timeout=10)
        resp.raise_for_status()
        return True
    except requests.RequestException as e:
        print(f"{label} send failed: {e}")
        return False


def notify_new_postings(new_postings, ntfy_topic, discovered_at=None):
    """Returns True if sent (or nothing to send), False if the send failed.

    Push a phone notification via ntfy.sh for genuinely new postings, to
    one user's own topic - each user has their own ntfy_topic (users table),
    so this is called once per user with their matching subset of postings.

    new_postings: list of {"company": str, "title": str, "url": str, "open_url": str (optional)}.
    open_url is Scout's own link for this alert (SC-55); the tap goes there, and on to url, when it is given.

    Includes an explicit "Discovered <time>" line in the message itself -
    this is when *we* found it, which can differ by hours from the ATS's own
    claimed posting date the dashboard shows in its "Posted" column. Labeling
    it directly in the notification avoids the two being confused later.
    """
    topic = ntfy_topic
    if not topic or not new_postings:
        return True

    discovered_label = _format_discovered_at(discovered_at or datetime.now(timezone.utc))

    if len(new_postings) == 1:
        p = new_postings[0]
        title = f"New: {p['company']}"
        message = f"{p['title']}\nDiscovered {discovered_label}"
        click = p.get("open_url") or p["url"]
    else:
        title = f"{len(new_postings)} new design roles"
        lines = [f"{p['company']}: {p['title']}" for p in new_postings[:10]]
        message = "\n".join(lines) + f"\n\nDiscovered {discovered_label}"
        click = None

    payload = {"topic": topic, "title": title, "message": message, "priority": 4}
    if click:
        payload["click"] = click

    return _post(payload, "Notification")


def notify_checkins(items, ntfy_topic, click):
    """Returns True if sent (or nothing to send), False if the send failed.

    One check-in push for one person (SC-73, copy from SC-64). items: [{"company", "title", "level" (1 to 3), "days"
    (since they applied)}]. One job: "Did you hear back?" (level 3: "Should I close it?") with the company, title and
    how long ago they applied; several share one push ("Any word on 3 applications?"), which has no buttons. `click` is
    where a tap goes (see checkin_link)."""
    if not ntfy_topic or not items:
        return True
    if len(items) == 1:
        item = items[0]
        close = item["level"] >= 3
        title = "Should I close it?" if close else "Did you hear back?"
        message = f"{item['company']}: {item['title']}\nYou applied {item['days']} days ago" + (", and there has been no word." if close else ".")
    else:
        title = f"Any word on {len(items)} applications?"
        message = "\n".join(f"{i['company']}: {i['title']}" for i in items[:10])
    payload = {"topic": ntfy_topic, "title": title, "message": message, "priority": 3, "click": click}
    return _post(payload, "Check-in")


def next_seven_am(now=None):
    """The next 7:00 AM Central after now (SC-93: night runs finish while the owner sleeps)."""
    local = (now or datetime.now(timezone.utc)).astimezone(LOCAL_TZ)
    seven = local.replace(hour=7, minute=0, second=0, microsecond=0)
    if seven <= local:
        seven = datetime.combine(local.date() + timedelta(days=1), seven.time(), tzinfo=LOCAL_TZ)
    return seven


def notify_needs_you(title, count, link, deliver_at):
    """One push about open "Needs you" items, on the owner's health channel, held by ntfy until deliver_at (SC-93).
    Returns "sent", "failed" or "no channel": unlike the health alerts, an unset channel is never counted as sent."""
    topic = health_topic()
    if not topic:
        return "no channel"
    message = title if count == 1 else f"{title}\nand {count - 1} more on the board"
    payload = {"topic": topic, "title": "Scout needs you", "message": message, "priority": 4, "click": link,
               "delay": str(int(deliver_at.timestamp()))}
    return "sent" if _post(payload, "Needs-you push") else "failed"


def notify_health_alerts(alerts):
    """Push pipeline health/ops alerts via a separate ntfy topic from job
    matches - mixing them in would undermine "notification = new job" as a
    mental model. No-ops silently if NTFY_HEALTH_TOPIC isn't set.

    alerts: list of plain-text alert strings.
    """
    topic = health_topic()
    if not topic or not alerts:
        return True

    title = f"{len(alerts)} pipeline health alerts" if len(alerts) > 1 else "Pipeline health alert"
    message = "\n\n".join(alerts[:10])
    payload = {"topic": topic, "title": title, "message": message, "priority": 4, "tags": ["warning"]}

    return _post(payload, "Health alert")
