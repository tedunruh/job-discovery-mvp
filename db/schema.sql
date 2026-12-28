-- Job Discovery MVP schema (Postgres)

-- ats_identifier's format depends on ats_type. Verify each one before relying
-- on it - board tokens don't always match the company's public name:
--
--   greenhouse: board token, e.g. "figma"
--               https://boards-api.greenhouse.io/v1/boards/{ats_identifier}/jobs
--   lever:      company slug, e.g. "palantir"
--               https://api.lever.co/v0/postings/{ats_identifier}?mode=json
--   ashby:      org slug, e.g. "notion"
--               https://api.ashbyhq.com/posting-api/job-board/{ats_identifier}
--   workday:    "{tenant}.{instance}/{site}", e.g. "workhuman.wd1/WorkhumanCareers"
--               Unlike the other four, there's no guessable URL pattern - tenant,
--               instance (wd1/wd3/wd5/...), and site vary per company and can
--               change over time (tenants get migrated between instances). Find
--               them by opening the company's Workday careers page, opening
--               browser devtools' Network tab, and reading them off a request to
--               .../wday/cxs/<tenant>/<site>/jobs. Also note: Workday's public API
--               only exposes a relative posted date ("Posted 3 Days Ago"), so
--               ats_posted_at for Workday postings is day-precision at best -
--               less accurate than the other four collectors.
--   workable:   account slug, e.g. "airhelp"
--               https://apply.workable.com/api/v1/widget/accounts/{ats_identifier}
--               Gives a real published_on date (day precision, no time) - more
--               reliable than Workday's relative text, though still less precise
--               than greenhouse/lever/ashby's full timestamps. Watch for accounts
--               that are recruiting agencies/talent marketplaces rather than a
--               single company (e.g. one account with 2000+ jobs across many
--               employers) - skip those, they're not what this directory is for.
CREATE TABLE IF NOT EXISTS companies (
    id SERIAL PRIMARY KEY,
    name TEXT NOT NULL,
    ats_type TEXT NOT NULL CHECK (ats_type IN ('greenhouse', 'lever', 'ashby', 'workday', 'workable')),
    ats_identifier TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (ats_type, ats_identifier)
);

CREATE TABLE IF NOT EXISTS postings (
    id SERIAL PRIMARY KEY,
    company_id INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    ats_posting_id TEXT NOT NULL,
    title TEXT NOT NULL,
    location TEXT,
    remote_type TEXT,
    url TEXT NOT NULL,
    ats_posted_at TIMESTAMPTZ,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed')),
    raw_json JSONB,
    first_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- applied/linkedin_seen_at live in user_postings, not here - a posting
    -- isn't user-specific, but whether *you* applied to it is.
    -- days_ahead_of_linkedin is computed at query time (see get_open_postings) rather
    -- than stored: a generated column can't use a timezone-dependent ::date cast.
    -- dedupe on the ATS's own stable posting id, not title/url (those drift)
    UNIQUE (company_id, ats_posting_id)
);

CREATE INDEX IF NOT EXISTS idx_postings_first_seen ON postings (first_seen_at DESC);
CREATE INDEX IF NOT EXISTS idx_postings_status ON postings (status);

-- Per-company collector health, one row per company. 'isolated' is sticky and
-- only cleared by manual review (see db.reset_source_health) - a source coming
-- back non-zero on its own doesn't prove a schema issue is actually fixed.
CREATE TABLE IF NOT EXISTS source_health (
    company_id INTEGER PRIMARY KEY REFERENCES companies(id) ON DELETE CASCADE,
    last_success_at TIMESTAMPTZ,
    last_checked_at TIMESTAMPTZ,
    consecutive_failures INTEGER NOT NULL DEFAULT 0,
    consecutive_zero_results INTEGER NOT NULL DEFAULT 0,
    typical_posting_count DOUBLE PRECISION,
    status TEXT NOT NULL DEFAULT 'healthy' CHECK (status IN ('healthy', 'degraded', 'isolated'))
);

-- --- Multi-tenancy foundation (Sprint 1, Story 2) ---
-- Stage A (schema + data migration) and Stage B (app layer cutover) are both
-- done: the dashboard and scraper now read/write through these tables,
-- hardcoded to one user's id pending auth (dashboard/app.py CURRENT_USER_ID).
-- Auth and hosting are still separate later stages.

CREATE TABLE IF NOT EXISTS users (
    id SERIAL PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    ntfy_topic TEXT NOT NULL UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- NULL until the user completes the one-time role-interest wizard
    -- (dashboard/app.py redirects here on first post-login dashboard visit).
    onboarded_at TIMESTAMPTZ
);

-- Which coarse role categories (see role_categories.py) a user wants to see.
-- No rows = no preference set = show everything (same convention as an
-- empty/unset filter elsewhere in the app, e.g. Remote US only unchecked).
CREATE TABLE IF NOT EXISTS user_role_interests (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    category TEXT NOT NULL,
    PRIMARY KEY (user_id, category)
);

-- Single-use, expiring magic-link tokens. A row per requested link, not per
-- user - keeps history and makes "used_at IS NULL AND expires_at > now()"
-- the entire validity check.
CREATE TABLE IF NOT EXISTS magic_links (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at TIMESTAMPTZ NOT NULL,
    used_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Server-side login sessions (SC-43). The browser holds a random token; only its
-- sha256 is stored, so a DB leak can't be replayed as live sessions. Server-side
-- (not a signed cookie) so revoking a tester deletes their rows and logs them
-- out everywhere. expires_at slides forward on use (see dashboard/app.py).
CREATE TABLE IF NOT EXISTS user_sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS user_sessions_user_id_idx ON user_sessions (user_id);

-- Lightweight engagement log (SC-19): append-only, one row per event. Types:
-- sign_in (magic link redeemed), visit (dashboard loaded), opened (clicked a
-- posting's link), opened_alert (tapped a push notification, SC-55), applied (marked a posting applied).
-- posting_id is set for opened/opened_alert/applied. No analytics layer - scripts/engagement.py reads it directly.
CREATE TABLE IF NOT EXISTS user_events (
    id BIGSERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    event_type TEXT NOT NULL,
    posting_id INTEGER REFERENCES postings(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS user_events_user_created_idx ON user_events (user_id, created_at DESC);

-- One row per collector run (SC-31). Lets a run notice that the *previous* one was
-- long ago - the only way to detect a missed schedule from inside the job.
CREATE TABLE IF NOT EXISTS scheduler_runs (
    id BIGSERIAL PRIMARY KEY,
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ
);

-- NO LONGER USED (SC-45b): every user now sees, and is alerted about, every company in
-- the directory; their role profile is what narrows the list. Kept so old data isn't
-- destroyed; safe to drop later.
-- Which companies a user tracks. companies stays the shared directory -
-- verified ATS identifiers benefit every user, not duplicated per user.
CREATE TABLE IF NOT EXISTS user_companies (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    company_id INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    added_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, company_id)
);

-- Per-user relevance on a shared posting: applied/linkedin_seen_at move here
-- from postings (that table stays global - a posting isn't user-specific).
-- notified_at is new: not used yet, reserved for the per-user notification
-- fan-out stage.
CREATE TABLE IF NOT EXISTS user_postings (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    posting_id INTEGER NOT NULL REFERENCES postings(id) ON DELETE CASCADE,
    applied BOOLEAN NOT NULL DEFAULT false,
    linkedin_seen_at TIMESTAMPTZ,
    notified_at TIMESTAMPTZ,
    PRIMARY KEY (user_id, posting_id)
);

-- ---------------------------------------------------------------------------
-- SC-45a: all roles. Additive migrations (safe to re-run).
-- ---------------------------------------------------------------------------

-- postings now holds every role a tracked company lists, not just design ones.
-- is_design = passed collectors.filters.is_design_role at ingest. Rows that
-- predate this column were all design roles, so they're backfilled true.
-- content_hash lets the collector skip rewriting postings that haven't changed.
ALTER TABLE postings ADD COLUMN IF NOT EXISTS is_design BOOLEAN NOT NULL DEFAULT false;
ALTER TABLE postings ADD COLUMN IF NOT EXISTS content_hash TEXT;
UPDATE postings SET is_design = true WHERE content_hash IS NULL AND is_design = false;

-- NULL until the first full (all-roles) ingest of this company has run. That
-- run is "silent" for non-design roles: it fills the table without notifying
-- anyone, otherwise ~every existing posting would look new.
ALTER TABLE companies ADD COLUMN IF NOT EXISTS full_ingest_at TIMESTAMPTZ;

-- Per-user keyword profile for non-design roles: a posting outside design shows
-- up (and alerts) only if its title contains one of these words/phrases.
-- No keywords = design roles only, exactly as before. SC-46 will fill this from
-- a resume; until then users type them in.
CREATE TABLE IF NOT EXISTS user_role_keywords (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    keyword TEXT NOT NULL,
    PRIMARY KEY (user_id, keyword)
);

-- ---------------------------------------------------------------------------
-- SC-49: scale scanning to discovered boards. Additive migrations (safe to re-run).
-- ---------------------------------------------------------------------------

-- How a company is scanned:
--   core - the original watched companies: every role stored, scanned every run
--   hot  - discovered boards that have (had) a design role: design roles only, every run
--   cold - discovered boards with none yet: design roles only, in a rotating slice
--          (each scanned about every 4 hours) - a board that posts one becomes hot
--   off  - kill switch: never scanned
ALTER TABLE companies ADD COLUMN IF NOT EXISTS tier TEXT NOT NULL DEFAULT 'core';
DO $$ BEGIN
    ALTER TABLE companies ADD CONSTRAINT companies_tier_check CHECK (tier IN ('core', 'hot', 'cold', 'off'));
EXCEPTION WHEN duplicate_object THEN NULL; END $$;
CREATE INDEX IF NOT EXISTS idx_companies_tier ON companies (tier);

-- The person's Work type preference, so alerts follow the same parameters as the dashboard.
-- NULL = never chosen (the app default applies: Remote); empty = Any.
ALTER TABLE users ADD COLUMN IF NOT EXISTS work_types TEXT[];

-- Rippling (ats.rippling.com/<slug>/jobs) joins the supported platforms. The original column
-- CHECK is replaced; safe to re-run.
ALTER TABLE companies DROP CONSTRAINT IF EXISTS companies_ats_type_check;
ALTER TABLE companies ADD CONSTRAINT companies_ats_type_check
    CHECK (ats_type IN ('greenhouse', 'lever', 'ashby', 'workday', 'workable', 'rippling'));

-- Change marker for platforms with no cheap "what's new" feed (Workday: its search is ordered
-- by relevance, not date). The scanner stores a cheap fingerprint of a board here and only does
-- a full paged scan when it changes (plus a periodic forced one). NULL = never scanned.
ALTER TABLE companies ADD COLUMN IF NOT EXISTS scan_marker TEXT;

-- ---------------------------------------------------------------------------
-- SC-46: profiles (target titles, level, skills). Additive migrations (safe to re-run).
-- ---------------------------------------------------------------------------

-- One row per person once they have a profile. Until then the old role categories and keywords
-- (user_role_interests / user_role_keywords) still decide what they see and are alerted about;
-- scripts/convert_profiles.py creates the row from them. NULL level = every level.
-- alerts_started_at: NULL = alerts off (the person hasn't pressed "start watching").
-- alerts_paused_at: NULL = not paused. version goes up on every save.
CREATE TABLE IF NOT EXISTS user_profiles (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    level TEXT CHECK (level IN ('mid', 'senior', 'staff', 'principal', 'lead_manager')),
    one_level_up BOOLEAN NOT NULL DEFAULT false,
    country TEXT NOT NULL DEFAULT 'US',
    city TEXT,
    alerts_started_at TIMESTAMPTZ,
    alerts_paused_at TIMESTAMPTZ,
    version INTEGER NOT NULL DEFAULT 1,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Target titles and skills. source says where the value came from; 'converted' = made from the
-- person's old role categories and keywords.
CREATE TABLE IF NOT EXISTS user_profile_items (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('title', 'skill')),
    value TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'typed' CHECK (source IN ('resume', 'typed', 'suggested', 'converted')),
    PRIMARY KEY (user_id, kind, value)
);

-- ---------------------------------------------------------------------------
-- SC-46 step 3: resume upload and reading. Additive migrations (safe to re-run).
-- ---------------------------------------------------------------------------

-- The one-line reason Scout gave for the level it read from a resume (shown under the level card).
ALTER TABLE user_profiles ADD COLUMN IF NOT EXISTS level_note TEXT;

-- The resume file, one per person. Deleting it (from the profile screen) removes the row;
-- the person's saved profile fields stay. Neon keeps a few hours of history (restore window).
CREATE TABLE IF NOT EXISTS user_resumes (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    content BYTEA NOT NULL,
    size_bytes INTEGER NOT NULL,
    uploaded_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- One row per call to the model that reads a resume, including failed ones: who, which model, tokens,
-- and what it cost. cost_usd is computed from price_version's rates when the call is made, so a later
-- price change doesn't rewrite history. result holds the fields it read until the person saves or
-- deletes their resume; deleting the resume nulls it. No resume text is kept here.
CREATE TABLE IF NOT EXISTS resume_parses (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    model TEXT NOT NULL,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd NUMERIC(10, 6) NOT NULL DEFAULT 0,
    price_version TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('ok', 'error')),
    error_kind TEXT,
    request_id TEXT,
    result JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_resume_parses_user_month ON resume_parses (user_id, created_at DESC);

-- ---------------------------------------------------------------------------
-- SC-51: job descriptions for gate-passers. Additive migrations (safe to re-run).
-- ---------------------------------------------------------------------------

-- Plain text (HTML stripped, capped at 20,000 characters), fetched once for a role that passes at least one
-- person's gate (title, level, location, work type). NULL = not fetched. Text is cleared a while after a role
-- closes (db.clear_closed_descriptions) so storage stays small. The raw payload is not kept for this.
ALTER TABLE postings ADD COLUMN IF NOT EXISTS description TEXT;
ALTER TABLE postings ADD COLUMN IF NOT EXISTS description_fetched_at TIMESTAMPTZ;

-- SC-51 slice 2b: discovered boards also store the non-design roles that pass someone's gate. NULL = this board
-- has not had its first wide scan yet: that scan stores such roles silently (no alerts for roles that were
-- already open), then sets this. Setting it back to NULL asks for another silent catch-up (e.g. when a
-- profile widens what is wanted).
ALTER TABLE companies ADD COLUMN IF NOT EXISTS wide_scan_at TIMESTAMPTZ;

-- SC-51 slice 3: when this board was last asked for a catch-up (a person's settings widened what is wanted).
-- A collector run only marks a board wide-scanned if that run loaded everyone's settings after this time, so a
-- run already in flight cannot cancel a request made while it was running.
ALTER TABLE companies ADD COLUMN IF NOT EXISTS wide_requested_at TIMESTAMPTZ;

-- SC-51 slice 4: how many of a person's skills a role's stored text must mention for the dashboard to show it.
-- NULL = no minimum (nothing is hidden). Read and written only through db.get_user_skill_cutoff /
-- set_user_skill_cutoff, which tolerate the column being absent, so the collector never depends on it.
ALTER TABLE user_profiles ADD COLUMN IF NOT EXISTS skill_cutoff INTEGER;

-- SC-55: a private link per alert, so a tap on a push notification can be counted. The alert's link goes to
-- Scout (/a/<token>), which logs an "opened_alert" event and forwards to the job's own page. Random, one per
-- (person, job); NULL for alerts sent before this existed. Read and written only through db.ensure_alert_token /
-- get_alert_target, which tolerate the column being absent, so the collector never depends on it.
ALTER TABLE user_postings ADD COLUMN IF NOT EXISTS alert_token TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS user_postings_alert_token_idx ON user_postings (alert_token) WHERE alert_token IS NOT NULL;

-- SC-59: a person can hide a job from Open roles, optionally saying why. hidden_at set = hidden; hidden_reason is one of
-- role, junior, senior, location, pay, company, other, or NULL when they skipped the question. Read and written only
-- through db.set_hidden / get_hidden / get_hidden_among and the hidden_at column of get_open_postings; the reason is
-- kept per person and job for later profile suggestions (never applied silently).
ALTER TABLE user_postings ADD COLUMN IF NOT EXISTS hidden_at TIMESTAMPTZ;
ALTER TABLE user_postings ADD COLUMN IF NOT EXISTS hidden_reason TEXT;

-- SC-71: a posting's pay range, as the job board gave it (pay_source = 'board') or as read from its description
-- (pay_source = 'text'). NULL pay_source = no pay found (the job row shows a blank pay line). pay_min / pay_max are in
-- pay_currency (ISO code) per pay_period (year, month, week, day or hour); either may be NULL ("from X" / "up to X").
ALTER TABLE postings ADD COLUMN IF NOT EXISTS pay_min NUMERIC(14,2);
ALTER TABLE postings ADD COLUMN IF NOT EXISTS pay_max NUMERIC(14,2);
ALTER TABLE postings ADD COLUMN IF NOT EXISTS pay_currency TEXT;
ALTER TABLE postings ADD COLUMN IF NOT EXISTS pay_period TEXT;
ALTER TABLE postings ADD COLUMN IF NOT EXISTS pay_source TEXT;

-- ---------------------------------------------------------------------------
-- SC-70: fit score. Additive migrations (safe to re-run).
-- ---------------------------------------------------------------------------

-- A role's top requirements, read once from its stored description by a small model call (dashboard only: the
-- collector never holds the key). A JSON list of {"label": "...", "terms": ["...", ...]}: the terms are the ways
-- a resume would name the requirement. NULL = not read yet; [] = read, nothing usable found (not asked again).
-- Scoring against a person is plain matching and is done per request, so nothing here is per person.
ALTER TABLE postings ADD COLUMN IF NOT EXISTS requirements JSONB;
ALTER TABLE postings ADD COLUMN IF NOT EXISTS requirements_at TIMESTAMPTZ;

-- The text of a resume PDF, taken when it is uploaded (or the first time a score needs it, for resumes uploaded
-- before this), so a score can check requirements against it. Replaced with the file, removed with it.
ALTER TABLE user_resumes ADD COLUMN IF NOT EXISTS text TEXT;

-- One row per call that reads a posting's requirements, failed ones too, like resume_parses: tokens and cost
-- (computed with price_version's rates when the call was made). The monthly cap sums cost_usd. No text is kept.
CREATE TABLE IF NOT EXISTS posting_reads (
    id SERIAL PRIMARY KEY,
    posting_id INTEGER REFERENCES postings(id) ON DELETE SET NULL,
    model TEXT NOT NULL,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd NUMERIC(10, 6) NOT NULL DEFAULT 0,
    price_version TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('ok', 'error')),
    error_kind TEXT,
    request_id TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_posting_reads_created ON posting_reads (created_at DESC);

-- ---------------------------------------------------------------------------
-- SC-72 slice 2: tailoring a resume to a role. Additive migrations (safe to re-run). Dashboard only: the collector
-- never reads these.
-- ---------------------------------------------------------------------------

-- A resume as structure (summary, roles and their bullets, skills, education), read once from the PDF by a small model
-- call and checked line by line against the PDF's own text. One per person; it is only used while source_uploaded_at
-- still equals user_resumes.uploaded_at, so a new upload makes it stale without touching this table.
CREATE TABLE IF NOT EXISTS resume_structures (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    structure JSONB NOT NULL,
    source_uploaded_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- One row per tailoring a person asked for. status: working (the call is running), ready (the changes are waiting for
-- review), error, cancelled. `source` is the resume structure the changes were made against, and `changes` the list of
-- {id, kind, target, label, where, before, after, value, why, kept}: a change is applied only while kept is true.
-- Only one may be working per person. Deleted with the resume (it holds resume text); the calls stay in tailor_calls.
CREATE TABLE IF NOT EXISTS tailorings (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    posting_id INTEGER REFERENCES postings(id) ON DELETE SET NULL,
    status TEXT NOT NULL CHECK (status IN ('working', 'ready', 'error', 'cancelled')),
    error_kind TEXT,
    source JSONB,
    resume_uploaded_at TIMESTAMPTZ,
    changes JSONB,
    not_added JSONB,
    rejected INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_tailorings_user_posting ON tailorings (user_id, posting_id, created_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS tailorings_one_working_idx ON tailorings (user_id) WHERE status = 'working';

-- One row per call that read a resume's structure (kind 'structure', Haiku) or tailored it (kind 'tailor', Sonnet),
-- failed and cancelled ones too, like resume_parses: tokens and cost at price_version's rates. A person's monthly count
-- is their 'tailor' rows with status 'ok'; the Scout-wide dollar cap sums cost_usd. No content is kept, so deleting a
-- resume does not reset anyone's count.
CREATE TABLE IF NOT EXISTS tailor_calls (
    id SERIAL PRIMARY KEY,
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    kind TEXT NOT NULL CHECK (kind IN ('structure', 'tailor')),
    model TEXT NOT NULL,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd NUMERIC(10, 6) NOT NULL DEFAULT 0,
    price_version TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('ok', 'error', 'cancelled')),
    error_kind TEXT,
    request_id TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_tailor_calls_user_month ON tailor_calls (user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_tailor_calls_created ON tailor_calls (created_at DESC);

-- ---------------------------------------------------------------------------
-- SC-72 slice 3: the cover letter, "Looks good" (Ready) and the files saved with an application. Additive; apply to
-- Neon before pushing the code.
--   want_letter  the person ticked "Write a cover letter too" when they started the tailoring
--   letter       the draft, edited freely by the person afterwards (placeholders in [brackets] for what Scout can't know)
--   letter_state NULL (none yet), 'writing', 'ready' or 'error'; letter_at is when it last changed
--   ready_at     the person pressed "Looks good": the tailored files are theirs to download (cleared by "Back to the changes")
--   applied_at   they answered Yes to "Did you apply?" for this role while it was ready: these files go with the application
-- A letter is written once per tailoring (again only after an error), doesn't count toward a person's ten, and its
-- cost counts toward the Scout-wide dollar cap like any other call (tailor_calls.kind 'letter').
-- ---------------------------------------------------------------------------
ALTER TABLE tailorings ADD COLUMN IF NOT EXISTS want_letter BOOLEAN NOT NULL DEFAULT false;
ALTER TABLE tailorings ADD COLUMN IF NOT EXISTS letter TEXT;
ALTER TABLE tailorings ADD COLUMN IF NOT EXISTS letter_state TEXT;
ALTER TABLE tailorings ADD COLUMN IF NOT EXISTS letter_at TIMESTAMPTZ;
ALTER TABLE tailorings ADD COLUMN IF NOT EXISTS ready_at TIMESTAMPTZ;
ALTER TABLE tailorings ADD COLUMN IF NOT EXISTS applied_at TIMESTAMPTZ;
ALTER TABLE tailor_calls DROP CONSTRAINT IF EXISTS tailor_calls_kind_check;
ALTER TABLE tailor_calls ADD CONSTRAINT tailor_calls_kind_check CHECK (kind IN ('structure', 'tailor', 'letter'));

-- ---------------------------------------------------------------------------
-- Workday block (Nov 2026): a cool-off per ATS. When an ATS rate-limits a run (RATE_LIMIT_TRIP refusals) the collector
-- stops asking it for a while, then tries again: 1h, 2h, 4h, then 6h each time it is refused again; one success
-- clears the row. Additive; apply to Neon before pushing the code.
--   until_at  no requests to this ATS before this time
--   level     how many refusals in a row (picks the pause length)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ats_cooloff (
    ats TEXT PRIMARY KEY,
    until_at TIMESTAMPTZ NOT NULL,
    level INTEGER NOT NULL DEFAULT 1,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Cool-off alerts: say so once a day, not every hour. alerted_at is when this block was last announced (NULL: never),
-- so a short blip stays quiet and a long one is mentioned about once every ALERT_EVERY_HOURS. Additive; apply before the code.
ALTER TABLE ats_cooloff ADD COLUMN IF NOT EXISTS alerted_at TIMESTAMPTZ;

-- ---------------------------------------------------------------------------
-- SC-73 (Track applications): where each application stands, per person and job. Additive; apply to Neon before pushing.
--   stage             waiting | interviewing | offer | not (not moving forward) | mine (closed by the person);
--                     NULL while the job is not applied to. An employer-closed role is not a stage: it comes from
--                     postings.status, so it needs no stored change.
--   stage_changed_at  when the stage last changed (the "Since Nov 4" on a row, and the order within a group)
-- ---------------------------------------------------------------------------
ALTER TABLE user_postings ADD COLUMN IF NOT EXISTS stage TEXT;
ALTER TABLE user_postings ADD COLUMN IF NOT EXISTS stage_changed_at TIMESTAMPTZ;
ALTER TABLE user_postings DROP CONSTRAINT IF EXISTS user_postings_stage_check;
ALTER TABLE user_postings ADD CONSTRAINT user_postings_stage_check
    CHECK (stage IS NULL OR stage IN ('waiting', 'interviewing', 'offer', 'not', 'mine'));
-- Everything already applied to is waiting, dated by its latest "applied" event when one was kept.
UPDATE user_postings up
   SET stage = 'waiting',
       stage_changed_at = (SELECT max(e.created_at) FROM user_events e
                            WHERE e.user_id = up.user_id AND e.posting_id = up.posting_id AND e.event_type = 'applied')
 WHERE up.applied AND up.stage IS NULL;

-- ---------------------------------------------------------------------------
-- SC-73 slice 2: the history under "Where it stands". One row per change of stage the person makes (the first stage,
-- waiting, is the application itself and has no row). prev_stage / prev_changed_at are what Undo puts back; a row is
-- deleted when it is undone, and a person's rows go when they undo applying. Additive; apply to Neon before the code.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS application_stage_log (
    id BIGSERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    posting_id INTEGER NOT NULL REFERENCES postings(id) ON DELETE CASCADE,
    stage TEXT NOT NULL CHECK (stage IN ('waiting', 'interviewing', 'offer', 'not', 'mine')),
    prev_stage TEXT,
    prev_changed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS application_stage_log_job_idx ON application_stage_log (user_id, posting_id, id DESC);

-- ---------------------------------------------------------------------------
-- SC-73 slice 3: check-ins on applications that are still waiting (SC-64's design). Additive; apply to Neon before the code.
--   heard_at          they said Yes to "Did you hear back?": the row asks "What did they say?" and the check-ins end
--   heard_not_yet_at  the latest Not yet to "Did you hear back?" (it is asked again on day 12)
--   close_not_yet_at  Not yet to "Should I close it?": no more check-ins for the job
--   checkin_pushes    how many check-in pushes this job has had (at most 3: days 5, 12 and 21)
--   users.checkin_pushed_on   the Central date of this person's last check-in push: one a day at most, jobs grouped
--   application_stage_log.source   'panel' (the select) or 'checkin' (an answer on the row), for the history's wording
-- ---------------------------------------------------------------------------
ALTER TABLE user_postings ADD COLUMN IF NOT EXISTS heard_at TIMESTAMPTZ;
ALTER TABLE user_postings ADD COLUMN IF NOT EXISTS heard_not_yet_at TIMESTAMPTZ;
ALTER TABLE user_postings ADD COLUMN IF NOT EXISTS close_not_yet_at TIMESTAMPTZ;
ALTER TABLE user_postings ADD COLUMN IF NOT EXISTS checkin_pushes SMALLINT NOT NULL DEFAULT 0;
ALTER TABLE users ADD COLUMN IF NOT EXISTS checkin_pushed_on DATE;
ALTER TABLE application_stage_log ADD COLUMN IF NOT EXISTS source TEXT NOT NULL DEFAULT 'panel';

-- ---------------------------------------------------------------------------
-- SC-84: invites. An account is the invite; revoked_at set = access removed (no sign-in link, links already sent stop
-- working, no alerts or check-ins), with every saved thing kept. Empty = has access. Applied to Neon 12/7 before the code.
-- ---------------------------------------------------------------------------
ALTER TABLE users ADD COLUMN IF NOT EXISTS revoked_at TIMESTAMPTZ;

-- ---------------------------------------------------------------------------
-- SC-90: the plan each person is on. Everyone is on the free early-access plan; no prices, provider or limits yet.
-- Postgres fills existing accounts with the default without rewriting the table. Widen the CHECK when real plans
-- arrive. Apply to Neon before the code.
-- ---------------------------------------------------------------------------
ALTER TABLE users ADD COLUMN IF NOT EXISTS plan TEXT NOT NULL DEFAULT 'early_access';
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'users_plan_known') THEN
        ALTER TABLE users ADD CONSTRAINT users_plan_known CHECK (plan IN ('early_access'));
    END IF;
END $$;

-- ---------------------------------------------------------------------------
-- SC-85: people asking to join. One row per address; asking again changes nothing. A new table only, nothing existing
-- is touched. Apply to Neon BEFORE the code (until then the page says the request did not go through).
--   status      waiting | approved | declined (set by the admin view, SC-87)
--   decided_at  when it was approved or declined
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS access_requests (
    id BIGSERIAL PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL DEFAULT 'waiting' CHECK (status IN ('waiting', 'approved', 'declined')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS access_requests_created_idx ON access_requests (created_at);

-- ---------------------------------------------------------------------------
-- SC-87: the owner. One yes/no flag on an account; only an owner whose access has not been removed can open /admin.
-- Every account starts false. Apply to Neon BEFORE the code, then set it on the owner's own account by hand:
--   UPDATE users SET is_owner = true WHERE email = '<the owner''s address>';
-- Until the column exists the code treats everyone as not the owner (/admin answers 404 for all).
-- ---------------------------------------------------------------------------
ALTER TABLE users ADD COLUMN IF NOT EXISTS is_owner BOOLEAN NOT NULL DEFAULT false;

-- ---------------------------------------------------------------------------
-- SC-100: how often each job site was asked, and how often it refused, one row per site per collector run. Rows go
-- when their run is deleted (30 days), so the cascade is required. Read with scripts/site_requests.py.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ats_run_requests (
    run_id BIGINT NOT NULL REFERENCES scheduler_runs(id) ON DELETE CASCADE,
    ats TEXT NOT NULL,
    requests INTEGER NOT NULL DEFAULT 0,       -- every try sent, retries and job-detail requests included
    refused_429 INTEGER NOT NULL DEFAULT 0,
    refused_403 INTEGER NOT NULL DEFAULT 0,
    retries INTEGER NOT NULL DEFAULT 0,        -- tries after the first, for any reason
    paused BOOLEAN NOT NULL DEFAULT false,     -- not asked at all this run, on purpose
    boards_asked INTEGER NOT NULL DEFAULT 0,
    boards_skipped INTEGER NOT NULL DEFAULT 0, -- left unasked because the site refused too often partway through
    PRIMARY KEY (run_id, ats)
);

-- ---------------------------------------------------------------------------
-- SC-94: the devices a person turned job alerts on for (web push). One row per browser subscription. Rows go when the
-- person turns the device off, when the browser's push service says it is gone, or with the account.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS push_subscriptions (
    id BIGSERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    endpoint TEXT NOT NULL UNIQUE,
    p256dh TEXT NOT NULL,
    auth TEXT NOT NULL,
    device TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS push_subscriptions_user_idx ON push_subscriptions (user_id);
-- One row per alert email sent, for the daily limit.
CREATE TABLE IF NOT EXISTS alert_emails (
    id BIGSERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    sent_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- Set for a tester once their ntfy channel is switched off (after the side-by-side week).
ALTER TABLE users ADD COLUMN IF NOT EXISTS ntfy_off BOOLEAN NOT NULL DEFAULT false;

-- SC-106: NULL for the main collector run; the site names for a side job that reads only those.
ALTER TABLE scheduler_runs ADD COLUMN IF NOT EXISTS only_sites TEXT;

-- SC-94: roles waiting for a person's next alert email (at most one email every 3 hours).
CREATE TABLE IF NOT EXISTS alert_email_queue (
    id BIGSERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    posting JSONB NOT NULL,
    queued_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
