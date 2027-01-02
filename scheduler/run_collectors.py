import math
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from collectors import ashby, descriptions, greenhouse, http, lever, pay, rippling, workable, workday
from collectors.filters import is_design_role
from dashboard.filters import work_type
from db.db import (
    clear_ats_cooloff,
    clear_closed_descriptions,
    content_hash,
    ensure_conn,
    finish_scheduler_run,
    get_all_user_keywords,
    get_all_user_profiles,
    get_all_user_role_categories,
    get_all_users,
    get_ats_cooloffs,
    get_companies_to_scan,
    ensure_alert_token,
    get_conn,
    get_db_now,
    get_open_posting_hashes,
    mark_wide_scanned,
    get_source_health,
    keep_seen_postings_open,
    mark_full_ingest_done,
    mark_notified,
    mark_stale_postings_closed,
    minutes_since_run_of,
    promote_hot_boards,
    record_fetch_failure,
    record_fetch_success,
    record_tail_scan_results,
    record_zero_result,
    save_ats_cooloff,
    save_run_requests,
    set_scan_markers,
    start_scheduler_run,
    touch_source_health,
    upsert_postings,
)
from role_categories import alerts_active, matches_city, matches_profile, matches_profile_titles, matches_work_type
from scheduler.checkin_push import send as send_checkins
from scheduler.crash_alerts import crash_message, previous_streak, recovered_message, should_alert_crash
from scheduler.describe import DescriptionStep, build_gate, extra_workday_queries
from scheduler.heartbeat import ping_failure, ping_success
from scheduler.notify import alert_link, notify_health_alerts, notify_new_postings, tracking_allowed
from scheduler.web_alerts import WebAlerts
from scheduler import backup_timer, keep_awake
from scheduler.quota_warning import check as check_neon_quota

# The schedule is every ~15 min (external cron); a gap past this means runs
# were missed - cron-job.org down, GitHub dispatch delayed, or the job failing early.
MAX_RUN_GAP_MINUTES = 90

# The core companies (tier 'core') are fetched concurrently, in full: network-bound,
# different hosts mostly; all DB work stays sequential on one connection.
FETCH_WORKERS = 8

# Discovered boards (tiers 'hot' / 'cold', SC-49) are scanned for design roles only.
# Hot boards (have had a design role) every run; cold boards once they have gone COLD_DUE_HOURS unchecked, so a new
# design role there is found within hours and the board turns hot. Picking by time since last check, not by a slot of
# the clock, means a late or skipped run delays a board by a run instead of a whole cycle (SC-108).
RUN_INTERVAL_SECONDS = 15 * 60
COLD_SLICES = 16   # an on-time run takes at most this share of a site's cold boards: 16 runs x 15 min = COLD_DUE_HOURS
COLD_DUE_HOURS = 4
COLD_EARLY_MINUTES = 10  # runs sit on a 15-minute grid
# GitHub often starts a run late. A late run takes a bigger share, to make up the time, but never more than this many.
COLD_CATCH_UP = 2
TAIL_WORKERS = 12
# Workday refuses often (GitHub's servers outright, Render's about four times in ten), too often to read every board every
# 2 hours (SC-106). So each board is due about once a day, only while it is between 8 AM and 8 PM somewhere in the
# continental US (accounts hold no time zone), and boards with a product or UX design role open are read first; the
# others get what is left of each run.
WORKDAY_GAP_HOURS = 20
WORKDAY_EARLY_MINUTES = 10  # runs sit on a 15-minute grid
WORKDAY_CAP = 10  # about 290 boards over the day's 60 runs needs 5; the rest is room for refused ones
WORKDAY_OPENS = (ZoneInfo("America/New_York"), 8)
WORKDAY_CLOSES = (ZoneInfo("America/Los_Angeles"), 20)
# SC-112: what a board's scan_marker says once it has been read the one-page way. The first such read is silent.
WORKDAY_MARKER = "p1"
WORKDAY_CLOSE_DAYS = 14  # a role no read has returned for this long is taken as closed
# SC-106: Workday refuses GitHub's servers, so a second job (on Render) reads only Workday. If that job goes this long
# without finishing a run, the main run says so, once.
SIDE_JOB_SILENT_MINUTES = 180
TAIL_CHUNK = 48  # boards fetched per batch: the time budget is only checked between batches, and a batch
# of Workday first scans (several seconds each) must not be able to overrun it by minutes
# Per-ATS cap on simultaneous requests, so a few thousand boards don't hammer one host.
TAIL_PER_ATS = {"greenhouse": 4, "ashby": 5, "lever": 4, "workable": 4, "rippling": 4, "workday": 3}
TAIL_COMMIT_EVERY = 100
# SC-106: the Workday job asks one request every few seconds, so it works in small batches (the time budget is checked
# between them) and reads fewer descriptions a run; the rest wait for the next run.
SIDE_JOB_CHUNK = 6
SIDE_JOB_DESCRIPTIONS = 10
# An ATS that answers this many requests in one run with 429/403 is rate-limiting or blocking
# us. Stop asking it for the rest of the run (the boards stay first in line for the next
# run) instead of failing hundreds of boards and prolonging the block - Workable once held
# one for ~23 hours.
RATE_LIMIT_TRIP = 5
# SC-106: Workday refuses single requests even when it is otherwise answering, so for it only refusals in a row count
# (a board that answers starts the count again). Elsewhere every refusal in the run counts.
TRIP_IN_A_ROW = {"workday"}
# When an ATS trips the breaker, stop asking it for a while (it was refusing the collector's servers for over a day, and
# retrying every run only gave it more to refuse). The first refusal pauses it 1 hour, a second in a row 2, then 4, then 6
# hours. After the pause the next run asks again (the breaker stops that at RATE_LIMIT_TRIP refusals); one success clears it.
COOLOFF_MINUTES = (60, 120, 240, 360)
# Say so about a block once a day, not every hour (a block can last days and the phone is not a log). A refusal that clears
# after one pause stays quiet; the first alert is on the second refusal in a row, and the next one a day later.
ALERT_EVERY_HOURS = 24
WORKABLE_EVERY = 2  # hot Workable boards are checked every Nth run (they rarely post)
# Greenhouse refused us after a few hundred boards in a run and stayed closed for hours, so it is asked for fewer, picked
# by how long since each was checked rather than by the clock (a late or missed run then costs nothing). SC-99.
GREENHOUSE_DUE_HOURS = {"hot": 2, "cold": 4}
GREENHOUSE_TAIL_CAP = 422   # with the ~81 core Greenhouse boards, about 503 requests a run
# Past this, don't start more tail work this run (the next run picks it up); keeps a run
# well inside the 15 min cadence even if an ATS is slow.
TAIL_TIME_BUDGET_SECONDS = 600
# Alert the operator when this share of scanned discovered boards failed (individual boards
# fail all the time at this scale; a spike means something systemic).
TAIL_FAILURE_ALERT_RATIO = 0.10
TAIL_FAILURE_ALERT_MIN = 30

COLLECTORS = {
    "greenhouse": greenhouse.fetch,
    "lever": lever.fetch,
    "ashby": ashby.fetch,
    "workday": workday.fetch_first_pages,
    "workable": workable.fetch,
    "rippling": rippling.fetch,
}
# Same, but cheaper where the ATS allows it (Greenhouse without full job descriptions).
TAIL_COLLECTORS = dict(COLLECTORS, greenhouse=lambda ident: greenhouse.fetch(ident, light=True))
_ats_slots = {ats: threading.Semaphore(n) for ats, n in TAIL_PER_ATS.items()}
_rate_limited = {}  # ats -> rate-limit answers so far this run
_succeeded = {}  # ats -> boards fetched without an error so far this run (a success ends a cool-off)
_rate_lock = threading.Lock()
_boards_asked = {}  # ats -> boards requested so far this run (SC-100)
_boards_skipped = {}  # ats -> boards left unasked because it was refusing us
# SC-51: the description step for this run (None when not running, so tests and scripts that call the
# fetch functions directly are unaffected). The fetch workers read it to tag wanted roles.
_describer = None


def _names(value):
    return {name.strip().lower() for name in (value or "").split(",") if name.strip()}


def _side_job():
    """COLLECT_ONLY names the sites of a second, narrower job. None set = this is the main run."""
    return _names(os.environ.get("COLLECT_ONLY"))


def _sites():
    """The sites this run reads: COLLECT_ONLY if set, otherwise all of them; less whatever COLLECT_SKIP names."""
    return (_side_job() or set(COLLECTORS)) - _names(os.environ.get("COLLECT_SKIP"))


def side_job_went_silent(since_minutes, gap_minutes):
    """True for the one main run in which the side job's silence passes the limit (since_minutes None = it never ran)."""
    if since_minutes is None or since_minutes <= SIDE_JOB_SILENT_MINUTES:
        return False
    return since_minutes - (gap_minutes or RUN_INTERVAL_SECONDS / 60) <= SIDE_JOB_SILENT_MINUTES


def workday_hours(now):
    """Is it between 8 AM and 8 PM for someone in the continental US? (Opens with the East, closes with the West.)"""
    at = datetime.fromtimestamp(now, timezone.utc)
    (east, opens), (west, closes) = WORKDAY_OPENS, WORKDAY_CLOSES
    return at.astimezone(east).hour >= opens and at.astimezone(west).hour < closes


def select_workday(boards, now):
    """The Workday boards due now: none at night; otherwise those not checked for WORKDAY_GAP_HOURS (or ever), boards with
    design roles first and then longest overdue, at most WORKDAY_CAP."""
    if not workday_hours(now):
        return []
    wait = WORKDAY_GAP_HOURS * 3600 - WORKDAY_EARLY_MINUTES * 60
    due = []
    for c in boards:
        last = c.get("last_checked_at")
        overdue = float("inf") if last is None else now - last.timestamp() - wait
        if overdue >= 0:
            due.append((overdue, c))
    due.sort(key=lambda pair: (not pair[1].get("posts_design"), -pair[0]))
    return [c for _, c in due[:WORKDAY_CAP]]


class AtsBlocked(Exception):
    """This ATS is rate-limiting us this run: the board was not requested."""


def _note_success(ats):
    with _rate_lock:
        _succeeded[ats] = _succeeded.get(ats, 0) + 1
        if ats in TRIP_IN_A_ROW and _rate_limited.get(ats, 0) < RATE_LIMIT_TRIP:  # once tripped, stays tripped this run
            _rate_limited[ats] = 0


def _note_board(tally, ats):
    with _rate_lock:
        tally[ats] = tally.get(ats, 0) + 1


def _run_request_rows(paused):
    """SC-100: this run's numbers, one row per site, also printed so the log and the table can be compared."""
    counts = http.get_counts()
    rows = {}
    for ats in sorted(_sites()):
        row = counts.get(ats) or dict.fromkeys(http.COUNTED, 0)
        row.update(paused=ats in paused, boards_asked=_boards_asked.get(ats, 0), boards_skipped=_boards_skipped.get(ats, 0))
        rows[ats] = row
        print(f"requests {ats}: {row['requests']} sent, {row['refused_429']} refused 429, {row['refused_403']} refused 403, "
              f"{row['retries']} retries, {row['boards_asked']} boards asked, {row['boards_skipped']} skipped"
              + (" (paused)" if row["paused"] else ""))
    return rows


def _save_request_counts(conn, run_id, paused):
    """Save the counts on a connection with nothing pending. Returns a usable connection; never raises."""
    try:
        save_run_requests(conn, run_id, _run_request_rows(paused))
        conn.commit()
    except Exception as e:  # noqa: BLE001
        print(f"saving the request counts failed: {type(e).__name__}: {str(e).splitlines()[0] if str(e) else ''}")
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001
            pass
        conn = ensure_conn(conn)
    return conn


def _is_rate_limit(error):
    return getattr(getattr(error, "response", None), "status_code", None) == 429


def _note_rate_limit(ats, error):
    status = getattr(getattr(error, "response", None), "status_code", None)
    if status in (429, 403):
        retry = (getattr(error.response, "headers", None) or {}).get("Retry-After")
        print(f"  {ats} refused a request: status {status}, Retry-After {retry or 'not given'}")
        with _rate_lock:
            _rate_limited[ats] = _rate_limited.get(ats, 0) + 1


def run():
    health_alerts = []
    side = _side_job()
    with keep_awake.while_running() if side else nullcontext():  # SC-110: this job also keeps the website awake
        if side:
            backup_timer.start_main_run_if_late()  # GitHub's timer can be hours late; this job is on time
        try:
            if not side:
                health_alerts.extend(check_neon_quota())  # SC-65: warns before the plan runs out
            _run(health_alerts)
        except Exception as e:
            if side:  # SC-106: its own log shows the crash, and the main run says so if it stops finishing
                raise
            # Anything that escapes (DB down, a bug) used to surface only in the
            # GitHub Actions log. Push it to the health channel, then re-raise so
            # the workflow still fails visibly. SC-65: only the first crash of a streak (and a reminder every couple of
            # hours) is pushed; the rest stay quiet, and the error text carries no database address.
            streak = previous_streak()
            if should_alert_crash(streak):
                notify_health_alerts(health_alerts + [crash_message(e, streak)])
            else:
                print(f"Crash alert skipped: {streak.crashed + 1} crashed runs in a row, already alerted.")
            ping_failure()
            raise
    if health_alerts:
        print(f"{len(health_alerts)} health alert(s) — sending")
        notify_health_alerts(health_alerts)
    if side:  # the outage watchdog and the recovery note are about the main run
        return
    streak = previous_streak()  # the run before this one: did it crash? then say we are back, once
    if streak and streak.crashed:
        notify_health_alerts([recovered_message(streak)])
    # Only a run that completed counts as "alive" for the external monitor.
    ping_success()


def _fetch_company(company):
    """Runs in a worker thread. Returns (postings, None) or (None, exception).

    Tags each posting with is_design and drops the full payload of non-design
    ones straight away - every tracked company's whole board is held in memory
    at once, and only design roles keep their raw payload (see upsert_postings).
    """
    ats = company["ats_type"]
    if _rate_limited.get(ats, 0) >= RATE_LIMIT_TRIP:
        _note_board(_boards_skipped, ats)
        return None, AtsBlocked(ats)
    _note_board(_boards_asked, ats)
    try:
        postings = COLLECTORS[ats](company["ats_identifier"])
    except Exception as e:
        _note_rate_limit(ats, e)
        return None, e
    _note_success(ats)
    pay.attach(company["ats_type"], postings)  # SC-71: the pay the board gave as data, before the payload is dropped
    for p in postings:
        p["is_design"] = is_design_role(p.get("title") or "")
        if _describer is not None:
            _describer.prepare(company, p)  # before the payload below is dropped
        if not p["is_design"]:
            p["raw_json"] = None
    return postings, None


def _fetch_tail(company):
    """Worker-thread fetch for a discovered board. Returns (result, None) or (None, exception)
    where result = {"design": [storable design postings], "other": [non-design postings that pass
    someone's gate], "alive": any real posting came back}. Everything else is dropped immediately."""
    ats = company["ats_type"]
    marker = None
    with _ats_slots.get(ats, threading.Semaphore(2)):
        if _rate_limited.get(ats, 0) >= RATE_LIMIT_TRIP:
            _note_board(_boards_skipped, ats)
            return None, AtsBlocked(ats)
        _note_board(_boards_asked, ats)
        try:
            if ats == "workday":
                extra = _describer.extra_queries if _describer is not None else ()
                marker = WORKDAY_MARKER
                postings = workday.fetch_first_pages(company["ats_identifier"], extra)
            else:
                postings = TAIL_COLLECTORS[ats](company["ats_identifier"])
        except Exception as e:
            _note_rate_limit(ats, e)
            return None, e
    _note_success(ats)
    pay.attach(ats, postings)  # SC-71
    storable = [p for p in postings if _is_storable(p)]
    design, other = [], []
    for p in storable:
        if is_design_role(p["title"]):
            p["is_design"] = True
            if _describer is not None:
                _describer.prepare(company, p)
            design.append(p)
        elif _describer is not None:
            # SC-51 slice 2b: a role that is not a design role but passes someone's gate is kept too.
            p["is_design"] = False
            _describer.prepare(company, p)
            if p["wanted"]:
                p["raw_json"] = None  # the text, if the list had it, is already in p["description"]
                other.append(p)
    return {"design": design, "other": other, "alive": bool(storable), "marker": marker}, None


def _is_storable(p):
    return bool(p.get("ats_posting_id")) and bool((p.get("title") or "").strip()) and bool(p.get("url"))


def _tail_slot(now=None):
    return int((now if now is not None else time.time()) // RUN_INTERVAL_SECONDS) % COLD_SLICES


def select_core(companies, now=None):
    """Which core companies this run fetches: all of them, except that Workday ones wait their turn (select_workday)."""
    now = time.time() if now is None else now
    return [c for c in companies if c["ats_type"] != "workday"]  # SC-112: Workday ones are read with the others


def settle_cooloffs(conn, before, health_alerts):
    """After the run: pause every ATS that tripped the breaker (longer each time in a row) and clear the cool-off of one that
    answered. `before` is what get_ats_cooloffs returned at the start. Adds to `health_alerts` only when it is worth a
    phone buzz: the second refusal in a row (then at most once a day), and once when it answers again after that.
    Returns {ats: minutes} for the ones just paused."""
    paused = {}
    for ats, refusals in _rate_limited.items():
        if refusals >= RATE_LIMIT_TRIP and ats in TRIP_IN_A_ROW and ats in _succeeded:
            # SC-112: Workday refuses half of single requests even while answering, so five in a row happens by chance.
            # This run stops; the next one, 15 minutes on, asks again. Pauses are for a run that got nothing at all.
            continue  # the loop below clears any pause on record, since it answered
        if refusals >= RATE_LIMIT_TRIP:
            was = before.get(ats)
            level = min((was["level"] if was else 0) + 1, len(COOLOFF_MINUTES))
            ago = was["alerted_hours"] if was else None
            tell = level >= 2 and (ago is None or ago >= ALERT_EVERY_HOURS)
            save_ats_cooloff(conn, ats, level, COOLOFF_MINUTES[level - 1], alerted=tell)
            paused[ats] = COOLOFF_MINUTES[level - 1]
            if tell:
                health_alerts.append(f"{ats.capitalize()} keeps refusing our requests, so it is paused and retried automatically "
                                     f"(next try in about {COOLOFF_MINUTES[level - 1] // 60} h). No action needed; "
                                     f"you'll hear about it again only if it lasts another day.")
    for ats, state in before.items():
        if not state["active"] and ats not in paused and _succeeded.get(ats, 0) > 0:
            clear_ats_cooloff(conn, ats)
            if state["alerted_hours"] is not None:
                health_alerts.append(f"{ats.capitalize()} is answering again.")
    return paused


def select_tail(companies, now=None, gap_minutes=None):
    """Which discovered boards this run scans: every hot one (Workable's every other run), plus the cold ones that are
    due (select_cold, per site). Greenhouse and Workday pick their own: see select_greenhouse and select_workday."""
    now = time.time() if now is None else now
    slot = _tail_slot(now)
    picked = select_greenhouse([c for c in companies if c["ats_type"] == "greenhouse"], now)
    picked += select_workday([c for c in companies if c["ats_type"] == "workday"], now)
    cold = {}  # ats -> its cold boards
    for c in companies:
        if c["ats_type"] in ("greenhouse", "workday"):
            continue
        if c["tier"] == "hot":
            if c["ats_type"] == "workable" and c["id"] % WORKABLE_EVERY != slot % WORKABLE_EVERY:
                continue
            picked.append(c)
        elif c["tier"] == "cold":
            cold.setdefault(c["ats_type"], []).append(c)
    for boards in cold.values():
        picked += select_cold(boards, now, gap_minutes)
    return picked


def _longest_overdue(boards, now, wait_seconds, cap):
    """The boards due now (never checked, or not for `wait_seconds` of their tier), longest overdue first, at most
    `cap`. Tiers with no wait are left out. `now` is seconds since the epoch."""
    due = []
    for c in boards:
        if c["tier"] not in wait_seconds:
            continue
        last = c.get("last_checked_at")
        overdue = float("inf") if last is None else now - last.timestamp() - wait_seconds[c["tier"]]
        if overdue >= 0:
            due.append((overdue, c))
    due.sort(key=lambda pair: -pair[0])
    return [c for _, c in due[:cap]]


def select_greenhouse(boards, now):
    """The discovered Greenhouse boards that are due for their tier, longest overdue first, at most GREENHOUSE_TAIL_CAP."""
    waits = {tier: hours * 3600 for tier, hours in GREENHOUSE_DUE_HOURS.items()}
    return _longest_overdue(boards, now, waits, GREENHOUSE_TAIL_CAP)


def select_cold(boards, now, gap_minutes=None):
    """One site's cold boards due this run, longest overdue first. A run 15 minutes after the last takes at most a
    sixteenth of them; a later one takes a share in step with its gap, up to COLD_CATCH_UP sixteenths, so a site is
    asked no more per hour than if every run were on time."""
    wait = COLD_DUE_HOURS * 3600 - COLD_EARLY_MINUTES * 60
    on_time = RUN_INTERVAL_SECONDS / 60
    late = min(max((gap_minutes or on_time) / on_time, 1), COLD_CATCH_UP)
    return _longest_overdue(boards, now, {"cold": wait}, math.ceil(len(boards) / COLD_SLICES * late))


def _deliver(new_postings_by_user, health_alerts, web=None):
    """Send the alerts collected so far, then clear them. Called after the core companies and
    again after the discovered boards: alerts are marked as sent in the database as they are
    created, so they must go out before anything slow or fallible runs - otherwise a crash in
    between would lose them for good."""
    if not new_postings_by_user:
        return
    n_users = len(new_postings_by_user)
    print(f"{sum(len(b['postings']) for b in new_postings_by_user.values())} alert(s) for {n_users} user(s) — sending notifications")
    failures = 0
    for user_id, bucket in list(new_postings_by_user.items()):
        if not notify_new_postings(bucket["postings"], bucket["ntfy_topic"]):
            failures += 1
        if web is not None:  # SC-94: their own devices, or the end-of-run email; ntfy above is unchanged
            web.new_jobs(user_id, bucket["postings"])
    new_postings_by_user.clear()
    if failures:
        health_alerts.append(
            f"Push notification failed for {failures} of {n_users} user(s) this run — they won't be "
            f"told about their new posting(s) (still visible on the dashboard)."
        )


def order_for_fairness(boards):
    """Least-recently-checked first (never-checked boards lead), except that Workday boards with design roles go before all. When a backlog is bigger than one
    run's time budget, the budget cuts the list off; ordering by name would let the same early
    boards win every run and starve the rest. This way the cut-off boards go first next time."""
    oldest = datetime.min.replace(tzinfo=timezone.utc)
    return sorted(boards, key=lambda c: (not c.get("posts_design"), c.get("last_checked_at") or oldest))


def _wants_posting(user_id, posting, profiles, categories, keywords):
    """Does this person's profile want this role (before their Work type is checked)? People with
    a profile (SC-46) are matched on target titles and level, and only while their alerts are on;
    everyone else on their old role categories and keywords, exactly as before."""
    profile = profiles.get(user_id)
    if profile is None:
        return matches_profile(posting["title"], posting["is_design"],
                               categories.get(user_id, set()), keywords.get(user_id, []))
    return alerts_active(profile) and matches_profile_titles(
        posting["title"], profile["titles"], profile["level"], profile["one_level_up"])


def _run(health_alerts):
    global _describer
    conn = get_conn()
    new_postings_by_user = {}  # user_id -> {"ntfy_topic": str, "postings": [...]}
    run_id, paused, counts_saved = None, set(), False
    web = WebAlerts()
    try:
        side, sites = _side_job(), _sites()
        run_id, gap_minutes = start_scheduler_run(conn, ",".join(sorted(side)) or None)
        conn.commit()
        http.reset_counts()
        _boards_asked.clear()
        _boards_skipped.clear()
        if not side:
            for ats in sorted(set(COLLECTORS) - sites):  # read by a job of their own (SC-106)
                since = minutes_since_run_of(conn, ats)
                if side_job_went_silent(since, gap_minutes):
                    health_alerts.append(f"The {ats.capitalize()} job on Render has not finished a run in "
                                         f"{since / 60:.0f}h, so new {ats.capitalize()} roles are not coming in.")
        if not side and gap_minutes is not None and gap_minutes > MAX_RUN_GAP_MINUTES:
            health_alerts.append(
                f"Scheduler gap: {gap_minutes / 60:.1f}h since the previous collector run "
                f"(expected every 15-30 min). New roles in that window were discovered late."
            )
        settings_loaded_at = get_db_now(conn)  # before reading settings: see mark_wide_scanned
        all_user_categories = get_all_user_role_categories(conn)
        all_user_keywords = get_all_user_keywords(conn)
        all_user_profiles = get_all_user_profiles(conn)
        all_users = get_all_users(conn)
        web = WebAlerts.load(conn, all_users)
        _describer = DescriptionStep(
            build_gate(all_users, all_user_profiles, all_user_categories, all_user_keywords),
            budget=descriptions.FetchBudget(max_requests=SIDE_JOB_DESCRIPTIONS) if _side_job() else None,
            settings_loaded_at=settings_loaded_at,
            extra_queries=extra_workday_queries(all_users, all_user_profiles, all_user_categories, all_user_keywords))
        everything = [c for c in get_companies_to_scan(conn) if c["ats_type"] in sites]
        if not everything:
            print("No companies in the directory — nothing to do.")
            finish_scheduler_run(conn, run_id)
            conn.commit()
            return
        _rate_limited.clear()
        _succeeded.clear()
        cooloffs = get_ats_cooloffs(conn)
        paused = {ats for ats, state in cooloffs.items() if state["active"]}
        for ats in sorted(paused):
            print(f"{ats} is paused after rate-limiting us: not asked for another {cooloffs[ats]['minutes_left']} min")
        core = select_core([c for c in everything if c["tier"] == "core" and c["ats_type"] not in paused])
        tail = order_for_fairness(select_tail([c for c in everything if (c["tier"] != "core" or c["ats_type"] == "workday")
                                              and c["ats_type"] not in paused],
                                             gap_minutes=gap_minutes))

        def fan_out(conn, company, posting, posting_id):
            """Alert every user whose profile AND Work type fit this new role."""
            wtype = work_type(posting.get("location"), posting.get("remote_type"))
            for user in all_users:
                if not _wants_posting(user["id"], posting, all_user_profiles, all_user_categories, all_user_keywords):
                    continue
                if not matches_work_type(wtype, user["work_types"]):
                    continue
                profile = all_user_profiles.get(user["id"])
                if profile is not None and not matches_city(wtype, posting.get("location"), profile["city"]):
                    continue
                bucket = new_postings_by_user.setdefault(
                    user["id"], {"ntfy_topic": user["ntfy_topic"], "postings": []}
                )
                mark_notified(conn, user["id"], posting_id)
                alert = {"company": company["name"], "title": posting["title"], "url": posting["url"],
                         "location": posting.get("location"), "pay": posting.get("pay")}
                if tracking_allowed() or web.wants(user["id"]):
                    token = ensure_alert_token(conn, user["id"], posting_id)  # None if it can't be made: direct link
                    if token:
                        alert["token"] = token
                        if tracking_allowed():
                            alert["open_url"] = alert_link(token)
                bucket["postings"].append(alert)

        # ---- core companies: every role stored, full fetch -------------------------------
        t_core = time.time()
        describe_later = []  # (company, its roles): descriptions are fetched after alerts have gone out
        conn.commit()  # nothing pending while we wait on the network: a slow Workday run waits over 5 minutes here (SC-106)
        with ThreadPoolExecutor(max_workers=FETCH_WORKERS) as pool:
            fetched = list(pool.map(_fetch_company, core))
        conn = ensure_conn(conn)

        for company, (postings, error) in zip(core, fetched):
            company_id = company["id"]
            label = f"{company['name']} ({company['ats_type']})"
            print(f"{label}...")

            if isinstance(error, AtsBlocked):
                print("  skipped: rate-limiting us this run")   # not requested: neither a success nor a failure
                continue
            if error is not None and _is_rate_limit(error):
                print(f"  rate-limited (429), not the board's fault: {error}")   # no failure streak, no "degraded" alert
                continue
            if error is not None:
                print(f"  FAILED: {error}")
                is_new_degradation, streak = record_fetch_failure(conn, company_id)
                conn.commit()
                if is_new_degradation:
                    health_alerts.append(f"{label} has failed {streak} consecutive cycles: {error}")
                continue

            storable = [p for p in postings if _is_storable(p)]
            design_count = sum(1 for p in storable if p["is_design"])
            print(f"  {len(postings)} total, {design_count} design roles")

            health = get_source_health(conn, company_id)
            if health["status"] == "isolated":
                # Isolation is sticky - a source coming back non-zero on its own
                # doesn't prove a schema issue is actually fixed. Skip writing
                # until a human clears it (db.reset_source_health).
                print("  ISOLATED — skipping write, needs manual review to clear")
                touch_source_health(conn, company_id)
                conn.commit()
                continue

            if storable:
                # Health is judged on the whole board, not the design subset: a
                # company with 400 postings returning 0 is an anomaly, one with
                # no design roles this week is not.
                record_fetch_success(conn, company_id, len(storable))
                # scan_marker == 'rescan' asks for a silent re-scan: used when a collector fix
                # makes a board return more of its (already open) roles than before.
                backfill = company["full_ingest_at"] is None or company.get("scan_marker") == "rescan"
                new_ids = upsert_postings(conn, company_id, storable, backfill=backfill)

                for posting in storable:
                    posting_id = new_ids.get(str(posting["ats_posting_id"]))
                    if posting_id is None:
                        continue
                    if backfill:
                        # First scan of this company: filling the table, not news. Without
                        # this, a newly added company would alert you to every role it
                        # already had open.
                        continue
                    fan_out(conn, company, posting, posting_id)
                mark_stale_postings_closed(conn, company_id, [str(p["ats_posting_id"]) for p in storable])
                if backfill:
                    mark_full_ingest_done(conn, company_id)
                if company.get("scan_marker") == "rescan":
                    set_scan_markers(conn, {company_id: None})
                describe_later.append((company, storable))
            else:
                # An anomalous empty result (nothing came back, or titles are
                # blank - the signature of a schema change) shouldn't mass-close
                # this company's real open postings, so mark_stale_postings_closed
                # is deliberately skipped here.
                is_new_isolation, streak = record_zero_result(conn, company_id)
                if is_new_isolation:
                    print(f"  possible schema issue: 0 postings for {streak} consecutive cycles")
                    health_alerts.append(
                        f"{label} returning 0 results for {streak}+ cycles — "
                        f"may indicate a schema change, needs manual review"
                    )

            conn.commit()
        print(f"core: {len(core)} companies in {time.time() - t_core:.0f}s")
        conn.commit()
        _deliver(new_postings_by_user, health_alerts, web)  # before the slow part, not after it
        if not side:  # one job sends them, or a person could get two
            send_checkins(conn, all_user_profiles, health_alerts, web=web)  # SC-73: at most one a day per person, after 9 AM Central
        for company, roles in describe_later:  # requests, so after the alerts: never delays them
            conn = _describer.store(conn, company, roles)
            conn.commit()
        describe_later.clear()
        if not side:
            conn = _drop_old_descriptions(conn)

        # ---- discovered boards: design roles only, lean DB path ---------------------------
        if tail:
            try:
                conn = _scan_tail(conn, tail, health_alerts, fan_out)
            except Exception as e:  # noqa: BLE001
                # Never let the discovered-board scan take down the run: the core results are
                # already saved and delivered. Report it and carry on with a usable connection.
                print(f"discovered-board scan failed: {type(e).__name__}: {e}")
                health_alerts.append(f"Discovered-board scan failed this run: {type(e).__name__}: {e}")
                try:
                    conn.rollback()
                except Exception:  # noqa: BLE001
                    pass
                conn = ensure_conn(conn)

        try:
            for ats, minutes in settle_cooloffs(conn, cooloffs, health_alerts).items():
                print(f"{ats} refused {RATE_LIMIT_TRIP}+ requests this run: paused for {minutes} min")
            conn.commit()
        except Exception as e:  # noqa: BLE001
            print(f"saving the cool-off failed: {type(e).__name__}: {e}")
            try:
                conn.rollback()
            except Exception:  # noqa: BLE001
                pass
            conn = ensure_conn(conn)

        _report_descriptions(_describer, health_alerts)
        conn.commit()
        conn = _save_request_counts(conn, run_id, paused)
        counts_saved = True
        finish_scheduler_run(conn, run_id)
        conn.commit()
    except BaseException:
        if run_id is not None and not counts_saved:  # a crashed run's numbers matter most: one try to keep them
            try:
                conn.rollback()
                conn = _save_request_counts(ensure_conn(conn), run_id, paused)
            except Exception:  # noqa: BLE001
                pass
        web.finish(health_alerts)  # emails already owed for alerts marked as sent
        raise
    finally:
        _describer = None
        conn.close()

    _deliver(new_postings_by_user, health_alerts, web)  # alerts found by the discovered-board scan
    web.finish(health_alerts)


def _drop_old_descriptions(conn):
    """Hourly: forget the text of roles that closed a while ago. Never takes the run down."""
    if _tail_slot() % 4 != 0:
        return conn
    try:
        n = clear_closed_descriptions(conn)
        conn.commit()
        if n:
            print(f"cleared the description of {n} long-closed role(s)")
    except Exception as e:  # noqa: BLE001
        print(f"clearing old descriptions failed: {type(e).__name__}: {e}")
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001
            pass
        conn = ensure_conn(conn)
    return conn


def _report_descriptions(step, health_alerts):
    if step is None:
        return
    print(step.summary())
    if step.broken:
        health_alerts.append(f"The description step was switched off for this run (roles are unaffected): {step.broken}")
    if step.wide_broken:
        health_alerts.append(f"Storing wanted non-design roles was switched off for this run (roles are unaffected): {step.wide_broken}")
    blocked = step.budget.blocked()
    if blocked and _tail_slot() % 4 == 0:  # remind hourly, not every run, while a block lasts
        names = ", ".join(a.capitalize() for a in blocked)
        health_alerts.append(f"{names} is rate-limiting description requests. Those roles wait for the next run; "
                             f"no action needed unless this lasts a day.")


def _write_workday(conn, company, result, first, wide_done, fan_out, step):
    """SC-112: save one Workday read. It is only the first page of two searches, so nothing is closed for being missing
    from it: a role goes once no read has returned it for WORKDAY_CLOSE_DAYS. Only a role posted in the last few days
    alerts; older ones are filled in under their posting date, and a board's first such read alerts nobody."""
    cid = company["id"]
    roles = result["design"] + (result.get("other", []) if wide_done is not None else [])
    recent = [] if first else [p for p in roles if workday.recently_posted(p)]
    recent_ids = {p["ats_posting_id"] for p in recent}
    older = [p for p in roles if p["ats_posting_id"] not in recent_ids]
    new_ids = upsert_postings(conn, cid, recent) if recent else {}
    if older:
        upsert_postings(conn, cid, older, backfill=True)
    for posting in recent:
        posting_id = new_ids.get(str(posting["ats_posting_id"]))
        if posting_id is not None:
            fan_out(conn, company, posting, posting_id)
    keep_seen_postings_open(conn, cid, [str(p["ats_posting_id"]) for p in roles], WORKDAY_CLOSE_DAYS, start_clock=first)
    if step is not None and roles:
        conn = step.store(conn, company, roles)
    return conn


def _scan_tail(conn, tail, health_alerts, fan_out):
    """Scan this run's discovered boards. Only design roles are stored. The common case - a
    board with no design roles that never had any - costs no database work at all; health
    bookkeeping is batched. A zero-result board is simply skipped (never isolated or mass-closed):
    there are thousands of these and nobody could clear isolations by hand.

    Works in small batches: fetch a batch (the database connection sits idle meanwhile), reconnect
    if the server dropped it, write, then save progress - so a long run never holds a long idle
    connection or loses what it already did. Returns the connection to use afterwards."""
    t0 = time.time()
    blocked = {}  # ats -> boards left unrequested because it was rate-limiting us
    stored = get_open_posting_hashes(conn, [c["id"] for c in tail])
    step = _describer
    described = step.described_ids(conn, [c["id"] for c in tail]) if step is not None else {}
    wide_done = step.wide_scanned_ids(conn, [c["id"] for c in tail]) if step is not None else None
    if step is not None and wide_done is not None:
        step.wide_pending = {c["id"] for c in tail if c["id"] not in wide_done}
    stats = {"scanned": 0, "design_boards": 0, "writes": 0, "unchanged": 0, "empty": 0, "skipped_budget": 0,
             "ok": 0, "failed": 0, "first_scans": 0}
    acc = {"ok": [], "failed": [], "first": [], "empty": [], "markers": {}, "wide": []}

    def flush(conn):
        record_tail_scan_results(conn, acc["ok"], acc["failed"], acc["first"], acc["empty"])
        mark_wide_scanned(conn, acc["wide"], step.settings_loaded_at if step is not None else None)
        set_scan_markers(conn, acc["markers"])
        conn.commit()
        stats["ok"] += len(acc["ok"]); stats["failed"] += len(acc["failed"]); stats["first_scans"] += len(acc["first"])
        for k in ("ok", "failed", "first", "empty"):
            acc[k] = []
        acc["markers"] = {}
        acc["wide"] = []

    size = SIDE_JOB_CHUNK if _side_job() else TAIL_CHUNK
    with ThreadPoolExecutor(max_workers=TAIL_WORKERS) as pool:
        for start in range(0, len(tail), size):
            if time.time() - t0 > TAIL_TIME_BUDGET_SECONDS:
                stats["skipped_budget"] = len(tail) - start  # next run picks these up
                break
            chunk = tail[start:start + size]
            conn.commit()  # nothing pending while we wait on the network
            results = list(pool.map(_fetch_tail, chunk))
            conn = ensure_conn(conn)
            for company, (result, error) in zip(chunk, results):
                cid = company["id"]
                if isinstance(error, AtsBlocked):
                    # Not requested, so neither a success nor a failure: leave its health alone
                    # and its place at the front of the queue.
                    blocked[company["ats_type"]] = blocked.get(company["ats_type"], 0) + 1
                    continue
                stats["scanned"] += 1
                workday_board = company["ats_type"] == "workday"
                if error is not None and workday_board and _is_rate_limit(error):
                    continue  # refused, not broken: no failure counted, and still first in line
                if error is not None:
                    acc["failed"].append(cid)
                    continue
                if workday_board:  # SC-112: an empty answer is an answer too
                    first = not str(company.get("scan_marker") or "").startswith(WORKDAY_MARKER)
                    first = first or company["full_ingest_at"] is None
                    conn = _write_workday(conn, company, result, first, wide_done, fan_out, step)
                    stats["design_boards"] += 1 if result["design"] else 0
                    stats["writes"] += 1
                    acc["ok"].append(cid)
                    acc["markers"][cid] = WORKDAY_MARKER
                    if company["full_ingest_at"] is None:
                        acc["first"].append(cid)
                    if wide_done is not None and cid not in wide_done:
                        acc["wide"].append(cid)
                    continue
                if not result["alive"]:
                    stats["empty"] += 1  # nothing came back: change nothing, close nothing
                    acc["empty"].append(cid)
                    continue
                acc["ok"].append(cid)
                if result.get("unchanged"):
                    stats["unchanged"] += 1  # the change marker didn't move: no scan, no DB work
                    continue
                if result.get("marker") is not None:
                    acc["markers"][cid] = result["marker"]
                backfill = company["full_ingest_at"] is None
                design = result["design"]
                # SC-51 slice 2b: non-design roles that pass someone's gate. The board's first wide
                # scan stores them silently (they were already open, so not news); after that a new one alerts.
                other = result.get("other", []) if wide_done is not None else []
                first_wide = wide_done is not None and cid not in wide_done
                roles = design + other
                stored_for = stored.get(cid, {})
                if roles or stored_for:
                    stats["design_boards"] += 1 if design else 0
                    # Same roles, same content as last time: no database work at all.
                    if not backfill and {str(p["ats_posting_id"]): content_hash(p) for p in roles} == stored_for:
                        stats["unchanged"] += 1
                        if step is not None and step.lacking(roles, described.get(cid, ())):
                            conn = step.store(conn, company, roles)  # roles already stored, now wanted
                    else:
                        new_ids = upsert_postings(conn, cid, design, backfill=backfill) if design else {}
                        new_other = upsert_postings(conn, cid, other, backfill=backfill or first_wide) if other else {}
                        for posting in design:
                            posting_id = new_ids.get(str(posting["ats_posting_id"]))
                            if posting_id is not None and not backfill:
                                fan_out(conn, company, posting, posting_id)
                        for posting in other:
                            posting_id = new_other.get(str(posting["ats_posting_id"]))
                            if posting_id is not None and not (backfill or first_wide):
                                fan_out(conn, company, posting, posting_id)
                        if wide_done is not None or step is None:
                            # (When slice 2b is switched off for the run, stored non-design roles aren't in
                            # `roles`, so closing "everything not seen" would wrongly close them.)
                            mark_stale_postings_closed(conn, cid, [str(p["ats_posting_id"]) for p in roles])
                        stats["writes"] += 1
                        if step is not None:
                            conn = step.store(conn, company, roles)
                if backfill:
                    acc["first"].append(cid)
                if first_wide:
                    acc["wide"].append(cid)
            flush(conn)  # progress is saved after every batch
    promoted = promote_hot_boards(conn)
    conn.commit()
    print(
        f"discovered boards: scanned {stats['scanned']} in {time.time() - t0:.0f}s | "
        f"{stats['ok']} ok, {stats['failed']} failed, {stats['empty']} empty | "
        f"{stats['design_boards']} with design roles, {stats['unchanged']} unchanged (no DB work), {stats['writes']} wrote | "
        f"{stats['first_scans']} first scans | {promoted} promoted to hot"
        + (f" | {stats['skipped_budget']} skipped (time budget)" if stats["skipped_budget"] else "")
    )
    for ats, n in blocked.items():
        print(f"{ats} is rate-limiting us: {n} board(s) not requested this run")
        # No alert here: settle_cooloffs tells (once a day at most) when it is worth a buzz.
    if stats["failed"] >= TAIL_FAILURE_ALERT_MIN and stats["failed"] > TAIL_FAILURE_ALERT_RATIO * max(stats["scanned"], 1):
        health_alerts.append(
            f"{stats['failed']} of {stats['scanned']} discovered job boards failed this run "
            f"(more than {TAIL_FAILURE_ALERT_RATIO:.0%}) - an ATS may be down or blocking us."
        )
    return conn


if __name__ == "__main__":
    run()
