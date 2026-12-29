import os
import sys
from datetime import datetime, timedelta, timezone
from functools import wraps
from urllib.parse import urlsplit

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from flask import Flask, g, jsonify, redirect, render_template, request, send_from_directory, session, url_for
from werkzeug.exceptions import NotFound

import config
from dashboard.auth import (
    create_magic_link,
    get_user_by_email,
    send_magic_link_email,
    too_many_recent_links,
    verify_magic_link,
)
from dashboard.elevate import (
    applications_line, group_applications, group_by_day, monogram, rows_by_day, scout_line, short_time, tint,
)
from dashboard.fit import apply_fit, close_phrase
from dashboard.filters import WORK_TYPES, location_line, work_type
from dashboard.pay_line import pay_line
from db.db import (
    SESSION_TTL_DAYS,
    create_session,
    delete_all_push_subscriptions,
    delete_session,
    get_conn,
    get_user_email,
    revoke_user_sessions,
    applied_tailorings,
    get_applications,
    get_applied_among,
    keep_tailoring_with_application,
    tailored_among,
    get_hidden,
    get_hidden_among,
    get_open_postings,
    get_posting_url,
    get_postings_by_ids,
    get_return_events,
    get_user_keywords,
    get_user_profile,
    get_user_work_types,
    get_session_user,
    get_alert_target,
    get_user_role_categories,
    get_user_skill_cutoff,
    is_onboarded,
    is_owner,
    log_event,
    log_visit,
    set_applied,
    set_hidden,
    set_user_work_types,
)
from dashboard.profile import ask_for_catch_up
from dashboard.requirements import queue as queue_reads
from dashboard.return_ask import choose_asks
from dashboard.skill_filter import apply_skill_cutoff
from checkins import question as checkin_question
from dashboard.alerts import register_alerts
from dashboard.admin import is_admin_path, register as register_admin
from dashboard.applications import register as register_applications
from dashboard.prep import register as register_prep
from dashboard.profile import register as register_profile_screens
from dashboard.resume import register as register_resume
from dashboard.waitlist import register as register_waitlist
from role_categories import (
    matches_city,
    matches_profile,
    matches_profile_titles,
    work_types_widened,
)

app = Flask(__name__)
# Falls back to a fixed dev value locally; set a real SECRET_KEY once this is
# deployed off localhost (Story 2) so session cookies can't be forged.
app.secret_key = os.environ.get("SECRET_KEY", "dev-only-not-for-production")
app.permanent_session_lifetime = timedelta(days=90)  # only carries the remote-US filter now

# Login lives in a server-side session (user_sessions), not the Flask cookie.
# Secure only on Render: plain http://localhost would drop a Secure cookie.
IS_PROD = bool(os.environ.get("RENDER"))
SESSION_COOKIE = "scout_session"
LAST_EMAIL_COOKIE = "scout_last_email"
COOKIE_OPTS = {"httponly": True, "secure": IS_PROD, "samesite": "Lax"}
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SECURE=IS_PROD, SESSION_COOKIE_SAMESITE="Lax")


def set_session_cookie(response, token):
    response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_TTL_DAYS * 86400, **COOKIE_OPTS)
    return response

# "Posted" filter on the dashboard: key -> (menu label, pill value, window). Keyed
# on first_seen_at (when Scout found it - what each row shows as "Discovered").
# 24h is the default so the list opens on what's new.
RANGES = {
    "24h": ("24 hours", "within 24 hours", timedelta(hours=24)),
    "week": ("Last week", "within a week", timedelta(days=7)),
    "month": ("Last month", "within a month", timedelta(days=30)),
    "all": ("All time", "any time", None),
}
DEFAULT_RANGE = "week"
# What a signed-in session starts on until the person changes it (changes are remembered per
# session). Remote = remote AND in the US, as inferred by dashboard.filters.work_type.
DEFAULT_WORK_TYPES = ["remote"]
# Role categories pre-checked the first time someone onboards, so the screen starts with
# something selected; they can change it.
DEFAULT_ONBOARDING_CATEGORIES = {"product_design"}

# The dashboard renders this many roles, then offers "show more" - the table holds
# every role at every tracked company, so an unbounded list is thousands of rows.
PAGE_SIZE = 50
MAX_SHOWN = 1000

# SC-59: why someone hid a job, in the words the Hidden list shows (the reason itself is saved, never acted on silently).
HIDE_REASON_LABELS = {
    "role": "Not my kind of role", "junior": "Too junior", "senior": "Too senior", "location": "Location or remote setup",
    "pay": "Pay", "company": "Not interested in this company", "other": "Other",
}

FIELD_GUIDE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "field-guide")


@app.route("/field-guide/<any(dist, css, js, fonts):folder>/<path:filename>")
def field_guide_static(folder, filename):
    """Serve the Field Guide design system (tokens, component CSS, fonts, small scripts) to templates."""
    return send_from_directory(os.path.join(FIELD_GUIDE_DIR, folder), filename)


def _field_guide_tokens():
    """Flattened Field Guide tokens for the gallery, read from tokens/*.json via
    field-guide/build.py so swatches and the type scale can't drift from the
    source. Returns {group: [(dotted.path, css var name, resolved value, description)]}."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("fg_build", os.path.join(FIELD_GUIDE_DIR, "build.py"))
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    tokens = build.flatten(build.load_tokens())
    raw = build.load_tokens()

    def describe(path):
        node = raw
        for part in path.split("."):
            node = node.get(part, {})
        return node.get("$description", "") if isinstance(node, dict) else ""

    groups = {}
    for path, (value, token_type, ext) in tokens.items():
        group = path.rsplit(".", 1)[0]
        css = build.to_css(build.resolve(value, tokens), token_type, ext)
        groups.setdefault(group, []).append((path, build.css_name(path), css, describe(path)))
    return groups


@app.errorhandler(405)
def method_not_allowed(_error):
    """A POST-only URL requested as a plain page load. The usual cause is Render's
    wake-up page replaying an interrupted form submit as a GET. Send people to
    the dashboard (or sign-in) instead of a bare error page. The owner's page is
    the exception: there it is the same "not found" as a made-up address (SC-87)."""
    if is_admin_path(request.path):
        return NotFound().get_response()
    return redirect(url_for("index"))


def require_login(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        token = request.cookies.get(SESSION_COOKIE)
        user_id = None
        g.renewed_session = False
        if token:
            conn = get_conn()
            try:
                user_id, g.renewed_session = get_session_user(conn, token)
                conn.commit()
            finally:
                conn.close()
        if not user_id:
            return redirect(url_for("login"))
        g.user_id = user_id
        return view(*args, **kwargs)

    return wrapped


register_profile_screens(app, require_login)
register_resume(app, require_login)
register_waitlist(app)
register_prep(app, require_login)
register_applications(app, require_login)
register_alerts(app, require_login)
register_admin(app, SESSION_COOKIE, lambda token: sign_in_link(token), IS_PROD)   # sign_in_link is defined below


def humanize_posted_at(dt):
    if dt is None:
        return ""
    seconds = (datetime.now(timezone.utc) - dt).total_seconds()
    if seconds < 3600:
        minutes = max(int(seconds // 60), 1)
        return f"{minutes} minute{'s' if minutes != 1 else ''} ago"
    if seconds < 86400:
        hours = int(seconds // 3600)
        return f"{hours} hour{'s' if hours != 1 else ''} ago"
    if seconds < 7 * 86400:
        days = int(seconds // 86400)
        return f"{days} day{'s' if days != 1 else ''} ago"
    return dt.strftime("%b %-d, %Y")


app.jinja_env.filters["humanize"] = humanize_posted_at


def prepare_applications(applications, saved_files):
    """Give each application what its row shows (place, pay, monogram, the tailored files, its status) and group them
    (SC-73): [(group label, count, rows)]. Used by the Applications tab and by /applications/list, which the page asks for
    after a stage changes so the row can move to its new group."""
    now = datetime.now(timezone.utc)
    for a in applications:
        a["files"] = saved_files.get(a["id"])
        a["applied_ago"] = humanize_posted_at(a["applied_at"])
        a["place"] = location_line(a["location"], a["remote_type"])
        a["activity_at"] = a.get("stage_changed_at") or a["applied_at"]
        a["mono"], a["tint"] = monogram(a["company_name"]), tint(a["company_name"])
        a["pay"] = pay_line(a)
        a["ask"] = checkin_question(a, now)   # SC-73: what the row asks (heard, say, close) or None
    return group_applications(applications)


@app.before_request
def move_to_the_new_address():
    """SC-77: send the old address on to the new one, keeping the path and query, so alerts already on phones keep
    working. Only that one host is matched, so nothing else can loop. POSTs are left alone: a redirect to another host
    would break the sign-in form and can turn a POST into a GET. 302, not 301, because browsers remember a 301."""
    if request.method not in ("GET", "HEAD") or request.host != config.OLD_HOST:
        return None
    if urlsplit(config.BASE_URL).netloc == config.OLD_HOST:   # DASHBOARD_URL set back to the old address: redirect off
        return None
    return redirect(config.BASE_URL + (request.full_path if request.query_string else request.path), code=302)


@app.after_request
def slide_session_cookie(response):
    # Re-send the cookie whenever the server-side expiry slid, so the
    # browser's max-age slides with it.
    if g.get("renewed_session"):
        set_session_cookie(response, request.cookies[SESSION_COOKIE])
    return response


def sign_in_link(token):
    """The link in the sign-in email. Live, it uses Scout's configured address whatever address the request came in on
    (SC-77). A local run with no DASHBOARD_URL links back to itself, so it never emails a link to the live site."""
    if IS_PROD or os.environ.get("DASHBOARD_URL"):
        return config.BASE_URL + url_for("verify", token=token)
    return url_for("verify", token=token, _external=True)


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "GET":
        return render_template("login.html", sent=False, error=None, last_email=request.cookies.get(LAST_EMAIL_COOKIE, ""))

    email = request.form.get("email", "").strip().lower()
    conn = get_conn()
    try:
        user = get_user_by_email(conn, email)
        if user and too_many_recent_links(conn, user["id"]):
            # Rate-limited: send nothing, but respond identically so the
            # limit doesn't reveal that the address is registered. Links
            # already sent stay valid for their 15 minutes.
            print(f"[rate-limit] sign-in emails for user {user['id']} capped")
        elif user:
            token = create_magic_link(conn, user["id"])
            conn.commit()
            link_url = sign_in_link(token)
            try:
                send_magic_link_email(email, link_url)
            except Exception as e:
                # SC-79: a refused send (a wrong or unverified sender, Resend down) must answer like any other
                # request. An error page would stop only registered addresses, which says who is registered (SC-33).
                # Only the kind of failure is logged: never the address or the link.
                status = getattr(getattr(e, "response", None), "status_code", None)
                print(f"[sign-in email] send failed for user {user['id']}: {type(e).__name__}"
                      + (f" (HTTP {status})" if status else ""))
        # Same response whether or not the email is registered - don't leak
        # which emails exist. This is a hand-invited beta list, not
        # self-serve signup: an unrecognized email just doesn't get a link.
    finally:
        conn.close()
    response = app.make_response(render_template("login.html", sent=True, error=None, last_email=email))
    if email:
        # Remember what they typed on this device so next time it's pre-filled.
        response.set_cookie(LAST_EMAIL_COOKIE, email, max_age=365 * 86400, **COOKIE_OPTS)
    return response


@app.route("/verify")
def verify():
    token = request.args.get("token", "")
    conn = get_conn()
    try:
        user_id = verify_magic_link(conn, token)
        conn.commit()
    finally:
        conn.close()

    if not user_id:
        return render_template("login.html", sent=False, error="That link is invalid, expired, or already used.", last_email=request.cookies.get(LAST_EMAIL_COOKIE, ""))

    conn = get_conn()
    try:
        token = create_session(conn, user_id)
        log_event(conn, user_id, "sign_in")
        conn.commit()
    finally:
        conn.close()
    session.clear()
    return set_session_cookie(app.make_response(redirect(url_for("index"))), token)


@app.route("/logout", methods=["POST"])
def logout():
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        conn = get_conn()
        try:
            delete_session(conn, token)
            conn.commit()
        finally:
            conn.close()
    session.clear()
    response = redirect(url_for("login"))
    response.delete_cookie(SESSION_COOKIE)
    return response


@app.route("/logout/everywhere", methods=["POST"])
@require_login
def logout_everywhere():
    """SC-91: end every session this person has, on every device. Takes nothing from the form: only their own."""
    conn = get_conn()
    try:
        revoke_user_sessions(conn, g.user_id)
        delete_all_push_subscriptions(conn, g.user_id)
        conn.commit()
    finally:
        conn.close()
    session.clear()
    response = redirect(url_for("login"))
    response.delete_cookie(SESSION_COOKIE)
    return response


@app.route("/")
@require_login
def index():
    user_id = g.user_id

    # The filter controls submit as plain GETs (/?range=week, /?work_set=1&work=remote).
    # A GET can be safely replayed - e.g. by Render's wake-up page, which reloads the
    # URL once a sleeping free-tier service is up. A POST-only filter lands on a 405.
    # work_set marks a Work type submit, since unchecking every box sends no "work".
    # remote_us_only is the old toggle's parameter, still honored for saved links.
    if {"range", "work_set", "remote_us_only"} & request.args.keys():
        session.permanent = True
        if request.args.get("range") in RANGES:
            session["posted_range"] = request.args["range"]
        chosen = None
        if "work_set" in request.args:
            chosen = [w for w in WORK_TYPES if w in request.args.getlist("work")]
        elif "remote_us_only" in request.args:
            chosen = ["remote"] if request.args["remote_us_only"] == "true" else []
        if chosen is not None:
            session["work_types"] = chosen
            # Saved on the person, not just the session: alerts are decided by the collector,
            # which can't see a cookie, and should follow the same Work type as the dashboard.
            conn = get_conn()
            try:
                before = get_user_work_types(conn, user_id)
                set_user_work_types(conn, user_id, chosen)
                conn.commit()
                if work_types_widened(before, chosen):
                    ask_for_catch_up(conn)  # roles the old choice kept out are picked up quietly (SC-51)
            finally:
                conn.close()
        return redirect(url_for("index"))

    view = request.args.get("view")
    if view not in ("hidden", "viewed") or request.args.get("tab") == "applications":
        view = "open"
    posted_range = session.get("posted_range", DEFAULT_RANGE)
    if posted_range not in RANGES:
        posted_range = DEFAULT_RANGE
    window = RANGES[posted_range][2]
    cutoff = datetime.now(timezone.utc) - window if window is not None else None

    conn = get_conn()
    try:
        if not is_onboarded(conn, user_id):
            return redirect(url_for("start"))
        log_visit(conn, user_id)
        conn.commit()
        role_categories = get_user_role_categories(conn, user_id)
        keywords = get_user_keywords(conn, user_id)
        profile = get_user_profile(conn, user_id)  # SC-46; None = still on categories and keywords
        if profile is not None:
            keywords = profile["titles"]  # the SQL pre-filter admits non-design roles by these
        saved_work_types = get_user_work_types(conn, user_id)
        if saved_work_types is None and ("work_types" in session or "remote_us_only" in session):
            # A choice made before it was stored on the person: save it, so alerts match it too.
            saved_work_types = selected_work_types(None)
            set_user_work_types(conn, user_id, saved_work_types)
            conn.commit()
        postings = get_open_postings(conn, user_id, since=cutoff, keywords=keywords)
        opens, dismissals = get_return_events(conn, user_id)  # SC-63: what they opened, and what they said "Not yet" to
        viewed = get_postings_by_ids(conn, user_id, list(opens)) if view == "viewed" else []   # the Viewed list
        applications = get_applications(conn, user_id)
        saved_files = applied_tailorings(conn, user_id)   # SC-72: the tailored files that went with each application
        hidden = get_hidden(conn, user_id)  # SC-59: the jobs they hid (still open), newest first
        email = get_user_email(conn, user_id)   # SC-91: shown in Settings
        owner = is_owner(conn, user_id)   # SC-87: the People link; last, since a missing column rolls the connection back
    finally:
        conn.close()

    work_types = selected_work_types(saved_work_types)
    if work_types and len(work_types) < len(WORK_TYPES):  # none or all checked = Any
        postings = [p for p in postings if work_type(p["location"], p["remote_type"]) in work_types]
    if profile is not None:
        postings = [
            p for p in postings
            if matches_profile_titles(p["title"], profile["titles"], profile["level"], profile["one_level_up"])
            and matches_city(work_type(p["location"], p["remote_type"]), p["location"], profile["city"])
        ]
    else:
        postings = [
            p for p in postings
            if matches_profile(p["title"], p["is_design"], role_categories, keywords)
        ]

    # SC-51 slice 4: with a minimum number of skills set, roles whose text mentions fewer are not shown (roles
    # with no stored text always are). Nothing is looked up for anyone without a minimum.
    skills_all = request.args.get("skills") == "all"
    skills_under = 0
    if profile is not None and profile["skills"]:
        conn = get_conn()
        try:
            cutoff = get_user_skill_cutoff(conn, user_id)
            postings, skills_under = apply_skill_cutoff(conn, postings, profile["skills"], cutoff, show_all=skills_all)
        finally:
            conn.close()

    # SC-63: roles they marked applied are not "open" to them any more; they live in the Applications tab.
    applied_ids = {p["id"] for p in postings if p["applied"]}
    hidden_ids = {h["id"] for h in hidden}
    postings = [p for p in postings if not p["applied"] and p["id"] not in hidden_ids]

    total = len(postings)
    limit = min(max(request.args.get("n", PAGE_SIZE, type=int), PAGE_SIZE), MAX_SHOWN)
    shown = postings[:limit]
    if view == "viewed":
        # The jobs they opened, last opened first, whatever the Posted and Work type filters say: this is the way back
        # to a job they clicked on. Applied and hidden jobs live in their own lists.
        shown = sorted((p for p in viewed if not p["applied"] and p["id"] not in hidden_ids),
                       key=lambda p: opens[p["id"]], reverse=True)[:MAX_SHOWN]

    # SC-70: fit pips for the roles whose requirements are read. Only the roles on this page are queued to be read in the
    # background: a role nobody has looked at is never scored (and never paid for).
    close = 0
    if profile is not None:
        conn = get_conn()
        try:
            close, unread = apply_fit(conn, user_id, profile, shown if view == "viewed" else postings, shown)
        except Exception:  # noqa: BLE001 - the score is a nicety: the page works without it
            app.logger.exception("fit score failed")
            unread = []
        finally:
            conn.close()
        queue_reads(unread)

    # SC-63: jobs they opened say Viewed, and every one of them asks whether they applied until they answer.
    ask_ids = set(choose_asks(opens, dismissals, applied_ids | hidden_ids))
    now = datetime.now(timezone.utc)
    for p in shown:
        p["viewed"] = p["id"] in opens and view != "viewed"   # SC-59: a quiet "Viewed" marker, no date of its own
        p["asking"] = p["id"] in ask_ids
        if view == "viewed":
            p["opened_ago"] = humanize_posted_at(opens[p["id"]])
        p["place"] = location_line(p["location"], p["remote_type"])
        p["when"] = short_time(p["first_seen_at"], now)   # SC-69: "9:40 AM", "Mon", "Oct 14"
    conn = get_conn()
    try:
        tailored_ids = tailored_among(conn, user_id, [p["id"] for p in shown])   # SC-72: a tailored resume is ready
    finally:
        conn.close()
    for p in shown:
        p["tailored"] = p["id"] in tailored_ids
    application_groups = prepare_applications(applications, saved_files)   # SC-73: Waiting to hear, Interviewing, Offer, Closed
    for h in hidden:
        h["hidden_ago"] = humanize_posted_at(h["hidden_at"])
        h["place"] = location_line(h["location"], h["remote_type"])
        h["reason_label"] = HIDE_REASON_LABELS.get(h["hidden_reason"], "")
    for rows in (shown, hidden):    # SC-69: the company monogram, the same tint every time for a company
        for r in rows:
            r["mono"], r["tint"] = monogram(r["company_name"]), tint(r["company_name"])
            r["pay"] = pay_line(r)                # SC-71: the pay range, or "" (a blank line) when none was found

    # SC-69: the day groups (counts are true, over every matching job, not just the page shown) and Scout's line
    day_counts = group_by_day(postings, now)
    day_groups = rows_by_day(shown, day_counts, now)
    caught_up = total == 0 and posted_range == "all" and work_type_label(work_types) == "Any"
    voice = scout_line(day_counts.get("Today", 0), total, caught_up, close_phrase(close))
    if request.args.get("tab") == "applications":
        voice = applications_line(application_groups)

    return render_template(
        "index.html",
        owner=owner,
        email=email,
        tab="applications" if request.args.get("tab") == "applications" else "open",
        postings=shown,
        applications=applications,
        application_groups=application_groups,
        hidden=hidden,
        day_groups=day_groups,
        voice=voice,
        caught_up=caught_up,
        view=view,
        total=total,
        next_n=limit + PAGE_SIZE if total > limit and limit < MAX_SHOWN else None,
        page_size=PAGE_SIZE,
        work_types=work_types,
        work_label=work_type_label(work_types),
        work_type_options=WORK_TYPES,
        ranges=RANGES,
        posted_range=posted_range,
        skills_under=skills_under,
        skills_all=skills_all,
        shown_count=len(shown),
    )


def selected_work_types(saved):
    """Checked Work type options, in display order. `saved` is what's stored on the person
    (None = never chosen). Sessions from before it was stored fall back to the cookie, and the
    old remote_us_only flag maps to Remote; nothing at all means the default (Remote)."""
    if saved is not None:
        return [w for w in WORK_TYPES if w in saved]
    if "work_types" in session:
        return [w for w in WORK_TYPES if w in session["work_types"]]
    if "remote_us_only" in session:  # an explicit choice made with the old toggle
        return ["remote"] if session["remote_us_only"] else []
    return list(DEFAULT_WORK_TYPES)


def work_type_label(work_types):
    """Pill text for the Work type filter: "Any" when none or all are checked,
    otherwise the checked options' labels ("Remote, Hybrid")."""
    if not work_types or len(work_types) == len(WORK_TYPES):
        return "Any"
    return ", ".join(WORK_TYPES[w] for w in work_types)


@app.route("/field-guide")
@require_login
def field_guide_gallery():
    """The component gallery: every Field Guide token and component, rendered
    live from the shared CSS and macros. The catalog of approved controls."""
    return render_template("field_guide.html", tokens=_field_guide_tokens())


@app.route("/onboarding")
@require_login
def onboarding():
    """Role picking moved to the profile screen (SC-46); old links and bookmarks still land there."""
    return redirect(url_for("profile"))


@app.route("/toggle_remote_us", methods=["POST"])
@require_login
def toggle_remote_us():
    session.permanent = True
    session["work_types"] = ["remote"] if request.form.get("remote_us_only") == "true" else []
    return redirect(url_for("index"))


@app.route("/set_range", methods=["POST"])
@require_login
def set_range():
    choice = request.form.get("range", DEFAULT_RANGE)
    session.permanent = True
    session["posted_range"] = choice if choice in RANGES else DEFAULT_RANGE
    return redirect(url_for("index"))


@app.route("/return.json")
@require_login
def return_state():
    """What a dashboard that has just come back into view should show (SC-63): which jobs were opened, and which
    ones to ask about. The page asks for this when its tab regains focus, so the question appears without a reload."""
    conn = get_conn()
    try:
        opens, dismissals = get_return_events(conn, g.user_id)
        applied = get_applied_among(conn, g.user_id, list(opens)) | get_hidden_among(conn, g.user_id, list(opens))
    finally:
        conn.close()
    asks = choose_asks(opens, dismissals, applied)
    body = {
        "asks": [{"id": pid} for pid in asks],
        "viewed": {str(pid): humanize_posted_at(when) for pid, when in opens.items() if pid not in applied},
    }
    response = jsonify(body)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.route("/ask/dismiss/<int:posting_id>", methods=["POST"])
@require_login
def dismiss_ask(posting_id):
    """"Not yet": the question about this job is not asked again unless they open it again."""
    conn = get_conn()
    try:
        if get_posting_url(conn, posting_id):
            log_event(conn, g.user_id, "ask_dismissed", posting_id)
            conn.commit()
    finally:
        conn.close()
    if request.headers.get("X-Requested-With") == "fetch":
        return "", 204
    return redirect(url_for("index", _anchor=f"posting-{posting_id}"))


@app.route("/applications/list")
@require_login
def applications_list():
    """The grouped Applications list on its own (SC-73): the page swaps it in after a stage changes. The line above the
    board comes with it (data-voice-text)."""
    conn = get_conn()
    try:
        applications = get_applications(conn, g.user_id)
        saved_files = applied_tailorings(conn, g.user_id)
    finally:
        conn.close()
    groups = prepare_applications(applications, saved_files)
    response = app.make_response(render_template("_applications_list.html", application_groups=groups, voice=applications_line(groups)))
    response.headers["Cache-Control"] = "no-store"
    return response


@app.route("/set_applied/<int:posting_id>", methods=["POST"])
@require_login
def set_applied_route(posting_id):
    applied = request.form.get("applied") == "true"
    conn = get_conn()
    try:
        set_applied(conn, posting_id, applied, g.user_id)
        keep_tailoring_with_application(conn, g.user_id, posting_id, applied)   # SC-72: Yes saves the tailored files with it
        if applied:
            log_event(conn, g.user_id, "applied", posting_id)
        conn.commit()
    finally:
        conn.close()
    if request.headers.get("X-Requested-With") == "fetch":
        return "", 204
    return redirect(url_for("index", tab="applications") if applied else url_for("index"))


@app.route("/hide/<int:posting_id>", methods=["POST"])
@require_login
def hide_route(posting_id):
    """Hide a job from Open roles (SC-59). The reason is optional: one of the known reasons, or nothing (Skip)."""
    reason = request.form.get("reason") or None
    conn = get_conn()
    try:
        if get_posting_url(conn, posting_id):
            set_hidden(conn, posting_id, g.user_id, True, reason)
            if request.form.get("again") != "1":  # putting it back after an Undo is not a new hide
                log_event(conn, g.user_id, "hidden", posting_id)
            conn.commit()
    finally:
        conn.close()
    if request.headers.get("X-Requested-With") == "fetch":
        return "", 204
    return redirect(url_for("index"))


@app.route("/unhide/<int:posting_id>", methods=["POST"])
@require_login
def unhide_route(posting_id):
    """Put a hidden job back in Open roles."""
    conn = get_conn()
    try:
        set_hidden(conn, posting_id, g.user_id, False)
        conn.commit()
    finally:
        conn.close()
    if request.headers.get("X-Requested-With") == "fetch":
        return "", 204
    return redirect(url_for("index", view="hidden"))


@app.route("/open/<int:posting_id>")
@require_login
def open_posting(posting_id):
    """Log that this user opened a posting, then send them on to the ATS page.
    The dashboard's job links go through here so opens can be counted."""
    conn = get_conn()
    try:
        url = get_posting_url(conn, posting_id)
        if url:
            log_event(conn, g.user_id, "opened", posting_id)
            conn.commit()
    finally:
        conn.close()
    return redirect(url) if url else redirect(url_for("index"))


@app.route("/a/<token>/checkin")
def open_from_checkin(token):
    """A tap on a check-in push (SC-73): the same private link as a new-role alert, but it goes to Scout's Applications
    tab (the person answers on the row) and is counted as its own kind of tap, not as a posting opened. `all=1` (the
    grouped push) lands on the tab, not on one row. Unknown token: the dashboard."""
    conn = get_conn()
    try:
        target = get_alert_target(conn, token)
        if target and request.method != "HEAD":
            log_event(conn, target[0], "opened_checkin", target[1])
            conn.commit()
    finally:
        conn.close()
    if not target:
        return redirect(url_for("index"))
    return redirect(url_for("index", tab="applications", _anchor=None if request.args.get("all") else f"posting-{target[1]}"))


@app.route("/a/<token>")
def open_from_alert(token):
    """A tap on a push notification (SC-55). The link is private to one person and one job, so no sign-in is needed
    (a phone often has no session): log that they opened it, then send them on to the job's own page. A link
    preview that only asks for the headers (HEAD) is forwarded without counting. Unknown token: the dashboard.
    `all=1` (one push for several jobs) goes to Open roles, and the tap is counted without naming a job."""
    conn = get_conn()
    try:
        target = get_alert_target(conn, token)
        several = bool(request.args.get("all"))
        if target and request.method != "HEAD":
            user_id, posting_id, _ = target
            log_event(conn, user_id, "opened_alert", None if several else posting_id)
            conn.commit()
        # SC-94: a tap on a web push or an alert email opens the job inside Scout, for its own signed-in person.
        inside = False
        session_token = request.cookies.get(SESSION_COOKIE)
        if target and request.args.get("open") and session_token and not several:
            signed_in, _ = get_session_user(conn, session_token)
            conn.commit()
            inside = signed_in == target[0]
    finally:
        conn.close()
    if several:
        return redirect(url_for("index"))
    if inside:
        return redirect(url_for("index", job=target[1]))
    return redirect(target[2]) if target and target[2] else redirect(url_for("index"))


if __name__ == "__main__":
    app.run(debug=True, port=5050)
