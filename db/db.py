import hashlib
import json
import os
import re
import secrets

import psycopg2
import psycopg2.errors
import psycopg2.extras

from role_categories import skill_phrases, skill_regex

# Health-tracking thresholds (see source_health table).
FAILURE_THRESHOLD = 3  # consecutive transient failures before marking 'degraded'
ZERO_RESULT_THRESHOLD = 3  # consecutive anomalous zero-result cycles before 'isolated'
SESSION_TTL_DAYS = 30  # sliding: renewed on use
SESSION_RENEW_AFTER_SECONDS = 3600  # don't write on every request
EMA_ALPHA = 0.3  # weight given to the newest observation in the rolling baseline


def get_conn():
    return psycopg2.connect(os.environ["DATABASE_URL"])


def ensure_conn(conn):
    """Return `conn` if it still works, else a fresh connection (and close the dead one). A
    connection that sat idle for minutes while the scanner waited on the network can be dropped
    by the server ("SSL connection has been closed unexpectedly") - callers commit before they
    wait so nothing is lost, then call this before touching the database again."""
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1")
        return conn
    except (psycopg2.OperationalError, psycopg2.InterfaceError):
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass
        return get_conn()


def upsert_company(conn, name, ats_type, ats_identifier):
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO companies (name, ats_type, ats_identifier)
            VALUES (%s, %s, %s)
            ON CONFLICT (ats_type, ats_identifier) DO UPDATE SET name = EXCLUDED.name
            RETURNING id
            """,
            (name, ats_type, ats_identifier),
        )
        return cur.fetchone()[0]


PAY_RAW_KEYS = ("compensation", "pay_input_ranges")   # Ashby's and Greenhouse's pay, in the raw posting (SC-71)


def content_hash(posting):
    """Fingerprint of what we store. Unchanged postings (same hash) aren't
    rewritten, so a cycle that finds nothing new does almost no writes."""
    core = [
        posting["title"], posting.get("location"), posting.get("remote_type"),
        # Date only: Workday derives its posted time from relative text ("3 days ago"),
        # so the seconds differ on every fetch and would make every row look changed.
        posting["url"], str(posting.get("ats_posted_at") or "")[:10],
    ]
    if posting.get("is_design"):
        raw = posting.get("raw_json")
        if isinstance(raw, dict):   # the parts that only carry pay are tracked through the pay itself (below), so asking a
            raw = {k: v for k, v in raw.items() if k not in PAY_RAW_KEYS}   # board for pay does not rewrite every posting
        core.append(raw)  # full payload is kept (and so tracked) for design roles only
    if posting.get("pay"):
        core.append(posting["pay"])  # only when there is some: a posting with none keeps the fingerprint it always had
    return hashlib.sha256(json.dumps(core, sort_keys=True, default=str).encode()).hexdigest()


def upsert_postings(conn, company_id, postings, backfill=False):
    """Insert/refresh every posting from one company's fetch in a single batched
    statement. Each posting dict carries is_design (set by the collector).

    Returns {ats_posting_id: postings.id} for the postings that were brand new
    (never seen before).
    Unchanged postings are skipped entirely (see content_hash), so last_seen_at
    only moves when something about the posting changed or it reopened.

    Storage: only design roles keep their full raw payload - for everything else
    the HTML body etc. is dropped ({}), which is most of the bytes.

    backfill=True is the company's first scan: first_seen_at is set from the ATS's own
    posted date (capped at now) instead of now - and treated as ~6 months old when the ATS
    gives no date - so the "discovered within" dashboard filter doesn't present hundreds of
    long-open roles as discovered today.
    """
    by_id = {str(p["ats_posting_id"]): p for p in postings if p.get("ats_posting_id") is not None}
    if not by_id:
        return {}
    rows = []
    for ats_id, p in by_id.items():
        rows.append((
            company_id, ats_id, p["title"], p.get("location"), p.get("remote_type"),
            p["url"], p.get("ats_posted_at"),
            psycopg2.extras.Json((p.get("raw_json") or {}) if p.get("is_design") else {}),
            content_hash(p), bool(p.get("is_design")), backfill, p.get("ats_posted_at"),
            *_pay_columns(p.get("pay")),
        ))
    new_ids = {}
    # A board that cannot always tell the work type (Rippling) keeps the stored one when it gives none.
    remote_type = ("COALESCE(EXCLUDED.remote_type, postings.remote_type)"
                   if any(p.get("keep_remote_type") for p in by_id.values()) else "EXCLUDED.remote_type")
    with conn.cursor() as cur:
        returned = psycopg2.extras.execute_values(
            cur,
            """
            INSERT INTO postings (
                company_id, ats_posting_id, title, location, remote_type, url,
                ats_posted_at, raw_json, content_hash, is_design, first_seen_at, last_seen_at,
                pay_min, pay_max, pay_currency, pay_period, pay_source
            )
            VALUES %s
            ON CONFLICT (company_id, ats_posting_id) DO UPDATE SET
                title = EXCLUDED.title,
                location = EXCLUDED.location,
                remote_type = """ + remote_type + """,
                url = EXCLUDED.url,
                ats_posted_at = EXCLUDED.ats_posted_at,
                raw_json = EXCLUDED.raw_json,
                content_hash = EXCLUDED.content_hash,
                is_design = EXCLUDED.is_design,
                last_seen_at = now(),
                status = 'open',
                -- pay the board gave replaces what was stored; no pay from the board keeps what was read from the text
                pay_min = CASE WHEN EXCLUDED.pay_source IS NOT NULL THEN EXCLUDED.pay_min ELSE postings.pay_min END,
                pay_max = CASE WHEN EXCLUDED.pay_source IS NOT NULL THEN EXCLUDED.pay_max ELSE postings.pay_max END,
                pay_currency = CASE WHEN EXCLUDED.pay_source IS NOT NULL THEN EXCLUDED.pay_currency ELSE postings.pay_currency END,
                pay_period = CASE WHEN EXCLUDED.pay_source IS NOT NULL THEN EXCLUDED.pay_period ELSE postings.pay_period END,
                pay_source = CASE WHEN EXCLUDED.pay_source IS NOT NULL THEN EXCLUDED.pay_source ELSE postings.pay_source END
            WHERE postings.content_hash IS DISTINCT FROM EXCLUDED.content_hash
               OR postings.status <> 'open'
            RETURNING id, ats_posting_id, (xmax = 0) AS is_new
            """,
            rows,
            template="""(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                CASE WHEN %s THEN LEAST(COALESCE(%s::timestamptz, now() - interval '180 days'), now()) ELSE now() END,
                now(), %s, %s, %s, %s, %s)""",
            page_size=500,
            fetch=True,
        )
        for posting_id, ats_id, is_new in returned:
            if is_new:
                new_ids[ats_id] = posting_id
    return new_ids


def _pay_columns(pay):
    """(min, max, currency, period, source) for the postings columns; all None when there is no pay."""
    if not pay:
        return (None, None, None, None, None)
    return (pay["min"], pay["max"], pay["currency"], pay["period"], pay["source"])


def mark_stale_postings_closed(conn, company_id, seen_ats_posting_ids):
    """Flip postings to 'closed' if this run's fetch no longer includes them."""
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE postings
            SET status = 'closed'
            WHERE company_id = %s AND status = 'open' AND ats_posting_id != ALL(%s)
            """,
            (company_id, seen_ats_posting_ids or ["__none__"]),
        )


def keep_seen_postings_open(conn, company_id, seen_ats_posting_ids, days, start_clock=False):
    """SC-112, for a board read one page at a time: stamp the roles seen now and close those no read has returned for
    `days`. start_clock stamps every open role instead, so none is closed for never having been stamped before."""
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE postings SET last_seen_at = now() WHERE company_id = %s AND status = 'open' AND (%s OR ats_posting_id = ANY(%s))",
            (company_id, start_clock, list(seen_ats_posting_ids) or ["__none__"]),
        )
        cur.execute(
            "UPDATE postings SET status = 'closed' WHERE company_id = %s AND status = 'open' AND last_seen_at < now() - make_interval(days => %s)",
            (company_id, days),
        )


def get_open_postings(conn, user_id, since=None, keywords=()):
    """Open postings from every company in the directory, with this user's own
    applied relevance joined in from user_postings - a posting no other user has
    touched simply has no row there, hence the LEFT JOIN + COALESCE. (Every user
    sees every company; what narrows the list is their role profile, not a
    per-user company list - see user_companies, now unused.)

    The table now holds every role, so rows are narrowed in SQL before they
    reach Python: design roles always, other roles only if the title matches one
    of the user's keywords (a coarse pre-filter; role_categories.matches_profile
    makes the exact call), and optionally only those first seen since `since`.
    """
    keyword_patterns = [r"\y" + re.escape(kw) + r"\y" for kw in keywords]
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(
            """
            SELECT p.id, c.name AS company_name, c.ats_type, p.title, p.location, p.remote_type,
                   p.url, p.first_seen_at, p.is_design,
                   p.pay_min, p.pay_max, p.pay_currency, p.pay_period,
                   COALESCE(up.applied, false) AS applied, up.hidden_at
            FROM postings p
            JOIN companies c ON c.id = p.company_id
            LEFT JOIN user_postings up ON up.posting_id = p.id AND up.user_id = %s
            WHERE p.status = 'open'
              AND (p.is_design OR p.title ~* ANY(%s::text[]))
              AND (%s::timestamptz IS NULL OR p.first_seen_at >= %s)
            ORDER BY p.first_seen_at DESC
            """,
            (user_id, keyword_patterns, since, since),
        )
        return cur.fetchall()


def get_postings_by_ids(conn, user_id, posting_ids):
    """The open postings among these ids, with the same columns as get_open_postings (the Viewed list: jobs they
    opened, wherever they sit now relative to their Posted and Work type filters). Closed postings are left out."""
    if not posting_ids:
        return []
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(
            """
            SELECT p.id, c.name AS company_name, c.ats_type, p.title, p.location, p.remote_type,
                   p.url, p.first_seen_at, p.is_design,
                   p.pay_min, p.pay_max, p.pay_currency, p.pay_period,
                   COALESCE(up.applied, false) AS applied, up.hidden_at
            FROM postings p
            JOIN companies c ON c.id = p.company_id
            LEFT JOIN user_postings up ON up.posting_id = p.id AND up.user_id = %s
            WHERE p.status = 'open' AND p.id = ANY(%s)
            """,
            (user_id, list(posting_ids)),
        )
        return cur.fetchall()


def set_applied(conn, posting_id, applied, user_id):
    """Mark a role applied (it starts at stage 'waiting', SC-73) or not (Undo: the stage and the check-in answers and
    push count are cleared, so applying again starts over). Applying again to one that already has a stage keeps it."""
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO user_postings (user_id, posting_id, applied, stage, stage_changed_at)
            VALUES (%s, %s, %s, CASE WHEN %s THEN 'waiting' END, CASE WHEN %s THEN now() END)
            ON CONFLICT (user_id, posting_id) DO UPDATE SET
                applied = EXCLUDED.applied,
                stage = CASE WHEN EXCLUDED.applied THEN COALESCE(user_postings.stage, 'waiting') END,
                stage_changed_at = CASE WHEN EXCLUDED.applied THEN COALESCE(user_postings.stage_changed_at, now()) END,
                heard_at = CASE WHEN EXCLUDED.applied THEN user_postings.heard_at END,
                heard_not_yet_at = CASE WHEN EXCLUDED.applied THEN user_postings.heard_not_yet_at END,
                close_not_yet_at = CASE WHEN EXCLUDED.applied THEN user_postings.close_not_yet_at END,
                checkin_pushes = CASE WHEN EXCLUDED.applied THEN user_postings.checkin_pushes ELSE 0 END
            """,
            (user_id, posting_id, applied, applied, applied),
        )
        if not applied:   # undoing "applied" starts the story over if they apply again (SC-73 history)
            cur.execute("DELETE FROM application_stage_log WHERE user_id = %s AND posting_id = %s", (user_id, posting_id))


def is_onboarded(conn, user_id):
    with conn.cursor() as cur:
        cur.execute("SELECT onboarded_at IS NOT NULL FROM users WHERE id = %s", (user_id,))
        row = cur.fetchone()
        return bool(row and row[0])


def get_user_role_categories(conn, user_id):
    """Set of role-category keys (role_categories.ROLE_CATEGORIES) this user
    picked during onboarding. Empty set means no preference - callers treat
    that as "show everything" (see role_categories.matches_categories)."""
    with conn.cursor() as cur:
        cur.execute("SELECT category FROM user_role_interests WHERE user_id = %s", (user_id,))
        return {row[0] for row in cur.fetchall()}


def set_user_role_categories(conn, user_id, categories):
    """Replace this user's role-category picks wholesale (the onboarding
    form posts the full current selection each time, not a diff) and mark
    them onboarded in the same transaction."""
    with conn.cursor() as cur:
        cur.execute("DELETE FROM user_role_interests WHERE user_id = %s", (user_id,))
        if categories:
            psycopg2.extras.execute_values(
                cur,
                "INSERT INTO user_role_interests (user_id, category) VALUES %s",
                [(user_id, category) for category in categories],
            )
        cur.execute(
            "UPDATE users SET onboarded_at = COALESCE(onboarded_at, now()) WHERE id = %s",
            (user_id,),
        )


def get_all_user_role_categories(conn):
    """role categories for every user with at least one pick, as {user_id:
    set(category)} - loaded once per scheduler run rather than per-user
    per-company, since the whole table is tiny at this scale."""
    with conn.cursor() as cur:
        cur.execute("SELECT user_id, category FROM user_role_interests")
        result = {}
        for user_id, category in cur.fetchall():
            result.setdefault(user_id, set()).add(category)
        return result


def get_user_keywords(conn, user_id):
    """This user's non-design keyword profile, in a stable order."""
    with conn.cursor() as cur:
        cur.execute("SELECT keyword FROM user_role_keywords WHERE user_id = %s ORDER BY keyword", (user_id,))
        return [row[0] for row in cur.fetchall()]


def set_user_keywords(conn, user_id, keywords):
    """Replace this user's keyword profile wholesale (callers pass the cleaned list)."""
    with conn.cursor() as cur:
        cur.execute("DELETE FROM user_role_keywords WHERE user_id = %s", (user_id,))
        if keywords:
            psycopg2.extras.execute_values(
                cur,
                "INSERT INTO user_role_keywords (user_id, keyword) VALUES %s",
                [(user_id, kw) for kw in keywords],
            )


def get_all_user_keywords(conn):
    """{user_id: [keyword, ...]} for every user with a profile - loaded once per
    scheduler run, like get_all_user_role_categories."""
    with conn.cursor() as cur:
        cur.execute("SELECT user_id, keyword FROM user_role_keywords")
        result = {}
        for user_id, keyword in cur.fetchall():
            result.setdefault(user_id, []).append(keyword)
        return result


PROFILE_COLUMNS = "user_id, level, level_note, one_level_up, country, city, alerts_started_at, alerts_paused_at, version"


def _attach_items(profiles, items):
    for p in profiles.values():
        p["titles"], p["skills"] = [], []
    for user_id, kind, value in items:
        if user_id in profiles:
            profiles[user_id]["titles" if kind == "title" else "skills"].append(value)
    return profiles


def get_all_user_profiles(conn):
    """{user_id: profile} for everyone who has a profile row (SC-46) - loaded once per scheduler
    run. A profile is a dict: level, one_level_up, country, city, alerts_started_at,
    alerts_paused_at, version, titles, skills. People without one still use their old role
    categories and keywords."""
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(f"SELECT {PROFILE_COLUMNS} FROM user_profiles")
        profiles = {row["user_id"]: dict(row) for row in cur.fetchall()}
    if not profiles:
        return {}
    with conn.cursor() as cur:
        cur.execute("SELECT user_id, kind, value FROM user_profile_items ORDER BY value")
        return _attach_items(profiles, cur.fetchall())


def get_user_profile(conn, user_id):
    """This person's profile (see get_all_user_profiles), or None if they don't have one yet."""
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(f"SELECT {PROFILE_COLUMNS} FROM user_profiles WHERE user_id = %s", (user_id,))
        row = cur.fetchone()
    if row is None:
        return None
    profiles = {user_id: dict(row)}
    with conn.cursor() as cur:
        cur.execute("SELECT user_id, kind, value FROM user_profile_items WHERE user_id = %s ORDER BY value", (user_id,))
        return _attach_items(profiles, cur.fetchall())[user_id]


def create_profile_from_legacy(conn, user_id, titles, alerts_started_at):
    """Create a profile for someone who has none, from titles made out of their old role
    categories and keywords (role_categories.profile_from_legacy). Idempotent: returns False and
    changes nothing if they already have one. The old tables are left exactly as they were."""
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO user_profiles (user_id, alerts_started_at) VALUES (%s, %s) ON CONFLICT (user_id) DO NOTHING",
            (user_id, alerts_started_at),
        )
        if cur.rowcount == 0:
            return False
        if titles:
            psycopg2.extras.execute_values(
                cur,
                "INSERT INTO user_profile_items (user_id, kind, value, source) VALUES %s ON CONFLICT DO NOTHING",
                [(user_id, "title", t, "converted") for t in titles],
            )
        return True


def legacy_alerts_start(conn, user_id):
    """When alerts count as started for someone getting a profile for the first time: when they
    onboarded (they have been getting alerts since), or now if they never finished onboarding."""
    with conn.cursor() as cur:
        cur.execute("SELECT COALESCE(onboarded_at, now()) FROM users WHERE id = %s", (user_id,))
        return cur.fetchone()[0]


def save_profile(conn, user_id, *, titles, skills, level, one_level_up, city, work_types, level_note=None):
    """Save the whole profile from the profile screen (the form posts everything, not a diff) and
    mark the person onboarded. Creates the profile if they have none; alerts start now for someone
    who never onboarded, and are left as they were for everyone else. Values that were already
    there keep their source (resume, converted); new ones are 'typed'. work_types None = never chose
    (the default, Remote, applies). Caller commits."""
    started = legacy_alerts_start(conn, user_id)
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO user_profiles (user_id, level, level_note, one_level_up, city, alerts_started_at)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (user_id) DO UPDATE SET
                level = EXCLUDED.level, level_note = EXCLUDED.level_note,
                one_level_up = EXCLUDED.one_level_up, city = EXCLUDED.city,
                alerts_started_at = COALESCE(user_profiles.alerts_started_at, EXCLUDED.alerts_started_at),
                version = user_profiles.version + 1, updated_at = now()
            """,
            (user_id, level, level_note if level else None, one_level_up, city, started),
        )
        wanted = {("title", t) for t in titles} | {("skill", s) for s in skills}
        cur.execute("SELECT kind, value FROM user_profile_items WHERE user_id = %s", (user_id,))
        have = set(cur.fetchall())
        for kind, value in have - wanted:
            cur.execute("DELETE FROM user_profile_items WHERE user_id = %s AND kind = %s AND value = %s",
                        (user_id, kind, value))
        if wanted - have:
            psycopg2.extras.execute_values(
                cur,
                "INSERT INTO user_profile_items (user_id, kind, value, source) VALUES %s ON CONFLICT DO NOTHING",
                [(user_id, kind, value, "typed") for kind, value in sorted(wanted - have)],
            )
        cur.execute("UPDATE users SET work_types = %s, onboarded_at = COALESCE(onboarded_at, now()) WHERE id = %s",
                    (list(work_types) if work_types is not None else None, user_id))


def set_alerts_paused(conn, user_id, paused):
    """Pause or resume this person's alerts. They need a profile row for it to live on; callers
    create one first (ensure_profile in dashboard/profile.py). Caller commits."""
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE user_profiles SET alerts_paused_at = CASE WHEN %s THEN COALESCE(alerts_paused_at, now()) ELSE NULL END "
            "WHERE user_id = %s",
            (bool(paused), user_id),
        )


def get_week_stats(conn, user_id):
    """The last 7 days for one person: roles that reached them, that they opened, that they applied to."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM user_postings WHERE user_id = %s AND notified_at > now() - interval '7 days'",
            (user_id,),
        )
        reached = cur.fetchone()[0]
        cur.execute(
            """
            SELECT count(DISTINCT posting_id) FILTER (WHERE event_type = 'opened'),
                   count(DISTINCT posting_id) FILTER (WHERE event_type = 'applied')
            FROM user_events WHERE user_id = %s AND created_at > now() - interval '7 days'
            """,
            (user_id,),
        )
        opened, applied = cur.fetchone()
    return {"reached": reached, "opened": opened, "applied": applied}


def save_resume(conn, user_id, filename, content, text=None):
    """Store this person's resume PDF, replacing any earlier one. `text` is what was taken from it for the fit
    score (SC-70); None leaves it to be taken the first time a score needs it. Caller commits."""
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO user_resumes (user_id, filename, content, size_bytes, text)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (user_id) DO UPDATE SET
                filename = EXCLUDED.filename, content = EXCLUDED.content,
                size_bytes = EXCLUDED.size_bytes, text = EXCLUDED.text, uploaded_at = now()
            """,
            (user_id, filename, psycopg2.Binary(content), len(content), text),
        )


def get_resume(conn, user_id, with_content=False):
    """This person's resume as a dict (filename, size_bytes, uploaded_at, and content if asked), or None."""
    cols = "filename, size_bytes, uploaded_at" + (", content" if with_content else "")
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(f"SELECT {cols} FROM user_resumes WHERE user_id = %s", (user_id,))
        row = cur.fetchone()
    if row is None:
        return None
    row = dict(row)
    if with_content:
        row["content"] = bytes(row["content"])
    return row


def delete_resume(conn, user_id):
    """Remove the resume file for good, and the fields read from it that haven't been saved (they
    are in resume_parses.result). The cost rows stay, without any content. Returns whether a file
    was removed. Caller commits."""
    with conn.cursor() as cur:
        cur.execute("DELETE FROM user_resumes WHERE user_id = %s", (user_id,))
        removed = cur.rowcount > 0
        cur.execute("UPDATE resume_parses SET result = NULL WHERE user_id = %s AND result IS NOT NULL", (user_id,))
        # SC-72: what was made from the resume (its structure and every tailoring, which hold its text) goes with it.
        # The call rows (tailor_calls) hold no content and stay, so deleting does not reset a month's count.
        cur.execute("DELETE FROM resume_structures WHERE user_id = %s", (user_id,))
        cur.execute("DELETE FROM tailorings WHERE user_id = %s", (user_id,))
    return removed


def log_resume_parse(conn, user_id, *, model, input_tokens, output_tokens, cost_usd, price_version,
                     status, error_kind=None, request_id=None, result=None):
    """Record one call to the resume-reading model (every call, failed ones too). Returns its id.
    Caller commits."""
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO resume_parses (user_id, model, input_tokens, output_tokens, cost_usd, price_version,
                                       status, error_kind, request_id, result)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id
            """,
            (user_id, model, input_tokens, output_tokens, cost_usd, price_version, status, error_kind,
             request_id, psycopg2.extras.Json(result) if result is not None else None),
        )
        return cur.fetchone()[0]


def get_resume_parse_result(conn, user_id, parse_id, max_age_hours=24):
    """The fields a recent successful read produced for this person, or None (not theirs, too old,
    failed, or wiped by deleting the resume)."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT result FROM resume_parses
            WHERE id = %s AND user_id = %s AND status = 'ok' AND result IS NOT NULL
              AND created_at > now() - make_interval(hours => %s)
            """,
            (parse_id, user_id, max_age_hours),
        )
        row = cur.fetchone()
    return row[0] if row else None


def resume_usage(conn, user_id):
    """(this person's successful reads this month, everyone's spend this month in dollars), in UTC months."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT count(*) FILTER (WHERE user_id = %s AND status = 'ok'), COALESCE(sum(cost_usd), 0)
            FROM resume_parses WHERE created_at >= date_trunc('month', now())
            """,
            (user_id,),
        )
        mine, spend = cur.fetchone()
    return mine, float(spend)


# --- SC-70: fit score -------------------------------------------------------------------------------------------

def get_resume_text(conn, user_id):
    """(has a resume, its text or None if not taken yet). Tolerates the text column being absent."""
    def run():
        with conn.cursor() as cur:
            cur.execute("SELECT text FROM user_resumes WHERE user_id = %s", (user_id,))
            row = cur.fetchone()
            return (True, row[0]) if row else (False, None)
    return _optional(conn, run, (False, None))


def get_resume_content(conn, user_id):
    """The resume PDF's bytes, or None."""
    with conn.cursor() as cur:
        cur.execute("SELECT content FROM user_resumes WHERE user_id = %s", (user_id,))
        row = cur.fetchone()
    return bytes(row[0]) if row else None


def set_resume_text(conn, user_id, text):
    """Keep the text taken from a resume that was stored without it. Caller commits."""
    with conn.cursor() as cur:
        cur.execute("UPDATE user_resumes SET text = %s WHERE user_id = %s", (text, user_id))


def get_requirements(conn, posting_ids):
    """{posting id: [{"label", "terms"}]} for these roles whose requirements have been read (an empty list means
    "read, none found"). Roles not read yet are left out."""
    if not posting_ids:
        return {}
    with conn.cursor() as cur:
        cur.execute("SELECT id, requirements FROM postings WHERE id = ANY(%s) AND requirements IS NOT NULL",
                    (list(posting_ids),))
        return {pid: reqs for pid, reqs in cur.fetchall()}


def get_unread_postings(conn, posting_ids, limit):
    """[(id, description)] for up to `limit` of these open roles that have stored text and no requirements yet, in
    the order given. A role whose last read failed is left alone for six hours, so a broken one is not asked again
    on every visit."""
    if not posting_ids:
        return []
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT p.id, p.description FROM postings p
            WHERE p.id = ANY(%s) AND p.status = 'open' AND p.requirements IS NULL
              AND p.description IS NOT NULL AND p.description <> ''
              AND NOT EXISTS (SELECT 1 FROM posting_reads r WHERE r.posting_id = p.id AND r.status = 'error'
                              AND r.created_at > now() - interval '6 hours')
            ORDER BY array_position(%s, p.id) LIMIT %s
            """,
            (list(posting_ids), list(posting_ids), limit),
        )
        return cur.fetchall()


def get_posting_prep(conn, posting_id):
    """(has stored text, requirements) for one open role, or None when there is no such open role. Requirements are
    None until they are read, and [] when they were read and nothing usable was found (see get_requirements)."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT COALESCE(description, '') <> '', requirements FROM postings WHERE id = %s AND status = 'open'",
            (posting_id,),
        )
        row = cur.fetchone()
    return (row[0], row[1]) if row else None


def set_requirements(conn, posting_id, requirements):
    """Store a role's requirements and when they were read. Caller commits."""
    with conn.cursor() as cur:
        cur.execute("UPDATE postings SET requirements = %s, requirements_at = now() WHERE id = %s",
                    (psycopg2.extras.Json(requirements), posting_id))


def log_posting_read(conn, posting_id, *, model, input_tokens, output_tokens, cost_usd, price_version, status,
                     error_kind=None, request_id=None):
    """Record one call that read a role's requirements (every call, failed ones too). Caller commits."""
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO posting_reads (posting_id, model, input_tokens, output_tokens, cost_usd, price_version,
                                       status, error_kind, request_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (posting_id, model, input_tokens, output_tokens, cost_usd, price_version, status, error_kind, request_id),
        )


def posting_read_spend(conn):
    """What requirement reads have cost this month so far, in dollars (UTC months)."""
    with conn.cursor() as cur:
        cur.execute("SELECT COALESCE(sum(cost_usd), 0) FROM posting_reads WHERE created_at >= date_trunc('month', now())")
        return float(cur.fetchone()[0])


def set_posting_description(conn, posting_id, text):
    """Store a role's description (plain text) and when it was fetched. Where the board gave no pay, read it from the
    text (SC-71); pay the board gave as data is never replaced. Caller commits."""
    found = _pay_from_text(text)
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE postings SET description = %s, description_fetched_at = now(),
                pay_min = CASE WHEN pay_source IS NULL THEN %s ELSE pay_min END,
                pay_max = CASE WHEN pay_source IS NULL THEN %s ELSE pay_max END,
                pay_currency = CASE WHEN pay_source IS NULL THEN %s ELSE pay_currency END,
                pay_period = CASE WHEN pay_source IS NULL THEN %s ELSE pay_period END,
                pay_source = CASE WHEN pay_source IS NULL THEN %s ELSE pay_source END
            WHERE id = %s
            """,
            (text, *_pay_columns(found), posting_id),
        )


def _pay_from_text(text):
    from collectors import pay   # imported here: db/db.py is imported by the collectors' own package
    return pay.from_text(text)


def clear_closed_descriptions(conn, grace_days=14):
    """Drop the stored description of roles that closed more than `grace_days` ago, so storage doesn't
    grow with every role Scout has ever seen. Returns how many were cleared. Caller commits."""
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE postings SET description = NULL
            WHERE status = 'closed' AND description IS NOT NULL
              AND last_seen_at < now() - make_interval(days => %s)
            """,
            (grace_days,),
        )
        return cur.rowcount


def get_postings_missing_description(conn, company_id, ats_posting_ids):
    """{ats_posting_id: postings.id} for these open roles of one company that have no description yet
    (NULL; an empty string means "fetched, the platform had none" and is not asked for again)."""
    if not ats_posting_ids:
        return {}
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT ats_posting_id, id FROM postings
            WHERE company_id = %s AND status = 'open' AND description IS NULL AND ats_posting_id = ANY(%s)
            """,
            (company_id, list(ats_posting_ids)),
        )
        return {ats_id: pid for ats_id, pid in cur.fetchall()}


def get_open_described_ids(conn, company_ids):
    """{company_id: {ats_posting_id, ...}} of open roles that already have a description (or a note that
    there is none), in one query: lets the discovered-board scan skip boards with nothing to do."""
    result = {}
    with conn.cursor() as cur:
        cur.execute(
            "SELECT company_id, ats_posting_id FROM postings "
            "WHERE status = 'open' AND description IS NOT NULL AND company_id = ANY(%s)",
            (list(company_ids),),
        )
        for cid, ats_id in cur.fetchall():
            result.setdefault(cid, set()).add(ats_id)
    return result


def _optional(conn, run, default):
    """Run `run()` inside a savepoint; on a database error (for example a column that is not there yet) undo just
    that and return `default`. For features that must never break the page or the save that carries them."""
    try:
        with conn.cursor() as cur:
            cur.execute("SAVEPOINT optional_step")
        try:
            result = run()
        except psycopg2.Error:
            with conn.cursor() as cur:
                cur.execute("ROLLBACK TO SAVEPOINT optional_step")
            return default
        with conn.cursor() as cur:
            cur.execute("RELEASE SAVEPOINT optional_step")
        return result
    except psycopg2.Error:
        return default


def ensure_alert_token(conn, user_id, posting_id):
    """The private token behind this person's alert link for this job (SC-55): created if there is none yet, the same
    one on every call. None if it cannot be made (the column is missing), in which case the alert keeps the job's own
    link. The user_postings row must exist (mark_notified makes it). Caller commits."""
    def run():
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE user_postings SET alert_token = COALESCE(alert_token, %s) "
                "WHERE user_id = %s AND posting_id = %s RETURNING alert_token",
                (secrets.token_urlsafe(16), user_id, posting_id),
            )
            row = cur.fetchone()
            return row[0] if row else None
    return _optional(conn, run, None)


def get_alert_target(conn, token):
    """(user_id, posting_id, url) for an alert link's token, or None if there is no such token."""
    if not token:
        return None
    with conn.cursor() as cur:
        cur.execute(
            "SELECT up.user_id, up.posting_id, p.url FROM user_postings up JOIN postings p ON p.id = up.posting_id "
            "WHERE up.alert_token = %s",
            (token,),
        )
        row = cur.fetchone()
        return tuple(row) if row else None


def get_user_skill_cutoff(conn, user_id):
    """How many of their skills a role must mention to be shown (SC-51 slice 4), or None for no minimum."""
    def run():
        with conn.cursor() as cur:
            cur.execute("SELECT skill_cutoff FROM user_profiles WHERE user_id = %s", (user_id,))
            row = cur.fetchone()
            return row[0] if row else None
    return _optional(conn, run, None)


def set_user_skill_cutoff(conn, user_id, cutoff):
    """Store the minimum (None clears it) on the person's profile row. Returns whether it was stored. Caller commits."""
    def run():
        with conn.cursor() as cur:
            cur.execute("UPDATE user_profiles SET skill_cutoff = %s WHERE user_id = %s", (cutoff, user_id))
            return True
    return _optional(conn, run, False)


def get_skill_matches(conn, posting_ids, skills):
    """{posting id: [skill phrases its stored text mentions]} for these roles that have stored text. Roles with
    no text are left out, so the caller can tell "matched nothing" from "never read". The matching happens in
    Postgres (the same rule as role_categories.skills_matched) so only a few booleans per role come back, not
    5 KB of text."""
    phrases = skill_phrases(skills)
    if not phrases or not posting_ids:
        return {}
    columns = ", ".join("(description ~* %s)" for _ in phrases)
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT id, {columns} FROM postings WHERE id = ANY(%s) AND description IS NOT NULL AND description <> ''",
            [skill_regex(p) for p in phrases] + [list(posting_ids)],
        )
        return {row[0]: [p for p, hit in zip(phrases, row[1:]) if hit] for row in cur.fetchall()}


def mark_full_ingest_done(conn, company_id):
    with conn.cursor() as cur:
        cur.execute("UPDATE companies SET full_ingest_at = now() WHERE id = %s", (company_id,))


# A product or UX design title, as Postgres reads it: the Workday boards with one open are read first (SC-106).
PRODUCT_DESIGN_TITLE = r"\y(product|ux|ui|user experience|interaction|visual)( ?/ ?(ux|ui))? design"


def get_companies_to_scan(conn):
    """Every company that isn't switched off (tier 'off'). `tier` says how to scan it - see
    the tier note in schema.sql. Coverage is Scout's job, not a per-user list."""
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(
            """
            SELECT c.id, c.name, c.ats_type, c.ats_identifier, c.full_ingest_at, c.tier, c.scan_marker,
                   sh.last_checked_at,
                   c.ats_type = 'workday' AND EXISTS (
                       SELECT 1 FROM postings p WHERE p.company_id = c.id AND p.status = 'open' AND p.title ~* %s
                   ) AS posts_design
            FROM companies c LEFT JOIN source_health sh ON sh.company_id = c.id
            WHERE c.tier <> 'off' ORDER BY c.name
            """,
            (PRODUCT_DESIGN_TITLE,),
        )
        return cur.fetchall()


def get_all_users(conn):
    """Everyone who gets alerts. Each is matched against their own role profile
    (role_categories.matches_profile) and Work type before being notified.
    work_types: None = never chose (default applies), [] = Any. Removed people (SC-84) are left out."""
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute("SELECT id, email, CASE WHEN ntfy_off THEN NULL ELSE ntfy_topic END AS ntfy_topic, work_types "
                    "FROM users WHERE revoked_at IS NULL ORDER BY id")
        return cur.fetchall()


def get_user_work_types(conn, user_id):
    with conn.cursor() as cur:
        cur.execute("SELECT work_types FROM users WHERE id = %s", (user_id,))
        row = cur.fetchone()
        return row[0] if row else None


def set_user_work_types(conn, user_id, work_types):
    with conn.cursor() as cur:
        cur.execute("UPDATE users SET work_types = %s WHERE id = %s", (list(work_types), user_id))


def mark_notified(conn, user_id, posting_id):
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO user_postings (user_id, posting_id, notified_at)
            VALUES (%s, %s, now())
            ON CONFLICT (user_id, posting_id) DO UPDATE SET
                notified_at = COALESCE(user_postings.notified_at, EXCLUDED.notified_at)
            """,
            (user_id, posting_id),
        )


def get_source_health(conn, company_id):
    """Fetch (creating if needed) this company's health row."""
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(
            "INSERT INTO source_health (company_id) VALUES (%s) ON CONFLICT (company_id) DO NOTHING",
            (company_id,),
        )
        cur.execute("SELECT * FROM source_health WHERE company_id = %s", (company_id,))
        return cur.fetchone()


def record_fetch_success(conn, company_id, design_role_count):
    """Call when a fetch succeeds with a non-anomalous (non-empty) result.
    Updates the rolling baseline and clears failure/zero-result streaks.
    Caller must not call this while the source is 'isolated' - see run_collectors.py.
    """
    health = get_source_health(conn, company_id)
    old_avg = health["typical_posting_count"]
    new_avg = (
        design_role_count
        if old_avg is None
        else (old_avg * (1 - EMA_ALPHA) + design_role_count * EMA_ALPHA)
    )
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE source_health
            SET last_success_at = now(), last_checked_at = now(),
                consecutive_failures = 0, consecutive_zero_results = 0,
                status = 'healthy', typical_posting_count = %s
            WHERE company_id = %s
            """,
            (new_avg, company_id),
        )


def record_zero_result(conn, company_id):
    """Call when a fetch succeeds but returns 0 design-role postings.

    If this source has no established baseline (or has always been zero), this
    is treated as a normal healthy check-in, not an anomaly. If it normally
    returns postings, consecutive zero-result cycles accumulate and cross
    ZERO_RESULT_THRESHOLD flips status to 'isolated'.

    Returns (is_new_isolation, consecutive_zero_results).
    """
    health = get_source_health(conn, company_id)
    baseline = health["typical_posting_count"]
    if baseline is None or baseline <= 0:
        # The fetch itself succeeded, so a failure-driven 'degraded' is resolved.
        # (Callers never reach here for 'isolated' - run_collectors skips those.)
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE source_health
                SET last_success_at = now(), last_checked_at = now(),
                    consecutive_failures = 0, consecutive_zero_results = 0,
                    status = 'healthy'
                WHERE company_id = %s
                """,
                (company_id,),
            )
        return False, 0

    new_streak = health["consecutive_zero_results"] + 1
    is_new_isolation = new_streak >= ZERO_RESULT_THRESHOLD
    new_status = "isolated" if is_new_isolation else ("healthy" if health["status"] == "degraded" else health["status"])
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE source_health
            SET last_checked_at = now(), consecutive_failures = 0,
                consecutive_zero_results = %s, status = %s
            WHERE company_id = %s
            """,
            (new_streak, new_status, company_id),
        )
    return is_new_isolation, new_streak


def record_fetch_failure(conn, company_id):
    """Call when a fetch raises after retries are exhausted (transient failure).
    Returns (is_new_degradation, consecutive_failures)."""
    health = get_source_health(conn, company_id)
    new_streak = health["consecutive_failures"] + 1
    is_new_degradation = new_streak >= FAILURE_THRESHOLD and health["status"] != "degraded"
    new_status = "degraded" if new_streak >= FAILURE_THRESHOLD else health["status"]
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE source_health
            SET last_checked_at = now(), consecutive_failures = %s, status = %s
            WHERE company_id = %s
            """,
            (new_streak, new_status, company_id),
        )
    return is_new_degradation, new_streak


def touch_source_health(conn, company_id):
    """Record that an isolated source was checked this cycle, without letting
    the result silently clear isolation - that needs a manual reset."""
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE source_health SET last_checked_at = now() WHERE company_id = %s",
            (company_id,),
        )


def reset_source_health(conn, company_id):
    """Manually clear a source back to healthy after reviewing an isolation."""
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE source_health
            SET status = 'healthy', consecutive_failures = 0, consecutive_zero_results = 0
            WHERE company_id = %s
            """,
            (company_id,),
        )


def _hash_token(token):
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(conn, user_id):
    """New login session for this user. Returns the raw token for the cookie;
    only its hash is stored."""
    token = secrets.token_urlsafe(32)
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO user_sessions (token_hash, user_id, expires_at)
            VALUES (%s, %s, now() + make_interval(days => %s))
            """,
            (_hash_token(token), user_id, SESSION_TTL_DAYS),
        )
    return token


def get_session_user(conn, token):
    """Validate a session token. Returns (user_id, renewed): user_id is None if
    the token is unknown or expired. renewed is True when this call slid the
    expiry forward (the caller then re-sends the cookie so its max-age slides
    too). Renewal is throttled to once per SESSION_RENEW_AFTER_SECONDS."""
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE user_sessions
            SET last_seen_at = now(), expires_at = now() + make_interval(days => %s)
            WHERE token_hash = %s AND expires_at > now()
              AND last_seen_at < now() - make_interval(secs => %s)
            RETURNING user_id
            """,
            (SESSION_TTL_DAYS, _hash_token(token), SESSION_RENEW_AFTER_SECONDS),
        )
        row = cur.fetchone()
        if row:
            return row[0], True
        cur.execute(
            "SELECT user_id FROM user_sessions WHERE token_hash = %s AND expires_at > now()",
            (_hash_token(token),),
        )
        row = cur.fetchone()
        return (row[0] if row else None), False


def delete_session(conn, token):
    with conn.cursor() as cur:
        cur.execute("DELETE FROM user_sessions WHERE token_hash = %s", (_hash_token(token),))


def revoke_user_sessions(conn, user_id):
    """Log a user out everywhere (e.g. removing an alpha tester). Returns the
    number of sessions ended."""
    with conn.cursor() as cur:
        cur.execute("DELETE FROM user_sessions WHERE user_id = %s", (user_id,))
        return cur.rowcount


# ---- Invites (SC-84) ------------------------------------------------------------------------------------------------
# An account is the invite: only an address with an account that has not been removed is sent a sign-in link.
# Removing someone keeps everything they saved (profile, applications); it only takes away access.


def _normal_email(email):
    return (email or "").strip().lower()


def invite_user(conn, email):
    """Give this address access. Returns ("added", user_id) for a new account, ("exists", user_id) if it already has
    access, or ("removed", user_id) if it was removed (use restore_user, so a typo never brings someone back).
    A new account starts off ntfy (alerts come to their devices or by email); it keeps a random, private topic in case.
    Caller commits."""
    email = _normal_email(email)
    if "@" not in email:
        raise ValueError("not an email address")
    with conn.cursor() as cur:
        cur.execute("SELECT id, revoked_at FROM users WHERE email = %s", (email,))
        row = cur.fetchone()
        if row:
            return ("removed" if row[1] is not None else "exists"), row[0]
        cur.execute("INSERT INTO users (email, ntfy_topic, ntfy_off) VALUES (%s, %s, true) RETURNING id",
                    (email, "scout-" + secrets.token_urlsafe(18)))
        return "added", cur.fetchone()[0]


def remove_user(conn, email):
    """Take access away from this address and nobody else: it can no longer get a link, links already sent stop
    working, its sessions end on every device, and it gets no more alerts or check-ins. Its data stays.
    Returns the user id, or None if there is no such account. Caller commits."""
    email = _normal_email(email)
    with conn.cursor() as cur:
        cur.execute("UPDATE users SET revoked_at = COALESCE(revoked_at, now()) WHERE email = %s RETURNING id",
                    (email,))
        row = cur.fetchone()
        if not row:
            return None
        user_id = row[0]
        cur.execute("UPDATE magic_links SET expires_at = now() WHERE user_id = %s AND used_at IS NULL "
                    "AND expires_at > now()", (user_id,))
    revoke_user_sessions(conn, user_id)
    return user_id


def restore_user(conn, email):
    """Give a removed address its access back, with everything it had saved. Returns the user id, or None if there
    is no such account. Caller commits."""
    email = _normal_email(email)
    with conn.cursor() as cur:
        cur.execute("UPDATE users SET revoked_at = NULL WHERE email = %s RETURNING id", (email,))
        row = cur.fetchone()
        return row[0] if row else None


def is_owner(conn, user_id):
    """Whether this account is Scout's owner (SC-87): users.is_owner is set, and its access has not been removed.
    Anyone else, and every account while the column is not on the database yet, is not the owner. On that error the
    connection is rolled back, so call this after any work the caller still needs to commit."""
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT is_owner FROM users WHERE id = %s AND revoked_at IS NULL", (user_id,))
            row = cur.fetchone()
    except psycopg2.errors.UndefinedColumn:
        conn.rollback()
        return False
    return bool(row and row[0] is True)


def get_user_email(conn, user_id):
    """The address on this account, or None if there is no such account."""
    with conn.cursor() as cur:
        cur.execute("SELECT email FROM users WHERE id = %s", (user_id,))
        row = cur.fetchone()
    return row[0] if row else None


PLANS = ("early_access",)
DEFAULT_PLAN = "early_access"


def get_user_plan(conn, user_id):
    """Which plan this person is on (SC-90). Everyone is on 'early_access' (shown as Free); an account with no row or
    no value reads as the default."""
    with conn.cursor() as cur:
        cur.execute("SELECT plan FROM users WHERE id = %s", (user_id,))
        row = cur.fetchone()
    return (row[0] if row and row[0] else DEFAULT_PLAN)


def list_waiting_requests(conn):
    """SC-87b: requests to join that nobody has decided on, oldest first."""
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute("SELECT id, email, created_at FROM access_requests WHERE status = 'waiting' ORDER BY created_at, id")
        return cur.fetchall()


def claim_waiting_request(conn, request_id):
    """The address on a request that is still waiting, with its row locked until the caller commits or rolls back (so a
    double press decides it once). None if there is no such request or it has been decided."""
    with conn.cursor() as cur:
        cur.execute("SELECT email FROM access_requests WHERE id = %s AND status = 'waiting' FOR UPDATE", (request_id,))
        row = cur.fetchone()
    return row[0] if row else None


def decide_request(conn, request_id, status):
    """Mark a request 'approved' or 'declined'. Caller commits."""
    with conn.cursor() as cur:
        cur.execute("UPDATE access_requests SET status = %s, decided_at = now() WHERE id = %s AND status = 'waiting'",
                    (status, request_id))


def get_alert_topic(conn, user_id):
    """This account's private alert channel name, or None if there is no such account."""
    with conn.cursor() as cur:
        cur.execute("SELECT ntfy_topic FROM users WHERE id = %s", (user_id,))
        row = cur.fetchone()
    return row[0] if row else None


def list_invites(conn):
    """Every account: id, email, created_at, revoked_at and when they last signed in (None if never)."""
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(
            """
            SELECT u.id, u.email, u.created_at, u.revoked_at,
                   (SELECT max(e.created_at) FROM user_events e
                     WHERE e.user_id = u.id AND e.event_type = 'sign_in') AS last_sign_in
            FROM users u ORDER BY u.id
            """
        )
        return cur.fetchall()


def get_return_events(conn, user_id, days=90):
    """What the dashboard needs to welcome someone back from a job (SC-63): ({posting id: when this person last
    opened it}, {posting id: when they last answered "Not yet"}). An open is a dashboard click ('opened') or a tap on
    a push alert ('opened_alert'). Looks back `days`; older opens are not marked Viewed."""
    opens, dismissals = {}, {}
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT posting_id, event_type, max(created_at) FROM user_events
            WHERE user_id = %s AND posting_id IS NOT NULL
              AND event_type IN ('opened', 'opened_alert', 'ask_dismissed')
              AND created_at > now() - make_interval(days => %s)
            GROUP BY posting_id, event_type
            """,
            (user_id, days),
        )
        for pid, kind, when in cur.fetchall():
            target = dismissals if kind == "ask_dismissed" else opens
            if pid not in target or when > target[pid]:
                target[pid] = when
    return opens, dismissals


HIDE_REASONS = ("role", "junior", "senior", "location", "pay", "company", "other")


def set_hidden(conn, posting_id, user_id, hidden, reason=None):
    """Hide (or unhide) a job for one person (SC-59). The reason is one of HIDE_REASONS or None; anything else is
    stored as None. Unhiding clears both columns. Caller commits."""
    reason = reason if reason in HIDE_REASONS else None
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO user_postings (user_id, posting_id, hidden_at, hidden_reason)
            VALUES (%s, %s, CASE WHEN %s THEN now() END, CASE WHEN %s THEN %s END)
            ON CONFLICT (user_id, posting_id) DO UPDATE SET
                hidden_at = CASE WHEN %s THEN COALESCE(user_postings.hidden_at, now()) END,
                hidden_reason = CASE WHEN %s THEN EXCLUDED.hidden_reason END
            """,
            (user_id, posting_id, hidden, hidden, reason, hidden, hidden),
        )


def get_hidden(conn, user_id):
    """The jobs this person has hidden, newest first, that are still open (a hidden job drops off once its posting
    closes)."""
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(
            """
            SELECT p.id, c.name AS company_name, c.ats_type, p.title, p.location, p.remote_type,
                   p.pay_min, p.pay_max, p.pay_currency, p.pay_period,
                   up.hidden_at, up.hidden_reason
            FROM user_postings up
            JOIN postings p ON p.id = up.posting_id AND p.status = 'open'
            JOIN companies c ON c.id = p.company_id
            WHERE up.user_id = %s AND up.hidden_at IS NOT NULL
            ORDER BY up.hidden_at DESC, p.id DESC
            """,
            (user_id,),
        )
        return cur.fetchall()


def get_hidden_among(conn, user_id, posting_ids):
    """The ids among these that this person has hidden."""
    if not posting_ids:
        return set()
    with conn.cursor() as cur:
        cur.execute(
            "SELECT posting_id FROM user_postings WHERE user_id = %s AND hidden_at IS NOT NULL AND posting_id = ANY(%s)",
            (user_id, list(posting_ids)),
        )
        return {r[0] for r in cur.fetchall()}


def get_applications(conn, user_id, posting_id=None):
    """The roles this person has marked applied, open or closed (a role that has since closed is still something they
    applied to). applied_at is the time of their latest "applied" event for it, or None for a role marked applied
    before events were kept. stage is where it stands (SC-73: waiting, interviewing, offer, not, mine), stage_changed_at
    when that last changed and posting_status whether the employer still has the role open. Newest activity first.
    With `posting_id`, only that role (the application panel's)."""
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(
            """
            SELECT p.id, c.name AS company_name, c.ats_type, p.title, p.location, p.remote_type,
                   p.pay_min, p.pay_max, p.pay_currency, p.pay_period, p.status AS posting_status,
                   COALESCE(up.stage, 'waiting') AS stage, up.stage_changed_at,
                   up.heard_at, up.heard_not_yet_at, up.close_not_yet_at, up.checkin_pushes,
                   (SELECT max(e.created_at) FROM user_events e
                    WHERE e.user_id = up.user_id AND e.posting_id = p.id AND e.event_type = 'applied') AS applied_at
            FROM user_postings up
            JOIN postings p ON p.id = up.posting_id
            JOIN companies c ON c.id = p.company_id
            WHERE up.user_id = %s AND up.applied""" + (" AND p.id = %s" if posting_id is not None else "") + """
            ORDER BY COALESCE(up.stage_changed_at, (SELECT max(e.created_at) FROM user_events e
                       WHERE e.user_id = up.user_id AND e.posting_id = p.id AND e.event_type = 'applied')) DESC NULLS LAST,
                     p.id DESC
            """,
            (user_id,) if posting_id is None else (user_id, posting_id),
        )
        return cur.fetchall()


STAGES = ("waiting", "interviewing", "offer", "not", "mine")


def set_stage(conn, user_id, posting_id, stage, source="panel"):
    """Move one of this person's applications to a stage (SC-73). Returns the new history row's id, or None when
    nothing changed (not applied to, an unknown stage, or already there). `source` is where the change was made: "panel"
    (the select) or "checkin" (an answer on the row), which words the history. Back to waiting starts its check-ins
    over (the pushes already sent still count). Caller commits."""
    if stage not in STAGES:
        return None
    source = "checkin" if source == "checkin" else "panel"
    with conn.cursor() as cur:
        cur.execute("SELECT COALESCE(stage, 'waiting'), stage_changed_at FROM user_postings "
                    "WHERE user_id = %s AND posting_id = %s AND applied FOR UPDATE", (user_id, posting_id))
        row = cur.fetchone()
        if row is None or row[0] == stage:
            return None
        cur.execute("UPDATE user_postings SET stage = %s, stage_changed_at = now()"
                    + (", heard_at = NULL, heard_not_yet_at = NULL, close_not_yet_at = NULL" if stage == "waiting" else "")
                    + " WHERE user_id = %s AND posting_id = %s", (stage, user_id, posting_id))
        cur.execute("INSERT INTO application_stage_log (user_id, posting_id, stage, prev_stage, prev_changed_at, source) "
                    "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id", (user_id, posting_id, stage, row[0], row[1], source))
        return cur.fetchone()[0]


def undo_stage(conn, user_id, posting_id, log_id):
    """Put back what the change `log_id` replaced, but only while it is still the latest change for this application
    (an Undo that is late, or from another tab, must not undo something newer). True when it was undone."""
    with conn.cursor() as cur:
        cur.execute("SELECT id, prev_stage, prev_changed_at FROM application_stage_log "
                    "WHERE user_id = %s AND posting_id = %s ORDER BY id DESC LIMIT 1 FOR UPDATE", (user_id, posting_id))
        row = cur.fetchone()
        if row is None or row[0] != log_id:
            return False
        cur.execute("UPDATE user_postings SET stage = %s, stage_changed_at = %s WHERE user_id = %s AND posting_id = %s AND applied",
                    (row[1], row[2], user_id, posting_id))
        cur.execute("DELETE FROM application_stage_log WHERE id = %s", (log_id,))
        return True


def get_stage_history(conn, user_id, posting_id):
    """[(stage, when, source)] for the changes this person made to one application, newest first."""
    with conn.cursor() as cur:
        cur.execute("SELECT stage, created_at, source FROM application_stage_log WHERE user_id = %s AND posting_id = %s "
                    "ORDER BY id DESC", (user_id, posting_id))
        return cur.fetchall()


def applied_tailoring(conn, user_id, posting_id):
    """The tailored files saved with one application: {"id", "letter" (text or ""), "saved_at"}, or None."""
    with conn.cursor() as cur:
        cur.execute("SELECT id, CASE WHEN letter_state = 'ready' THEN COALESCE(letter, '') ELSE '' END, applied_at "
                    "FROM tailorings WHERE user_id = %s AND posting_id = %s AND applied_at IS NOT NULL AND status = 'ready' "
                    "ORDER BY applied_at DESC LIMIT 1", (user_id, posting_id))
        row = cur.fetchone()
        return {"id": row[0], "letter": row[1], "saved_at": row[2]} if row else None


def get_applied_among(conn, user_id, posting_ids):
    """The ids among these that this person has marked applied."""
    if not posting_ids:
        return set()
    with conn.cursor() as cur:
        cur.execute(
            "SELECT posting_id FROM user_postings WHERE user_id = %s AND applied AND posting_id = ANY(%s)",
            (user_id, list(posting_ids)),
        )
        return {r[0] for r in cur.fetchall()}


def log_event(conn, user_id, event_type, posting_id=None):
    """Append an engagement event (see user_events in schema.sql)."""
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO user_events (user_id, event_type, posting_id) VALUES (%s, %s, %s)",
            (user_id, event_type, posting_id),
        )


def get_posting_url(conn, posting_id):
    with conn.cursor() as cur:
        cur.execute("SELECT url FROM postings WHERE id = %s", (posting_id,))
        row = cur.fetchone()
        return row[0] if row else None


def log_visit(conn, user_id, gap_minutes=30):
    """Log a dashboard visit unless this user already has one in the last
    gap_minutes - the dashboard reloads after every filter toggle or applied
    click, which shouldn't each count as a visit."""
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO user_events (user_id, event_type)
            SELECT %s, 'visit'
            WHERE NOT EXISTS (
                SELECT 1 FROM user_events
                WHERE user_id = %s AND event_type = 'visit'
                  AND created_at > now() - make_interval(mins => %s)
            )
            """,
            (user_id, user_id, gap_minutes),
        )


def start_scheduler_run(conn, only_sites=None):
    """Record that a collector run started. Returns (run_id, minutes since the
    previous main run started, or None if there was none). only_sites marks a narrower side job
    (SC-106), which must not hide a main run that has stopped."""
    with conn.cursor() as cur:
        cur.execute("SELECT EXTRACT(EPOCH FROM now() - max(started_at)) / 60 FROM scheduler_runs WHERE only_sites IS NULL")
        gap = cur.fetchone()[0]
        cur.execute("INSERT INTO scheduler_runs (only_sites) VALUES (%s) RETURNING id", (only_sites,))
        run_id = cur.fetchone()[0]
        cur.execute("DELETE FROM scheduler_runs WHERE started_at < now() - interval '30 days'")
    return run_id, (float(gap) if gap is not None else None)


def minutes_since_main_run(conn):
    """Minutes since the last main run started, or None if there is none."""
    with conn.cursor() as cur:
        cur.execute("SELECT EXTRACT(EPOCH FROM now() - max(started_at)) / 60 FROM scheduler_runs WHERE only_sites IS NULL")
        minutes = cur.fetchone()[0]
    return float(minutes) if minutes is not None else None


def minutes_since_run_of(conn, only_sites):
    """Minutes since the side job for these sites last finished a run, or None if it never has."""
    with conn.cursor() as cur:
        cur.execute("SELECT EXTRACT(EPOCH FROM now() - max(finished_at)) / 60 FROM scheduler_runs WHERE only_sites = %s",
                    (only_sites,))
        minutes = cur.fetchone()[0]
    return float(minutes) if minutes is not None else None


def quiet_next_workday_read(conn):
    """SC-106: the next read of each Workday board stores what is there without alerting anyone (discovered boards count
    as never scanned; core ones get the 'rescan' mark), and the pause is lifted. Caller commits. Returns (discovered, core)."""
    with conn.cursor() as cur:
        cur.execute("UPDATE companies SET full_ingest_at = NULL WHERE ats_type = 'workday' AND tier IN ('hot', 'cold')")
        discovered = cur.rowcount
        cur.execute("UPDATE companies SET scan_marker = 'rescan' WHERE ats_type = 'workday' AND tier = 'core'")
        core = cur.rowcount
        cur.execute("DELETE FROM ats_cooloff WHERE ats = 'workday'")
    return discovered, core


def finish_scheduler_run(conn, run_id):
    with conn.cursor() as cur:
        cur.execute("UPDATE scheduler_runs SET finished_at = now() WHERE id = %s", (run_id,))


def save_run_requests(conn, run_id, rows):
    """SC-100: one row per site for this run. Saving twice replaces the numbers."""
    names = ("requests", "refused_429", "refused_403", "retries", "paused", "boards_asked", "boards_skipped")
    with conn.cursor() as cur:
        for ats, row in rows.items():
            cur.execute(
                f"""INSERT INTO ats_run_requests (run_id, ats, {", ".join(names)})
                    VALUES (%s, %s, {", ".join(["%s"] * len(names))})
                    ON CONFLICT (run_id, ats) DO UPDATE SET {", ".join(f"{n} = EXCLUDED.{n}" for n in names)}""",
                [run_id, ats] + [row[n] for n in names])


def get_requests_by_site(conn, hours):
    """SC-100: totals per site for runs started in the last `hours`. Returns (runs, runs without counts, rows)."""
    with conn.cursor() as cur:
        cur.execute("""SELECT count(*), count(*) FILTER (WHERE NOT EXISTS
                           (SELECT 1 FROM ats_run_requests q WHERE q.run_id = r.id))
                       FROM scheduler_runs r WHERE r.started_at > now() - make_interval(hours => %s)""", (hours,))
        runs, without = cur.fetchone()
        cur.execute("""SELECT q.ats, count(*), count(*) FILTER (WHERE q.paused),
                           count(*) FILTER (WHERE q.boards_skipped > 0), sum(q.requests), sum(q.refused_429),
                           sum(q.refused_403), sum(q.retries), sum(q.boards_asked), sum(q.boards_skipped)
                       FROM ats_run_requests q JOIN scheduler_runs r ON r.id = q.run_id
                       WHERE r.started_at > now() - make_interval(hours => %s)
                       GROUP BY q.ats ORDER BY q.ats""", (hours,))
        names = ("ats", "runs", "paused", "partway", "requests", "refused_429", "refused_403", "retries",
                 "boards_asked", "boards_skipped")
        rows = [dict(zip(names, r)) for r in cur.fetchall()]
    return runs, without, rows


# --- web push (SC-94) ---------------------------------------------------------
PUSH_DEVICES_PER_PERSON = 10


def save_push_subscription(conn, user_id, endpoint, p256dh, auth, device):
    """Turn alerts on for one browser. The same browser signed in as someone else moves to them. A person keeps their
    newest PUSH_DEVICES_PER_PERSON devices. Caller commits."""
    with conn.cursor() as cur:
        cur.execute("""INSERT INTO push_subscriptions (user_id, endpoint, p256dh, auth, device) VALUES (%s, %s, %s, %s, %s)
                       ON CONFLICT (endpoint) DO UPDATE SET p256dh = EXCLUDED.p256dh, auth = EXCLUDED.auth,
                           device = EXCLUDED.device, user_id = EXCLUDED.user_id,
                           created_at = CASE WHEN push_subscriptions.user_id = EXCLUDED.user_id
                                             THEN push_subscriptions.created_at ELSE now() END""",
                    (user_id, endpoint, p256dh, auth, device))
        cur.execute("""DELETE FROM push_subscriptions WHERE user_id = %s AND id NOT IN (
                           SELECT id FROM push_subscriptions WHERE user_id = %s ORDER BY created_at DESC, id DESC LIMIT %s)""",
                    (user_id, user_id, PUSH_DEVICES_PER_PERSON))


def get_push_subscriptions(conn, user_id):
    with conn.cursor() as cur:
        cur.execute("""SELECT id, endpoint, p256dh, auth, device, created_at FROM push_subscriptions
                       WHERE user_id = %s ORDER BY created_at DESC, id DESC""", (user_id,))
        names = ("id", "endpoint", "p256dh", "auth", "device", "created_at")
        return [dict(zip(names, row)) for row in cur.fetchall()]


def delete_push_subscription(conn, user_id, subscription_id):
    """Turn one of this person's own devices off. Caller commits."""
    with conn.cursor() as cur:
        cur.execute("DELETE FROM push_subscriptions WHERE id = %s AND user_id = %s", (subscription_id, user_id))


def delete_all_push_subscriptions(conn, user_id):
    """Sign out everywhere: no device of this person's keeps getting alerts. Caller commits."""
    with conn.cursor() as cur:
        cur.execute("DELETE FROM push_subscriptions WHERE user_id = %s", (user_id,))


def delete_push_endpoint(conn, endpoint):
    """The push service says this subscription no longer exists. Caller commits."""
    with conn.cursor() as cur:
        cur.execute("DELETE FROM push_subscriptions WHERE endpoint = %s", (endpoint,))


def get_push_subscriptions_by_user(conn):
    """{user_id: [subscription]} for everyone whose access has not been removed."""
    with conn.cursor() as cur:
        cur.execute("""SELECT s.user_id, s.endpoint, s.p256dh, s.auth FROM push_subscriptions s
                       JOIN users u ON u.id = s.user_id WHERE u.revoked_at IS NULL ORDER BY s.user_id, s.id""")
        out = {}
        for user_id, endpoint, p256dh, auth in cur.fetchall():
            out.setdefault(user_id, []).append({"endpoint": endpoint, "p256dh": p256dh, "auth": auth})
        return out


def count_alert_emails_today(conn):
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM alert_emails WHERE sent_at > now() - interval '24 hours'")
        return cur.fetchone()[0]


def record_alert_email(conn, user_id):
    with conn.cursor() as cur:
        cur.execute("INSERT INTO alert_emails (user_id) VALUES (%s)", (user_id,))


def users_emailed_within(conn, hours):
    with conn.cursor() as cur:
        cur.execute("SELECT DISTINCT user_id FROM alert_emails WHERE sent_at > now() - %s * interval '1 hour'", (hours,))
        return {row[0] for row in cur.fetchall()}


def queue_alert_email(conn, user_id, postings):
    """Hold these roles for the person's next email."""
    with conn.cursor() as cur:
        for posting in postings:
            cur.execute("INSERT INTO alert_email_queue (user_id, posting) VALUES (%s, %s)",
                        (user_id, psycopg2.extras.Json(posting, dumps=lambda v: json.dumps(v, default=float))))


def get_queued_alert_emails(conn, max_age_hours=24):
    """{user_id: (address, [row ids], [postings])}. Forgets roles held too long (they are on the dashboard) and anything
    held for a removed person."""
    with conn.cursor() as cur:
        cur.execute("""DELETE FROM alert_email_queue q USING users u WHERE u.id = q.user_id
                       AND (u.revoked_at IS NOT NULL OR q.queued_at < now() - %s * interval '1 hour')""", (max_age_hours,))
        cur.execute("""SELECT q.id, q.user_id, u.email, q.posting FROM alert_email_queue q
                       JOIN users u ON u.id = q.user_id ORDER BY q.user_id, q.id""")
        out = {}
        for row_id, user_id, email, posting in cur.fetchall():
            entry = out.setdefault(user_id, (email, [], []))
            entry[1].append(row_id)
            entry[2].append(posting)
        return out


def clear_queued_alert_emails(conn, user_id):
    """Alerts are on for a device now: nothing waits for an email any more. Caller commits."""
    with conn.cursor() as cur:
        cur.execute("DELETE FROM alert_email_queue WHERE user_id = %s", (user_id,))


def delete_queued_alert_emails(conn, ids):
    if ids:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM alert_email_queue WHERE id = ANY(%s)", (list(ids),))


def get_testers_for_switch(conn):
    """SC-94: every active account except the owner's, with its ntfy channel and how many devices have alerts on."""
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute("""SELECT u.id, u.ntfy_topic, u.ntfy_off,
                              (SELECT count(*) FROM push_subscriptions s WHERE s.user_id = u.id) AS devices
                       FROM users u WHERE u.revoked_at IS NULL AND NOT u.is_owner ORDER BY u.id""")
        return cur.fetchall()


def set_ntfy_off(conn, user_ids, off):
    with conn.cursor() as cur:
        cur.execute("UPDATE users SET ntfy_off = %s WHERE id = ANY(%s) AND NOT is_owner", (off, list(user_ids)))


# --- company directory (SC-45b) ---------------------------------------------------

def add_company_if_absent(conn, name, ats_type, ats_identifier):
    """Find or create a directory entry. Returns (company_id, created).

    Matches case-insensitively on the identifier (Ashby slugs differ only by
    case across sources - 'workhuman' vs 'Workhuman' are the same board), and
    never renames an existing company, unlike upsert_company.
    """
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id FROM companies WHERE ats_type = %s AND lower(ats_identifier) = lower(%s)",
            (ats_type, ats_identifier),
        )
        row = cur.fetchone()
        if row:
            return row[0], False
        cur.execute(
            """
            INSERT INTO companies (name, ats_type, ats_identifier) VALUES (%s, %s, %s)
            ON CONFLICT (ats_type, ats_identifier) DO NOTHING RETURNING id
            """,
            (name, ats_type, ats_identifier),
        )
        row = cur.fetchone()
        if row:
            return row[0], True
        cur.execute("SELECT id FROM companies WHERE ats_type = %s AND ats_identifier = %s", (ats_type, ats_identifier))
        return cur.fetchone()[0], False


# --- discovered boards: lean, batched bookkeeping (SC-49) ---------------------------



def record_tail_scan_results(conn, ok_ids, failed_ids, first_scan_ids, empty_ids=()):
    """One round of batched health bookkeeping for a run's worth of discovered boards, instead
    of ~6 queries per board. ok = fetched fine; failed = request error (counted, never alerted
    per board - a few thousand boards means some are always down). first_scan_ids are marked
    scanned so later new design roles can alert."""
    with conn.cursor() as cur:
        touched = list(set(ok_ids) | set(failed_ids) | set(empty_ids))
        if touched:
            cur.execute(
                "INSERT INTO source_health (company_id) SELECT unnest(%s::int[]) ON CONFLICT (company_id) DO NOTHING",
                (touched,),
            )
        if ok_ids:
            cur.execute(
                """
                UPDATE source_health
                SET last_success_at = now(), last_checked_at = now(), consecutive_failures = 0,
                    consecutive_zero_results = 0, status = 'healthy'
                WHERE company_id = ANY(%s)
                """,
                (list(ok_ids),),
            )
        if empty_ids:
            # Returned nothing: leave success/failure state alone, but note it was checked so it
            # doesn't sit at the front of the queue forever.
            cur.execute("UPDATE source_health SET last_checked_at = now() WHERE company_id = ANY(%s)", (list(empty_ids),))
        if failed_ids:
            cur.execute(
                """
                UPDATE source_health
                SET last_checked_at = now(), consecutive_failures = consecutive_failures + 1,
                    status = CASE WHEN consecutive_failures + 1 >= %s THEN 'degraded' ELSE status END
                WHERE company_id = ANY(%s)
                """,
                (FAILURE_THRESHOLD * 8, list(failed_ids)),
            )
        if first_scan_ids:
            cur.execute("UPDATE companies SET full_ingest_at = now() WHERE id = ANY(%s)", (list(first_scan_ids),))


def get_wide_scanned_ids(conn, company_ids):
    """Which of these boards have had their first wide scan (SC-51 slice 2b), as a set of company ids.
    Also reads wide_requested_at, so the query fails (and the feature switches itself off) unless the
    whole slice-3 schema is there."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, wide_requested_at FROM companies WHERE wide_scan_at IS NOT NULL AND id = ANY(%s)",
            (list(company_ids),),
        )
        return {r[0] for r in cur.fetchall()}


def get_db_now(conn):
    """The database's clock: one clock for "when did the run load everyone's settings" and "when was a
    catch-up requested", whichever machine each ran on. clock_timestamp(), not now(): now() is the start of
    the transaction, so two things in one transaction would tie."""
    with conn.cursor() as cur:
        cur.execute("SELECT clock_timestamp()")
        return cur.fetchone()[0]


def get_ats_cooloffs(conn):
    """{ats: {"active": bool, "level": int, "minutes_left": int, "alerted_hours": float or None}} for every ATS with a cool-off
    row. A row whose time has passed is "not active" (ask it again) but stays, so a second refusal pauses it for longer.
    alerted_hours is how long ago this block was last announced (None: never)."""
    with conn.cursor() as cur:
        cur.execute("""SELECT ats, until_at > now(), level, GREATEST(EXTRACT(EPOCH FROM until_at - now()) / 60, 0),
                              EXTRACT(EPOCH FROM now() - alerted_at) / 3600 FROM ats_cooloff""")
        return {ats: {"active": bool(active), "level": level, "minutes_left": int(left),
                      "alerted_hours": float(ago) if ago is not None else None}
                for ats, active, level, left, ago in cur.fetchall()}


def save_ats_cooloff(conn, ats, level, minutes, alerted=False):
    """Pause `ats` for `minutes` from now. `alerted` records that this block was announced just now (otherwise the time
    it was last announced is kept)."""
    with conn.cursor() as cur:
        cur.execute(
            """INSERT INTO ats_cooloff (ats, until_at, level, alerted_at)
               VALUES (%s, now() + make_interval(mins => %s), %s, CASE WHEN %s THEN now() END)
               ON CONFLICT (ats) DO UPDATE SET until_at = EXCLUDED.until_at, level = EXCLUDED.level, updated_at = now(),
                   alerted_at = CASE WHEN %s THEN now() ELSE ats_cooloff.alerted_at END""",
            (ats, minutes, level, alerted, alerted))


def clear_ats_cooloff(conn, ats):
    with conn.cursor() as cur:
        cur.execute("DELETE FROM ats_cooloff WHERE ats = %s", (ats,))


def mark_wide_scanned(conn, company_ids, settings_loaded_at=None):
    """Record that these boards have had their first wide scan: from now on a new wanted role alerts.
    Skipped for a board asked for a catch-up after `settings_loaded_at`: this run's picture of what people
    want was out of date for it, so it stays due and the next run does the quiet catch-up."""
    if company_ids:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE companies SET wide_scan_at = now()
                WHERE id = ANY(%s) AND (%s::timestamptz IS NULL OR wide_requested_at IS NULL OR wide_requested_at <= %s)
                """,
                (list(company_ids), settings_loaded_at, settings_loaded_at),
            )


def request_wide_catch_up(conn):
    """Ask every discovered board for another quiet first-style scan, because someone's settings now let in
    roles that were not stored. Returns how many boards were asked. Caller commits."""
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE companies SET wide_scan_at = NULL, wide_requested_at = clock_timestamp()
            WHERE tier IN ('hot', 'cold')
            """
        )
        return cur.rowcount


def promote_hot_boards(conn):
    """A cold board that now has a design role becomes hot (scanned every run). Returns how many."""
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE companies c SET tier = 'hot'
            WHERE c.tier = 'cold' AND EXISTS (SELECT 1 FROM postings p WHERE p.company_id = c.id AND p.is_design)
            """
        )
        return cur.rowcount


def get_open_posting_hashes(conn, company_ids):
    """{company_id: {ats_posting_id: content_hash}} for these companies' open postings, in one
    query - lets the scanner skip every database call for a board whose roles haven't changed."""
    result = {}
    with conn.cursor() as cur:
        cur.execute(
            "SELECT company_id, ats_posting_id, content_hash FROM postings WHERE status = 'open' AND company_id = ANY(%s)",
            (list(company_ids),),
        )
        for cid, ats_id, h in cur.fetchall():
            result.setdefault(cid, {})[ats_id] = h
    return result


def set_scan_markers(conn, markers):
    """Store each board's latest change marker ({company_id: marker}; None clears it)."""
    if not markers:
        return
    with conn.cursor() as cur:
        psycopg2.extras.execute_values(
            cur,
            "UPDATE companies c SET scan_marker = v.marker FROM (VALUES %s) AS v(id, marker) WHERE c.id = v.id",
            [(cid, m) for cid, m in markers.items()],
            template="(%s::int, %s::text)",
        )


# --- SC-72 slice 2: tailoring ------------------------------------------------------------------------------------

def get_resume_structure(conn, user_id):
    """(structure, resume's uploaded_at) for this person's resume, or None when it has not been read yet or the file has
    been replaced since (then it must be read again)."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT s.structure, r.uploaded_at FROM resume_structures s
            JOIN user_resumes r ON r.user_id = s.user_id AND r.uploaded_at = s.source_uploaded_at
            WHERE s.user_id = %s
            """,
            (user_id,),
        )
        row = cur.fetchone()
    return (row[0], row[1]) if row else None


def save_resume_structure(conn, user_id, structure, source_uploaded_at):
    """Keep the structure read from the resume uploaded at `source_uploaded_at`, replacing any earlier one. Caller commits."""
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO resume_structures (user_id, structure, source_uploaded_at) VALUES (%s, %s, %s)
            ON CONFLICT (user_id) DO UPDATE SET structure = EXCLUDED.structure,
                source_uploaded_at = EXCLUDED.source_uploaded_at, created_at = now()
            """,
            (user_id, psycopg2.extras.Json(structure), source_uploaded_at),
        )


def get_posting_text(conn, posting_id):
    """(description, requirements) of one open role for the tailoring call, or None."""
    with conn.cursor() as cur:
        cur.execute("SELECT COALESCE(description, ''), requirements FROM postings WHERE id = %s AND status = 'open'",
                    (posting_id,))
        row = cur.fetchone()
    return (row[0], row[1]) if row else None


def get_company_name(conn, posting_id):
    """The company's name for a posting (open or closed), or None."""
    with conn.cursor() as cur:
        cur.execute("SELECT c.name FROM postings p JOIN companies c ON c.id = p.company_id WHERE p.id = %s", (posting_id,))
        row = cur.fetchone()
    return row[0] if row else None


TAILORING_COLUMNS = ("id, posting_id, status, error_kind, source, resume_uploaded_at, changes, not_added, created_at, "
                     "want_letter, letter, letter_state, letter_at, ready_at, applied_at")


def create_tailoring(conn, user_id, posting_id, want_letter=False):
    """Start a tailoring for this person and role. Returns its id, or None when they already have one working (only one
    at a time). Caller commits."""
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO tailorings (user_id, posting_id, status, want_letter) VALUES (%s, %s, 'working', %s)
            ON CONFLICT (user_id) WHERE status = 'working' DO NOTHING RETURNING id
            """,
            (user_id, posting_id, want_letter),
        )
        row = cur.fetchone()
    return row[0] if row else None


def finish_tailoring(conn, tailoring_id, *, status, error_kind=None, source=None, resume_uploaded_at=None,
                     changes=None, not_added=None, rejected=0, letter_state=None):
    """Close a working tailoring as ready or error (a ready one starts with its letter 'writing' when one was asked for). Does nothing (returns False) if it was cancelled or removed
    meanwhile, so a cancelled one never comes back. Caller commits."""
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE tailorings SET status = %s, error_kind = %s, source = %s, resume_uploaded_at = %s, changes = %s,
                   not_added = %s, rejected = %s, letter_state = %s, letter_at = now(), finished_at = now()
            WHERE id = %s AND status = 'working'
            """,
            (status, error_kind,
             psycopg2.extras.Json(source) if source is not None else None, resume_uploaded_at,
             psycopg2.extras.Json(changes) if changes is not None else None,
             psycopg2.extras.Json(not_added) if not_added is not None else None,
             rejected, letter_state, tailoring_id),
        )
        return cur.rowcount > 0


def cancel_tailoring(conn, user_id, tailoring_id):
    """Cancel this person's working tailoring. Returns its posting id (also for one already finished or cancelled), or
    None when it is not theirs. Caller commits."""
    with conn.cursor() as cur:
        cur.execute("UPDATE tailorings SET status = 'cancelled', finished_at = now() "
                    "WHERE id = %s AND user_id = %s AND status = 'working'", (tailoring_id, user_id))
        cur.execute("SELECT posting_id FROM tailorings WHERE id = %s AND user_id = %s", (tailoring_id, user_id))
        row = cur.fetchone()
    return row[0] if row else None


def get_tailoring(conn, user_id, tailoring_id, for_update=False):
    """One of this person's tailorings as a dict, or None."""
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(
            "SELECT " + TAILORING_COLUMNS + " FROM tailorings WHERE id = %s AND user_id = %s" + (" FOR UPDATE" if for_update else ""),
            (tailoring_id, user_id),
        )
        return cur.fetchone()


def latest_tailoring(conn, user_id, posting_id):
    """This person's newest working or ready tailoring for a role (a dict as get_tailoring gives), or None."""
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(
            """
            SELECT """ + TAILORING_COLUMNS + """
            FROM tailorings WHERE user_id = %s AND posting_id = %s AND status IN ('working', 'ready')
            ORDER BY created_at DESC, id DESC LIMIT 1
            """,
            (user_id, posting_id),
        )
        return cur.fetchone()


def expire_stale_tailorings(conn, user_id, minutes=5):
    """A tailoring (or a letter) still working after this long lost its worker (a restart): close it as an error so the
    person can try again. Caller commits."""
    with conn.cursor() as cur:   # both in one round trip: this runs every time a panel opens
        cur.execute("UPDATE tailorings SET letter_state = 'error', letter_at = now() "
                    "WHERE user_id = %s AND letter_state = 'writing' AND letter_at < now() - %s * interval '1 minute'; "
                    "UPDATE tailorings SET status = 'error', error_kind = 'timeout', finished_at = now() "
                    "WHERE user_id = %s AND status = 'working' AND created_at < now() - %s * interval '1 minute'",
                    (user_id, minutes, user_id, minutes))


def set_change_kept(conn, user_id, tailoring_id, change_id, kept):
    """Mark one change of a ready tailoring kept or undone. Returns whether it was found. Caller commits."""
    row = get_tailoring(conn, user_id, tailoring_id, for_update=True)
    if row is None or row["status"] != "ready":
        return False
    found = False
    for change in row["changes"] or []:
        if change.get("id") == change_id:
            change["kept"], found = bool(kept), True
    if found:
        with conn.cursor() as cur:
            cur.execute("UPDATE tailorings SET changes = %s WHERE id = %s",
                        (psycopg2.extras.Json(row["changes"]), tailoring_id))
    return found


def log_tailor_call(conn, user_id, *, kind, model, input_tokens, output_tokens, cost_usd, price_version, status,
                    error_kind=None, request_id=None):
    """Record one call of the tailoring feature (every call, failed and cancelled ones too). Caller commits."""
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO tailor_calls (user_id, kind, model, input_tokens, output_tokens, cost_usd, price_version,
                                      status, error_kind, request_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (user_id, kind, model, input_tokens, output_tokens, cost_usd, price_version, status, error_kind, request_id),
        )


def begin_letter(conn, user_id, tailoring_id):
    """Mark a ready tailoring's letter as being written. False when it is not theirs, not ready, or already has a
    letter or one being written (a letter is written once; only an error can be tried again). Caller commits."""
    with conn.cursor() as cur:
        cur.execute("UPDATE tailorings SET letter_state = 'writing', letter_at = now() WHERE id = %s AND user_id = %s "
                    "AND status = 'ready' AND (letter_state IS NULL OR letter_state = 'error')", (tailoring_id, user_id))
        return cur.rowcount > 0


def finish_letter(conn, tailoring_id, letter, state):
    """Store the written letter (state 'ready') or the failure ('error'). Only a letter still being written is touched."""
    with conn.cursor() as cur:
        cur.execute("UPDATE tailorings SET letter = COALESCE(%s, letter), letter_state = %s, letter_at = now() "
                    "WHERE id = %s AND letter_state = 'writing'", (letter, state, tailoring_id))
        return cur.rowcount > 0


def save_letter(conn, user_id, tailoring_id, text):
    """The person's own edit of their letter. False when there is no letter of theirs to edit. Caller commits."""
    with conn.cursor() as cur:
        cur.execute("UPDATE tailorings SET letter = %s WHERE id = %s AND user_id = %s AND status = 'ready' "
                    "AND letter_state = 'ready'", (text, tailoring_id, user_id))
        return cur.rowcount > 0


def set_tailoring_ready(conn, user_id, tailoring_id, ready):
    """"Looks good" (ready) or "Back to the changes" (not). Returns the posting id, or None when it is not theirs or not
    a ready tailoring. Caller commits."""
    with conn.cursor() as cur:
        cur.execute("UPDATE tailorings SET ready_at = CASE WHEN %s THEN COALESCE(ready_at, now()) ELSE NULL END "
                    "WHERE id = %s AND user_id = %s AND status = 'ready' AND posting_id IS NOT NULL RETURNING posting_id",
                    (ready, tailoring_id, user_id))
        row = cur.fetchone()
    return row[0] if row else None


def tailored_among(conn, user_id, posting_ids):
    """The ids among these that this person has a tailored resume ready for (they pressed "Looks good")."""
    if not posting_ids:
        return set()
    with conn.cursor() as cur:
        cur.execute("SELECT DISTINCT posting_id FROM tailorings WHERE user_id = %s AND status = 'ready' "
                    "AND ready_at IS NOT NULL AND posting_id = ANY(%s)", (user_id, list(posting_ids)))
        return {r[0] for r in cur.fetchall()}


def keep_tailoring_with_application(conn, user_id, posting_id, applied):
    """Yes to "Did you apply?": the role's tailored files (the ready tailoring they said "Looks good" to) are saved with
    the application. Undoing the Yes lets go of them again. Caller commits."""
    with conn.cursor() as cur:
        if applied:
            cur.execute("UPDATE tailorings SET applied_at = now() WHERE id = (SELECT id FROM tailorings WHERE user_id = %s "
                        "AND posting_id = %s AND status = 'ready' AND ready_at IS NOT NULL ORDER BY created_at DESC, id DESC "
                        "LIMIT 1)", (user_id, posting_id))
        else:
            cur.execute("UPDATE tailorings SET applied_at = NULL WHERE user_id = %s AND posting_id = %s", (user_id, posting_id))


def applied_tailorings(conn, user_id):
    """{posting id: {"id", "has_letter"}} for the tailored files saved with this person's applications."""
    with conn.cursor() as cur:
        cur.execute("SELECT DISTINCT ON (posting_id) posting_id, id, letter_state = 'ready' AND COALESCE(letter, '') <> '' "
                    "FROM tailorings WHERE user_id = %s AND applied_at IS NOT NULL AND status = 'ready' AND posting_id IS NOT NULL "
                    "ORDER BY posting_id, applied_at DESC", (user_id,))
        return {r[0]: {"id": r[1], "has_letter": bool(r[2])} for r in cur.fetchall()}


CHECKIN_ANSWERS = {"heard_yes": "heard_at", "heard_no": "heard_not_yet_at", "close_no": "close_not_yet_at"}


def record_checkin(conn, user_id, posting_id, answer):
    """An answer to a check-in question on the row (SC-73): "heard_yes" (they heard back: the row then asks what they
    said), "heard_no" (Not yet to Did you hear back?) or "close_no" (Not yet to Should I close it?). Only for an
    application that is still waiting. Returns True when it was recorded. Caller commits."""
    column = CHECKIN_ANSWERS.get(answer)
    if column is None:
        return False
    with conn.cursor() as cur:
        cur.execute(f"UPDATE user_postings SET {column} = now() WHERE user_id = %s AND posting_id = %s AND applied "
                    "AND COALESCE(stage, 'waiting') = 'waiting'", (user_id, posting_id))
        return cur.rowcount == 1


def get_checkin_candidates(conn):
    """Every waiting application on a role the employer still has open, with what the collector needs to decide on a
    check-in push (checkins.push_level) and where to send it: one row per application, oldest application first."""
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(
            """
            SELECT up.user_id, up.posting_id, CASE WHEN u.ntfy_off THEN NULL ELSE u.ntfy_topic END AS ntfy_topic, u.checkin_pushed_on, c.name AS company_name, p.title,
                   COALESCE(up.stage, 'waiting') AS stage, p.status AS posting_status,
                   up.heard_at, up.heard_not_yet_at, up.close_not_yet_at, up.checkin_pushes,
                   (SELECT max(e.created_at) FROM user_events e
                     WHERE e.user_id = up.user_id AND e.posting_id = up.posting_id AND e.event_type = 'applied') AS applied_at
            FROM user_postings up
            JOIN users u ON u.id = up.user_id
            JOIN postings p ON p.id = up.posting_id
            JOIN companies c ON c.id = p.company_id
            WHERE up.applied AND COALESCE(up.stage, 'waiting') = 'waiting' AND p.status = 'open'
              AND u.revoked_at IS NULL AND up.checkin_pushes < 3
              AND (NOT u.ntfy_off OR EXISTS (SELECT 1 FROM push_subscriptions s WHERE s.user_id = u.id))
            ORDER BY up.user_id, up.posting_id
            """
        )
        return cur.fetchall()


def mark_checkins_pushed(conn, user_id, levels, today):
    """After a check-in push went out: each job's push count becomes the level it was sent for, and this person's one
    push for `today` (a date in Central) is used. `levels` is {posting_id: level}. Caller commits."""
    with conn.cursor() as cur:
        for posting_id, level in levels.items():
            cur.execute("UPDATE user_postings SET checkin_pushes = GREATEST(checkin_pushes, %s) "
                        "WHERE user_id = %s AND posting_id = %s", (level, user_id, posting_id))
        cur.execute("UPDATE users SET checkin_pushed_on = %s WHERE id = %s", (today, user_id))


def mark_checkin_tried(conn, user_id, today):
    """Use up this person's one check-in push for `today` without counting it as sent: it is offered again tomorrow."""
    with conn.cursor() as cur:
        cur.execute("UPDATE users SET checkin_pushed_on = %s WHERE id = %s", (today, user_id))


def has_tailored(conn, user_id):
    """True once this person has ever had a tailoring written (the call rows stay when a tailoring is deleted)."""
    with conn.cursor() as cur:
        cur.execute("SELECT EXISTS (SELECT 1 FROM tailor_calls WHERE user_id = %s AND kind = 'tailor')", (user_id,))
        return bool(cur.fetchone()[0])


def tailor_usage(conn, user_id):
    """(this person's finished tailorings this month, everyone's tailoring spend this month in dollars), UTC months."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT count(*) FILTER (WHERE user_id = %s AND kind = 'tailor' AND status = 'ok'), COALESCE(sum(cost_usd), 0)
            FROM tailor_calls WHERE created_at >= date_trunc('month', now())
            """,
            (user_id,),
        )
        mine, spend = cur.fetchone()
    return mine, float(spend)


def count_recent_access_requests(conn, minutes):
    """New requests saved in the last `minutes` (SC-85's site-wide cap)."""
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM access_requests WHERE created_at > now() - make_interval(mins => %s)", (minutes,))
        return cur.fetchone()[0]


def add_access_request(conn, email):
    """Save one request to join. An address already there is left exactly as it is, whatever its status."""
    with conn.cursor() as cur:
        cur.execute("INSERT INTO access_requests (email) VALUES (%s) ON CONFLICT (email) DO NOTHING", (email,))
