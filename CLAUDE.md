# Scout (job-discovery-mvp)

Python app: ATS collectors, Neon Postgres, Flask dashboard (`dashboard/`), deployed on Render
with a pip-only build.

## UI work: use Field Guide

All UI is styled through **Field Guide**, the design system in `field-guide/`. Read
`field-guide/README.md` before touching any template or CSS.

Rules:
- Never hard-code a color, font, font size, spacing or radius value in a template or component.
  Use a `var(--fg-…)` semantic token. Layout widths and breakpoints are fine as raw px.
- **The gallery at `/field-guide` is the catalog of approved controls.** Before building a
  screen, pick from it. Reuse `.fg-*` classes from `field-guide/css/components.css` and the
  macros in `dashboard/templates/_fg.html` (`fg.toggle`, `fg.filter`, `fg.card`, `fg.chip`, …); never copy their markup.
- A new component goes into Field Guide first: CSS in `components.css`, a macro in `_fg.html`
  if its markup is more than one class on a native element, and a spec row with every state
  in `dashboard/templates/field_guide.html`. `quality_check.py` fails if a `.fg-` class is
  missing from the gallery.
- Every template includes `{% include "_field_guide_head.html" %}` and uses `<body class="fg-page">`.
- To change a token: edit `field-guide/tokens/*.json`, run `python field-guide/build.py`,
  commit the JSON and `field-guide/dist/tokens.css` together. Never edit `dist/` by hand.
- Fonts are Fraunces (display) and Albert Sans (UI) only. Never add another typeface.
  Albert Sans (UI) text is never lighter than Medium (500); Regular is for Fraunces only.
- Goldenrod, Clay and Sage are never text colors on Parchment, and never the only signal of
  meaning. Pair them with Ink text or an icon.
- Free text (messages, descriptions, body copy) is always left-aligned, even inside a centered
  container. Only short headings and the wordmark may center.
- UI text is sentence case: buttons, links, labels, headings ("Role preferences", not
  "Role Preferences"). Only proper names (Scout, Field Guide, LinkedIn) are capitalized.
- Primary actions and links are Forest. Secondary hierarchy comes from Ink opacity, not new grays.

Design intent lives in Figma file `w7hKbZWJIgb74guqh5uGUF` (Foundations `127:22`,
Color + Text `126:11`). If code and Figma disagree, ask before changing either.

## Before calling UI work done

First run `python scripts/quality_check.py` - it automates the mechanical
standing checks (viewport meta, no overflow, login artwork in bounds, toolbar
alignment, computed-style drift vs. `scripts/quality_baseline.json`) and must
pass. If it flags style drift you intended, accept it with `--update-baseline`.
Add a check there when a new mechanically-checkable cause shows up. Dev setup:
`pip install -r requirements-dev.txt`.

Then read `QUALITY_LOG.md` and run its **Standing checks** - each exists because it
caught a real bug that already shipped once; don't relearn the lesson the hard
way a second time. After finishing a change, log it there: what shipped, how
many corrections it took to get right, and why (a named root cause, not "bug
fixed"). If a rework cause is new and mechanically preventable, add a check for
it so it catches the next one automatically instead of relying on memory.

## Working on Scout (read this first in a new session)

**What it is.** Scout scans public job boards (~8.7k across Greenhouse, Ashby, Lever, Workable,
Workday, Rippling) every 15 minutes, stores roles in **Postgres on Neon (not SQLite)**, shows
them on a Flask dashboard, and sends per-person push alerts through ntfy. Invite-only alpha.
Sprint history, incidents and open items: `docs/SPRINTS.md`. Process lessons: `QUALITY_LOG.md`.

**Where things run**
- **Collector:** GitHub Actions `collect.yml`, scheduled by GitHub every 15 min (best effort, it can run hours late; SC-105), runs
  `scheduler/run_collectors.py`. If none has started for 20 minutes, the Render Workday job asks GitHub to start one
  (SC-120, `scheduler/backup_timer.py`). Public repo = free minutes. A run takes ~6-10 min; one at a
  time (concurrency group, 25 min timeout).
- **Workday:** read by a Render cron job every 15 min (`COLLECT_ONLY=workday`; about $1-7 a month), because Workday
  refuses GitHub's servers; the GitHub run sets `COLLECT_SKIP=workday` and warns if that job stops for 3 hours.
- **Dashboard:** Render free web service. It sleeps after 15 idle minutes;
  `scripts/keep_awake.sh` (called from the workflow) pings it 6 AM-midnight Central.
- **Other services:** Neon Postgres, Resend (sign-in email), ntfy.sh (alerts), healthchecks.io
  (outage watchdog; the collector pings after each completed run and `/fail` on a crash).
- **Config** is env vars / GitHub secrets, never in the repo: `DATABASE_URL`, `RESEND_API_KEY`,
  `RESEND_FROM`, `SECRET_KEY`, `NTFY_HEALTH_TOPIC`, `HEALTHCHECK_URL`, `ANTHROPIC_API_KEY` (dashboard only: it reads resumes;
  never put it in the collector or GitHub secrets), `VAPID_PRIVATE_KEY` (SC-94, web push) and optionally `RESUME_MONTHLY_CAP_USD` (default 5) and `POSTING_MONTHLY_CAP_USD` (default 5; the cap on reading postings' requirements for the fit score, SC-70) and `TAILOR_MONTHLY_CAP_USD` (default 5; the cap on tailoring resumes, SC-72) and `LETTER_EFFORT` (default medium; how hard the model thinks writing the cover letter), plus `RENDER_API_KEY` locally. `GITHUB_DISPATCH_TOKEN` (SC-120) goes on the Render Workday job only: a fine-grained GitHub key for this repository with Actions read and write.
  Locally they live in `.env.local` (git-ignored); `private/` (git-ignored) holds invite material.
  Never print, commit or paste values. The repo is **public**: no tester names, topics or keys.

**Code map**
| Path | What |
|---|---|
| `collectors/` | one module per platform (`fetch(identifier)`), `filters.py` (design title gate), `detect.py` (find a company's board) |
| `scheduler/run_collectors.py` | the run: core companies, then discovered boards in batches; alerts; health |
| `db/db.py`, `db/schema.sql` | all SQL. Schema changes are additive `ALTER ... IF NOT EXISTS` blocks at the end of `schema.sql`; apply them to Neon *before* pushing code that needs them |
| `role_categories.py` | the one matcher for dashboard and alerts (`matches_profile`, `matches_work_type`) |
| `dashboard/` | Flask app, templates (Field Guide design system, see above). `profile.py` is the profile screen; `resume.py` reads resumes (Scout pays: Claude Haiku 5.5, per-person and monthly caps, every call logged in `resume_parses`); `prep.py` is the panel beside the list (Prep, Working, Review) and its routes; `letter.py` writes the optional cover letter (Sonnet 5.5, once per tailoring, outside the person's 10, inside the dollar cap; calls logged as kind `letter`); `resume_files.py` makes the tailored PDF (fpdf2) and Word (hand-written zip) files; `tailor.py` tailors a resume to a role (Sonnet 5.5 proposes edits, code checks that nothing is added; 10 per person per month; calls logged in `tailor_calls`) |
| `scripts/` | `quality_check.py` (UI checks), `engagement.py`, `actions_usage.py`, `benchmark_check.py` (Ted's ten benchmark roles: board listed, role collected, hidden by which filter; read-only), `discover_boards.py`, `import_discovered.py`, `add_companies.py`, `try_resume_read.py` (one real resume read: tokens and cost, saves nothing), `try_tailor.py` (one real tailoring: both calls, cost, what the accuracy check threw away; `--letter` also writes and checks the cover letter), `convert_profiles.py` |
| `tests/` | `python -m unittest discover tests` (offline) |

**Data model in brief.** `companies.tier`: `core` (original ~140: every role stored), `hot` /
`cold` (discovered boards: design roles only; hot every run, cold once 4h unchecked), `off`
(kill switch). Everyone sees every company (`user_companies` is unused); a person's role
categories, keywords and saved Work type decide what they see and are alerted about. A board's
**first scan is silent**. `source_health` tracks failures; `scan_marker` is Workday's change
fingerprint (`'rescan'` = silent re-scan).

**Runbook**
- Health: last runs in `scheduler_runs` (should be ~6-10 min, finished); `source_health` statuses;
  `python scripts/engagement.py 7` for per-person use; `python scripts/actions_usage.py`.
- Job alerts (SC-94): web push needs `VAPID_PRIVATE_KEY` (same value on Render and as a GitHub secret). The email backup is off until `ALERT_EMAILS=1` is set in both places (GitHub also needs `RESEND_API_KEY`, `RESEND_FROM`). Testers leave ntfy with `python scripts/switch_to_web_push.py`.
- Late main runs (SC-120): the Render job's log says `backup timer:` when it asks for a run. A refused key warns the health channel at most once a day; make a new key and replace `GITHUB_DISPATCH_TOKEN` on the Render Workday job. Deleting the key turns the backup off.
- Requests and refusals per site (SC-100): `python scripts/site_requests.py 24` (table `ats_run_requests`, one row per site per run).
- Rate limits: when an ATS refuses `RATE_LIMIT_TRIP` requests in a run the collector pauses it (table `ats_cooloff`: 1h, then 2h, 4h, 6h each
  time in a row; one success clears it). It alerts once the second refusal in a row, then at most once a day, and once when the ATS answers again. To lift a pause by hand:
  `DELETE FROM ats_cooloff WHERE ats = 'workday'`. Workday is read one page at a time (SC-112): two searches, first page only, 2 requests a board, each board about
  once a day, only from 8 AM Eastern to 8 PM Pacific, boards with a product or UX design role first (`select_workday`).
  Only a role posted in the last 3 days alerts; a role no read returns for 14 days is closed. Five refusals in a row end a
  run, but pause Workday only if that run got no answer at all. On 12/30 it refused about half of Render's requests and
  none of 338 from a home connection.
- Switch a board/batch off: `UPDATE companies SET tier='off' WHERE ...` (reversible).
- Pay ranges (SC-71): the collector fills them as it writes postings; `python scripts/backfill_pay.py` (dry run; `--sample 25`; `--write`) fills the ones already stored.
- Add boards: `scripts/discover_boards.py` (harvest/validate/enrich/report, read-only) then
  `scripts/import_discovered.py --tier hot --ats <platform>`; import in **batches** and watch two runs.
- Deploy: push to `main` auto-deploys the dashboard; the collector uses `main` at dispatch.
  Check Render's deploy status via its API and `scheduler_runs` for the next run.

**Working agreements (learned the hard way)**
- The user pushes (GitHub Desktop); the assistant does not push. The GitHub CLI is installed at
  `~/.local/bin/gh` (not on PATH; use the full path) and signed in, so the assistant can open PRs
  and read CI and run logs. Run `git status` / `git log` first (the user often commits themselves). Never force-push without explicit steps; a Pull/Sync
  button re-merges rewritten history.
- **Don't build what wasn't asked.** A company-tracking page was built from a decision card and
  removed. Ask or confirm before adding user-facing features. Keep solutions simple.
- Run tests and `scripts/quality_check.py` before committing; gate on the result, not on exit
  codes of a pipeline. Log process lessons in `QUALITY_LOG.md`.
- Dry runs against production: never hold a long transaction (it blocked a real run). Use a
  **Neon branch** for anything long or multi-run.
- Verify, don't assume: check deploys, runs and real data after every change.
- **One chat per sprint, named `Scout — <year> Q<n> Sprint <n>`** (a range for a chat that spans
  several: `Scout — 2026 Q4 Sprints 1–2`). Open it in this repo's folder and file it in the
  sidebar's **Scout** group. At the start of a sprint chat, rename it to match; at the end,
  update `docs/SPRINTS.md` so the next chat can pick up from it.
