"""Ted's ten benchmark roles (SC-103): is each company's board listed, was the role collected, and would a filter hide it?

    python scripts/benchmark_check.py               # filters: the default design titles, remote in the US
    python scripts/benchmark_check.py --user 1      # filters: that person's saved settings (users.id)

Read-only: the database session refuses writes. It asks no job site anything, so "not collected" means Scout never
stored it, not that the role is gone. The hiding rules are the dashboard's own functions, not copies of them."""
import argparse
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import psycopg2.extras  # noqa: E402
from dotenv import load_dotenv  # noqa: E402

from dashboard.filters import WORK_TYPES, work_type  # noqa: E402
from dashboard.skill_filter import apply_skill_cutoff  # noqa: E402
from db.db import get_conn, get_user_profile, get_user_skill_cutoff, get_user_work_types  # noqa: E402
from role_categories import (  # noqa: E402
    DEFAULT_DESIGN_TITLES, matches_city, matches_keywords, matches_level, matches_typed_level, matches_work_type,
)

TARGET = timedelta(hours=4)
POSTED_DEFAULT = timedelta(days=7)  # the dashboard's Posted filter until a person changes it (DEFAULT_RANGE in dashboard/app.py)
SINCE = datetime(2026, 12, 1, tzinfo=timezone.utc)  # the roles went up around 12/15; older roles of the same title are not them
CENTRAL = ZoneInfo("America/Chicago")

# (company, site, board name on that site or None if nobody has found it, words the title must contain, role as Ted wrote it)
BENCHMARK = [
    ("Conduct", "ashby", "conduct", ["product designer"], "Product Designer"),
    ("Go", None, None, ["product designer"], "Senior Product Designer, Enterprise Experiences"),
    ("Zero Homes", "ashby", "zerohomes", ["product designer"], "Senior Product Designer"),
    ("CUBE", "ashby", "cube", ["product designer"], "Product Designer"),
    ("Reejig", "ashby", "reejig", ["product designer"], "Product Designer"),
    ("Cape", "ashby", "cape", ["product designer"], "Product Designer"),
    ("Opal Security", "ashby", "opal", ["product designer"], "Product Designer (Contract)"),
    ("ServiceTitan", "ashby", "servicetitan", ["staff", "product designer"], "Staff Product Designer"),
    ("Multiverse", "ashby", "multiverse", ["lead", "product designer"], "Lead Product Designer, AI Experience"),
    ("Chatbase", "ashby", "chatbase", ["product designer"], "Product Designer"),
]

DEFAULT_SETTINGS = {"titles": DEFAULT_DESIGN_TITLES, "level": None, "one_level_up": False, "city": None,
                    "work_types": None, "skills": [], "skill_cutoff": None}


def is_the_role(title, words):
    return all(re.search(r"\b" + re.escape(w) + r"\b", title or "", re.IGNORECASE) for w in words)


def board_line(board, identifier):
    """What to say about the board, and whether Scout reads it."""
    if identifier is None:
        return "not listed (nobody has found this company's board yet)", False
    if board is None:
        return "not listed", False
    if board["tier"] == "off":
        return "listed, but switched off", False
    return f"listed, last read {when(board['last_success_at'])}", True


def why_not_collected(board, listed):
    if not listed:
        return "Scout does not read this board"
    last = board["last_success_at"]
    if last is None or last < SINCE:
        return "Scout has not managed to read the board since the role went up"
    return f"Scout reads the board but has stored no role with this title since {SINCE.month}/{SINCE.day}"


def hidden_by(role, settings):
    """The settings that keep this role off the person's list (empty: it shows). Skills are checked apart, in main."""
    rules = []
    if role["status"] != "open":
        rules.append("closed (the company took it down)")
    kind = work_type(role["location"], role["remote_type"])
    if not matches_work_type(kind, settings["work_types"]):
        rules.append("Work type (it counts as %s)" % (WORK_TYPES[kind].lower() if kind else "remote outside the US"))
    if not matches_keywords(role["title"], settings["titles"]):
        rules.append("target titles")
    if not (matches_level(role["title"], settings["level"], settings["one_level_up"])
            or matches_typed_level(role["title"], settings["titles"])):
        rules.append("level")
    if not matches_city(kind, role["location"], settings["city"]):
        rules.append("city")
    if role.get("applied"):
        rules.append("marked applied (it is under Applications)")
    if role.get("hidden_at"):
        rules.append("hidden by hand")
    return rules


def lag_line(posted, first_seen, site=None):
    if posted is None:
        return "the board gives no posting time"
    if site == "workday":
        return "unknown: Workday gives a day, not a time"
    if posted == first_seen:  # a board's first scan copies the posting time (db.upsert_postings, backfill)
        return "unknown: it was picked up by a first scan or a re-scan, which records the posting time instead"
    lag = first_seen - posted
    if lag < timedelta(0):
        return "posting time is later than the first sighting, so it was reposted; no delay can be worked out"
    minutes = int(lag.total_seconds() // 60)
    took = f"{minutes // 60}h {minutes % 60:02d}m" if minutes >= 60 else f"{minutes}m"
    return f"stored {took} after posting ({'within' if lag <= TARGET else 'OVER'} 4 hours)"


def age_note(first_seen, now):
    """Said beside "shown": the Posted filter drops every role in time, so it is not counted as hiding this one."""
    return " (now past the Posted filter's default week, so not on the default list today)" if now - first_seen > POSTED_DEFAULT else ""


def when(moment):
    if moment is None:
        return "never"
    local = moment.astimezone(CENTRAL)
    return f"{local.month}/{local.day} {local.strftime('%I:%M %p').lstrip('0')}"


def load_settings(conn, user_id):
    if user_id is None:
        return dict(DEFAULT_SETTINGS)
    profile = get_user_profile(conn, user_id)
    if profile is None:
        sys.exit(f"No saved profile for user {user_id}.")
    return {**profile, "work_types": get_user_work_types(conn, user_id),
            "skill_cutoff": get_user_skill_cutoff(conn, user_id)}


def find_board(cur, site, identifier):
    if identifier is None:
        return None
    cur.execute(
        "SELECT c.id, c.tier, h.last_success_at FROM companies c LEFT JOIN source_health h ON h.company_id = c.id"
        " WHERE c.ats_type = %s AND lower(c.ats_identifier) = lower(%s)", (site, identifier))
    return cur.fetchone()


def find_roles(cur, company_id, words, user_id):
    cur.execute(
        "SELECT p.id, p.title, p.location, p.remote_type, p.status, p.ats_posted_at, p.first_seen_at,"
        "       up.applied, up.hidden_at"
        " FROM postings p LEFT JOIN user_postings up ON up.posting_id = p.id AND up.user_id = %s"
        " WHERE p.company_id = %s ORDER BY p.first_seen_at", (user_id, company_id))
    return [r for r in cur.fetchall() if is_the_role(r["title"], words)]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--user", type=int, help="users.id whose saved settings decide what is hidden")
    args = parser.parse_args()

    load_dotenv(".env.local")  # here, not at import, so the tests never load it
    conn = get_conn()
    conn.set_session(readonly=True)
    now = datetime.now(timezone.utc)
    listed_n = collected_n = shown_n = 0
    whose = f"user {args.user}'s saved settings" if args.user is not None else "the default design titles, remote in the US"
    print(f"Benchmark check, {when(now)} Central. Filters: {whose}.\n")
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        settings = load_settings(conn, args.user)
        for company, site, identifier, words, role_name in BENCHMARK:
            board = find_board(cur, site, identifier)
            line, listed = board_line(board, identifier)
            listed_n += board is not None
            print(f"{company}: {role_name}\n  Board: {line}")
            found = find_roles(cur, board["id"], words, args.user) if board else []
            roles = [r for r in found if r["first_seen_at"] >= SINCE]
            older = [r for r in found if r["first_seen_at"] < SINCE and r["status"] == "open"]
            if not roles:
                print(f"  Role: not collected. {why_not_collected(board, listed)}")
                for role in older:
                    print(f"    An older open role has this title (stored {when(role['first_seen_at'])}, {role['location'] or 'no location'}); it may or may not be the one")
                print()
                continue
            collected_n += 1
            any_shown = False
            for role in roles:
                rules = hidden_by(role, settings)
                if apply_skill_cutoff(conn, [role], settings["skills"], settings["skill_cutoff"])[1]:
                    rules.append("minimum skills")
                any_shown |= not rules
                print(f"  Role: collected {when(role['first_seen_at'])}, \"{role['title'].strip()}\", {role['location'] or 'no location'}")
                print(f"    Time: {lag_line(role['ats_posted_at'], role['first_seen_at'], site)}")
                print(f"    Filters: {'hidden by ' + '; '.join(rules) if rules else 'shown' + age_note(role['first_seen_at'], now)}")
            shown_n += any_shown
            print()
    conn.close()
    print(f"Of {len(BENCHMARK)}: {listed_n} boards listed, {collected_n} roles collected, {shown_n} not hidden by a setting.")
    print("Not counted as hidden: the Posted filter (a week unless changed), which drops any role as it ages. Posting times come from the board, and a repost resets them.")


if __name__ == "__main__":
    main()
