"""One phone push for the open "Needs you" items that are urgent (SC-93). The night run calls this once, at the end.

    python scripts/push_needs.py items.json           # shows what would be sent; sends nothing
    python scripts/push_needs.py items.json --send    # sends it, held until 7 AM Central

items.json is the list of items read from the board: each has "id", "title", "urgency" ("now", "today" or later),
"status" and, once pushed, "pushedAt" (the board's {"id": ..., "data": {...}} shape works too). Only now and today
items that are open and not pushed yet count. After a send, the printed ids are the ones to mark with pushedAt.
It uses the owner's health channel (NTFY_HEALTH_TOPIC) and never opens the database."""
import argparse
import json
import os
import sys
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from scheduler.notify import next_seven_am, notify_needs_you  # noqa: E402

BOARD_URL = "https://claude.ai/artifact/CRgFQKKMeqi2Atw9HAa9fE#needs"
RECORD = os.path.join(ROOT, "private", "needs-push.json")  # git-ignored: what was last sent
URGENT = {"now": 0, "today": 1}


def is_open(data, now):
    """Open as the board shows it: no status yet, or a snooze that has run out, counts."""
    status = data.get("status") or "open"
    if status != "snoozed":
        return status == "open"
    try:
        until = datetime.fromisoformat(str(data.get("snoozedUntil", "")).replace("Z", "+00:00"))
    except ValueError:
        return False
    return (until if until.tzinfo else until.replace(tzinfo=timezone.utc)) <= now


def pick(items, now=None):
    """The items worth a push, most urgent first."""
    now, out = now or datetime.now(timezone.utc), []
    for item in items:
        data = {**item.get("data", item), "id": item.get("id")}
        if is_open(data, now) and data.get("urgency") in URGENT and not data.get("pushedAt"):
            out.append(data)
    return sorted(out, key=lambda d: URGENT[d["urgency"]])


def already_sent(record, deliver_at):
    try:
        with open(record) as f:
            return json.load(f).get("deliverAt") == deliver_at.isoformat()
    except (OSError, ValueError):
        return False


def run(items, send, now=None, record=RECORD):
    """Returns (what happened, ids covered)."""
    wanted = pick(items, now)
    if not wanted:
        return "nothing to push", []
    deliver_at, ids = next_seven_am(now), [d["id"] for d in wanted]
    if already_sent(record, deliver_at):
        return "a push for that morning was already sent", []
    if not send:
        return f"would send {wanted[0]['title']!r} covering {len(ids)} item(s) at {deliver_at:%a %b %-d, %-I:%M %p %Z}", []
    result = notify_needs_you(wanted[0]["title"], len(ids), BOARD_URL, deliver_at)
    if result != "sent":
        return result, []
    os.makedirs(os.path.dirname(record), exist_ok=True)
    with open(record, "w") as f:
        json.dump({"deliverAt": deliver_at.isoformat(), "ids": ids}, f)
    return f"sent; arrives {deliver_at:%a %b %-d, %-I:%M %p %Z}", ids


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("items")
    parser.add_argument("--send", action="store_true")
    args = parser.parse_args(argv)
    from dotenv import load_dotenv
    load_dotenv(os.path.join(ROOT, ".env.local"))
    with open(args.items) as f:
        message, ids = run(json.load(f), args.send)
    print(message)
    if ids:
        print("mark pushedAt on:", " ".join(ids))
    return 0 if message.startswith(("sent", "would", "nothing", "a push")) else 1


if __name__ == "__main__":
    sys.exit(main())
