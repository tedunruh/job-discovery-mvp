# Scout sprint log

A new chat per sprint, opened in this repo's folder, starts by reading `CLAUDE.md` and this file.
Chats are named `Scout — <year> Q<n> Sprint <n>` (e.g. `Scout — 2026 Q4 Sprints 1–2`) and filed in the
sidebar's **Scout** group. Update this log at the end of each sprint.

## Sprint 1 (done)
Remote-US filter, multi-tenancy (per-person data, magic-link sign-in), dashboard polish, design
tokens (Field Guide).

## Sprint 2 (done on the engineering side)
**Goal:** learn how alpha testers actually use it, and let that decide what's built next.

Shipped:
- **Reliability:** source-health detector fix (a quiet board is not a broken one), scheduler-gap /
  notification-failure / crash alerts to the health channel, healthchecks.io outage watchdog,
  rate-limited sign-in emails, 30-day server-side sessions, engagement logging
  (`scripts/engagement.py`), automated UI checks (`scripts/quality_check.py`).
- **Coverage:** from 59 companies to ~8.7k boards. All roles stored for the core companies;
  discovered boards scanned for design roles only; platforms: Greenhouse, Ashby, Lever, Workable,
  Workday (fixed a paging bug that truncated results), Rippling. Discovery tooling
  (`scripts/discover_boards.py`) finds boards from Common Crawl and verifies each.
- **Product:** "posted within" and Work type filters (default: past week + Remote), onboarding
  pre-checks Product Design, optional keyword profile for non-design roles, and **alerts follow
  each person's saved Work type**.
- **Ops:** repo made public (free Actions minutes), keep-awake for the free Render plan.

Numbers at close: ~8.7k boards, ~10.5k open design-gate roles, collector runs every 15 min
(6-10 min each), all scanned sources healthy.

Incidents (see `QUALITY_LOG.md`): a long dry-run transaction blocked one real run; the first
all-at-once Workday import ran 17 min and crashed on a dropped idle connection (fixed by
batching, reconnecting, and delivering core alerts before the discovered-board scan).

Not done / yours: SC-20 (pricing question to users), SC-27 (alpha check-ins).

## Sprint 3 (done on the engineering side; chat "Scout — 2026 Q4 Sprint 3")
**Goal:** turn "a list of design jobs" into a tool that knows who you are and where each job stands: a profile, a
resume, descriptions to match against, Applications, and a score for how well a job fits.

Shipped (details and root causes in `QUALITY_LOG.md`):
- **Profiles and resumes (SC-46):** a profile per person (target titles, level, skills), title and level matching
  for the dashboard and alerts, and a resume reader (Claude Haiku 5.5, Scout pays, per-person and monthly caps,
  every call logged in `resume_parses`). Settings, a single page header, an Alerts switch.
- **Job text (SC-51):** descriptions are stored for roles that pass someone's gate, discovered boards and Workday
  keep non-design roles that pass, a settings change that widens what is wanted triggers a quiet catch-up, and a
  skills minimum on the profile uses the stored text.
- **Open roles and Applications (SC-58, SC-63, SC-59, SC-69):** two tabs; "Did you apply?" when you come back
  from a job; Yes moves it to Applications with a toast and Undo; Hide with an optional reason; day groups (Today,
  Yesterday, Earlier this week, Last week), company monograms, Scout's line, and a warmer empty state. Added at
  the close: every opened job keeps asking "Did you apply?" until answered (it used to expire after 24 hours and
  only the latest asked), and a "Viewed jobs" list of what you opened, last opened first, ignoring the filters.
- **Pay and fit (SC-71, SC-70):** pay ranges collected from the boards (Ashby, Greenhouse, Lever as data) and read
  from description text elsewhere, with guards for equity, bonus and OTE; a 0 to 10 fit score shown as five pips,
  from the posting's top requirements (read once per role, only for roles on a page someone is shown, capped by
  `POSTING_MONTHLY_CAP_USD`), the person's resume text and skills, and title and level. About $0.0004 a role.
- **Reliability and ops:** a crash that keeps happening sends one alert, not one per run, and a warning before the
  Neon plan runs out (SC-65); an ATS that starts refusing requests is left alone for the rest of the run (SC-61);
  taps on push alerts are counted (SC-55); the public repo's history no longer names testers (SC-54).
- **Design system:** Field Guide gained Tabs, Toast, Switch, Progress, Button working, the Job card (desktop and
  phone), Monogram, Fit and Day heading, a Suggested button and one subtle outline for every outlined action,
  all mirrored in Figma; Albert Sans replaced Avenir Next, Parchment became
  linen, and Fraunces renders at weight 400 (SC-68).
- **Designed, not built (SC-64):** how Scout follows a job after you apply: a push on day 5 ("Did you hear back?"),
  a week later again, "Should I close it?" on day 21, never more than one push a day, no weekly digest. Mock on the
  Sprint 3 design canvas; decisions on the SC-64 board card.

Numbers at close: 575 offline tests, 375 browser checks (`scripts/quality_check.py`), about 29k open roles stored, of
which about 2k have text and the fit score reads more as pages are seen. Collector runs stayed at 8-12 minutes.

Incidents: Workable refused ~425 requests in one run (SC-61, fixed above); a fit-score check passed or failed with the
data until it was made independent of wrapped titles and places (and its fit-line twin, which went stale the day real fit
lines appeared: both are fixed in `quality_check.py`); a ranking nobody asked for (SC-53) was built and removed.

Not done / yours: SC-20 (pricing question to users), SC-27 (alpha check-ins).

## Sprint 4 (done on the engineering side; chat "Scout — 2026 Q4 Sprint 4")
**SC-72, Apply with Scout, shipped and live.** Decisions (Ted, 11/6): three PRs with the panel first; tailored files are PDF and Word
generated fresh in a Scout style (pure-Python libraries, so the pip-only Render build keeps working); Sonnet 5.5 writes the tailored resume
and letter (reading stays on Haiku 5.5); 10 tailorings per person per month as the starting number.
1. **Panel and Prep (merged):** the panel beside the list, Prep from stored data with no model call, the scroll fold, the focus
   rules, the phone sheet, the edge states. Branch `sc-72-panel-prep`.
2. **Tailor and Review (merged):** a structured resume read (Haiku, checked line by line against the PDF), the tailor call (Sonnet
   5.5) returning edits that code checks (numbers, names, anything the resume lacks), 10 per person per month plus `TAILOR_MONTHLY_CAP_USD`
   (default 5), every call logged in `tailor_calls`, Working and Review in the panel with Undo and Redo and "Not added". Measured about
   $0.01 to $0.02 per tailoring. **Apply `db/schema.sql`'s SC-72 slice 2 block to Neon before pushing.** Branch `sc-72-tailor-review`.
3. **Letter, Ready and export (merged):** the optional cover letter (Sonnet 5.5, written once per tailoring in the background,
   brackets for what Scout can't know, code-checked so it adds no number or name the resume lacks, edited freely and saved as you leave
   the box; free of the 10 but inside the Scout-wide dollar cap), "Looks good" to Ready, PDF (fpdf2, built-in Helvetica) and Word (written
   directly as zipped XML, no library) of the resume with the kept changes, the Tailored marker on the row, and Yes saving the files with
   the application (listed on the Applications tab; undoing the Yes lets them go). The structure read now also keeps the name and contact
   lines (`header`) so the files have a masthead. **Apply `db/schema.sql`'s SC-72 slice 3 block to Neon before pushing** (it widens
   `tailor_calls.kind` with a dropped-and-recreated CHECK, no data touched). `requirements.txt` gains `fpdf2==2.8.3` (Render's pip-only
   build installs it; nothing to change in Render). Branch `sc-72-letter-ready`, stacked on `sc-72-tailor-review`.

**After the three slices (11/13 to 11/20), all merged to `main` and deployed:**
- **Panel feel:** opens at once and halves the database round trips; only the list scrolls under the tabs; the PDF is laid out like the Word file so
  both have the same page count; the panel and the list share the width 50/50 (panel never below 480px) and the letter box grows with its text (no
  scroll inside the panel's scroll); gap between board and panel 8px, voice intro 18px with no margin, board and panel corners 8px.
- **Cover letter:** a voice-first prompt (first person, one story told in order, facts in the model's own words, never a copied bullet), medium effort
  (`LETTER_EFFORT`), a spelling check (`pyspellchecker`), and resume lines no longer cut mid-word (the 400-character hard cap is now a word-boundary cut with
  generous limits). The letter is written only on request from Review or Ready and is free of the 10.
- **Prep footer matches the card (11/20):** just Tailor my resume and Apply; one line only the first time ("To tailor, I send your resume and this posting
  to Claude. I'll only say this once.", read from `tailor_calls`, no schema change) and when 2 or fewer remain; the same fact is on the profile page's
  resume card.
- **Panel header and Prep redesign (11/20, Figma Field Guide node 412:983):** the fit sits under the title with a focusable tooltip (hover, focus, tap;
  Escape puts it away); the horizontal stepper with connectors is the first thing in the scrolling body; Scout's line "You meet 6 of the 7 attributes <company>
  is looking for." heads the list; "What I would lead with" is a Goldenrod card. New Field Guide pieces `fg.fit_tip`, `fg.lead`, `.fg-tip*`, `.fg-lead*`.
- **Open roles on a phone (SC-75, 11/21):** under 680px the page itself scrolls (tabs sticky, the panel sheet locks the page), the header is a 24px wordmark and one
  account menu, Scout's line is 16px, the filters are one sideways-scrolling row of value-only pills with Viewed as a pill, the board runs edge to edge, and a card's
  place and pay, and its source, time and Viewed, are one line each. The first card and part of the second fit above a 640px fold (Safari's toolbar showing). New Field
  Guide pieces: `fg.filter(compact, short)`, `fg.filter_link`, `fg.account`. Every page's phone header shrank with it. Not yet seen on a real iPhone.
- **Track applications, slice 1 of 3 (SC-73, 11/21):** a stage per person and job (`user_postings.stage`, `stage_changed_at`; schema block applied to Neon before the
  code), the Applications tab grouped Waiting to hear, Interviewing, Offer, Closed with one status line per row and Scout's line counting what is going; over rows are
  dimmed (`fg.job(closed=True)`). Everything is still "waiting": slice 2 adds the application panel (Where it stands, history, what was sent) and slice 3 the
  check-ins (row questions, ntfy pushes, at most 3 per job).
- **Track applications, slice 2 of 3 (SC-73, 11/21):** the application panel (Where it stands, History, What you sent) opens from any Applications card; a
  stage change moves the row, updates Scout's line and shows a toast with an Undo that takes back exactly that change. New table `application_stage_log`
  (schema applied to Neon before the code). The tailored file links left the rows for the panel. Slice 3 is the check-ins.
- **Track applications, slice 3 of 3 (SC-73, 11/21):** the check-ins from SC-64. A waiting application's row asks Did you hear back? from day 5, What did they say?, Should I
  close it? on day 21; the collector sends one grouped push a day per person (after 9 AM Central, not while alerts are paused; days 5, 12, 21, at most 3 per job) and a tap
  lands on the row. Rules in `checkins.py`, pushes in `scheduler/checkin_push.py`. No push has gone to anyone yet: the first goes when an application first turns 5 days old.
- **Collector (same sprint):** Workday is asked less often (hot tenants every 4 runs, big ones every 8, core every 4, concurrency 3) and any ATS that
  keeps refusing is paused in `ats_cooloff` (60, 120, 240, 360 minutes; one success clears it); alerts fire on the second refusal in a row, then at
  most once a day, and once when it answers again (the hourly flood is gone). About 3,100 more Greenhouse, Ashby and Rippling boards were imported
  (cold tier, first scans silent) with every watched run finishing in 4.5 to 7 minutes.
- **Quality check:** 564 checks, new ones for the letter box, 50/50 width, the footer, the fit tooltip, the stepper and the lead card. Its waits assume a
  fast database link: on a slow link (about 0.3s per Neon round trip) it timed out on page loads and on the profile alerts switch's wait (now 20s), so run
  it on a warmed throwaway branch from a stable network and read the printed totals, not a wrapper's exit code.
- **After SC-73 (11/21 to 12/4):** the final quality check on merged `main` was 643/643 (PR #48). Settings: removing a role or skill chip no longer scrolls the page
  back up to the add box (`focus({ preventScroll: true })`, new `check_chip_scroll`; PR #49). The phone check "place and pay are one line" now applies only when
  the two fit on one line, as SC-75 allows (it failed on unmodified `main` against newer data). Quality check at 644 checks.

## Sprint 5 (launch plumbing, in progress; same chat)
Cards SC-76 to SC-79 (added 12/3): put Scout at scoutmypath.com. Plans and approvals are on the cards.
- **SC-79 send-failure fix shipped (12/4, PR #50):** a refused sign-in email now answers like any other request and logs no address or link.
- **SC-76 done (12/6):** scoutmypath.com is on Render with certificates (Cloudflare A `@` and CNAME `www`, DNS only). **www.scoutmypath.com is the main address**; the bare domain redirects to it.
- **SC-77 shipped (12/6, PRs #52 and #53):** one `config.BASE_URL` (default www.scoutmypath.com, `DASHBOARD_URL` overrides) for sign-in, alert and check-in links and the keep-awake ping; the old Render address 302-redirects
  GET and HEAD to www. The onrender.com address stays on, so old alerts and tabs still work.
- **SC-78 done (12/6):** sign-in link, session renewal, profile save, an old alert token and a tapped test alert all checked on the new address; `quality_check.py` 644/644 on the deployed code.
- **SC-79:** sender kept as is (Ted's call), so no sender move and no new Resend records.
- **Not verified:** an alert sent by the collector itself (the next real one will show it); the job page opening on a phone; the session cookie flags in a browser; Render's health check on its own.
- **Later:** decide whether to turn the Cloudflare proxy on; a welcome email and invite-only sign-up have no card yet.
Details and the rework count: `QUALITY_LOG.md`, 2026-12-06.

## Sprint 6 (invite-only sign-up, Needs you view, payments switched off; chat "Scout — 2026 Q4 Sprint 6")
Designs SC-80 to SC-83 approved 12/7. Engineering cards SC-84 to SC-93; plans and approvals are on the cards.
- **SC-84 built (overnight 12/7, PR open, Ted merges):** an account is the invite; `users.revoked_at` removes access without deleting data; `scripts/invite.py` to add, remove, restore and list.
  The column is already on Neon, so the merge needs no database step. Merged by Ted 12/14 (PR #55). Details: `QUALITY_LOG.md`, 2026-12-07.
- **SC-90 built (overnight 12/16, PR open, Ted merges):** payments are built switched off. `users.plan` (everyone `early_access`, shown as Free),
  `config.payments_enabled()` (on only when `PAYMENTS_ENABLED` is exactly `on`; set nowhere), `dashboard/billing.py` `payments_required` (404 while off).
  **The column must be applied to Neon before the merge** (the SC-90 block at the end of `db/schema.sql`). Details: `QUALITY_LOG.md`, 2026-12-16.
- SC-85 (request-access page): built 12/16 by the nightly run as a patch; needs the `access_requests` table on Neon before merge. Table added 12/17; merged as PR #57.
- **SC-87a built (overnight 12/17, PR open, Ted merges):** `/admin`, the owner's People page: every account with when it was added and last signed in, Remove access (with a
  second step) and Restore, using the SC-84 functions. Owner = `users.is_owner`; everyone else, signed in or not, gets the usual 404. POSTs must come from Scout's own address.
  A People link shows in the owner's header only. **The column must be applied to Neon, and set on Ted's account, before the merge** (the SC-87 block at the end of
  `db/schema.sql`). SC-87b (the Requests tab) is next. Details: `QUALITY_LOG.md`, 2026-12-17.
- **SC-87 follow-up (overnight 12/23 and 12/24, PR #61 open, Ted merges):** `/admin` answers every method and doubled slashes like a made-up address for anyone but the owner. PR #58 is live, but the `is_owner` column is
  still not on Neon, so nobody can open the page yet.
- **SC-102, code half (overnight 12/22):** board discovery keeps names with spaces. Still to do: add `zerohomes` and `reejig` to the company list (a production write).
- **SC-103 (overnight 12/25):** `python scripts/benchmark_check.py` says, for each of the ten benchmark roles, whether the board is listed, the role was collected, and which filter hides it. Read-only.

- **SC-99, Rippling (12/27):** read from `api.rippling.com` since the old address started showing a browser check on 12/17.
- **SC-99, Greenhouse (12/27, PR #65):** boards are picked by how long since each was checked, at most 422 a run plus the core ones.
- **SC-87 follow-up merged (12/27, PR #61).** The `is_owner` column is on Neon and set on Ted's account.
- **SC-87b and SC-86 (12/27):** `/admin` opens on a Requests tab. Approve makes the account and sends the welcome email with a 24-hour sign-in link; if the email cannot
  be sent, nothing is saved. Decline sends nothing. Still to do (Ted): a DMARC TXT record, and check where a real welcome email lands at two email providers.
- **Testers and web push (12/28, Ted):** no note goes to existing testers about alerts moving into Scout; they can turn them on if they want. Anyone without a device stays on ntfy.
- **Boards that moved (12/28):** ServiceTitan (Workday) and Webflow (Greenhouse) are on Ashby now. New entries added as `core`; the old ones are `off` and their open postings closed. A board that stops returning jobs may have moved.
- **Ashby hybrid jobs (12/28):** they had shown as Remote; the collector now reads the company's stated work type.
- **SC-103 benchmark (12/28):** Zero Homes is collected (posted 11/12, so the check's December cutoff misses it); Opal's board no longer lists the role; "Go" is still unidentified.
- **SC-106 (12/28):** Workday is read by the Render cron job `workday-test` (`COLLECT_ONLY=workday`); GitHub skips it. Workday refused about half of requests from Render even when asked slowly, so each board is now checked every 2 hours, 8 AM Eastern to 8 PM Pacific. Check on 12/29 how many of the 289 boards were read.
- **SC-93 (12/28):** `scripts/push_needs.py` sends one phone push for urgent Needs you items; the night run calls it. A test on that channel was seen on a phone; a push from the script itself has not been yet.
- **SC-94 check (12/28):** an independent check found a server-side request forgery in the push address check and several lost-alert bugs; fixed.
- **SC-94 (12/28):** job alerts inside Scout by web push (`webpush.py`, `scheduler/web_alerts.py`, `dashboard/alerts.py`); email backup off until `ALERT_EMAILS=1`; testers leave ntfy with `scripts/switch_to_web_push.py`.
- **SC-100 (12/27):** every run saves requests and refusals per site (table `ats_run_requests`); `python scripts/site_requests.py 24` prints them.
- **SC-91 (12/27):** the header's Sign out is now Settings: email, Sign out, Sign out everywhere, and a Plan section that says Free. Nothing can be bought.

- **SC-106 crash fix (overnight 12/28, PR open, Ted merges):** the Workday job died when its first boards took over 5 minutes, because the database dropped the waiting connection. No database step needed.
- **SC-108 (12/28):** cold boards are picked by time since last check, so a skipped run no longer leaves them unread for hours. Hot boards stay every run.

- **SC-110 (12/28):** the Render Workday job also visits the website, so the free plan should not put it to sleep between 6 AM and midnight. Check a full day of visits.
- **SC-108 follow-up (12/28):** runs about 25 minutes apart left quiet boards waiting over 5 hours; a late run now takes a bigger share, at most double.

- **SC-111 (12/30):** Ted saw no new jobs. Collection was not at fault on a sample of 401 boards; few remote roles matched since 12/21, and Level = Principal hid Senior and Staff titles (**SC-115**, fixed: a title typed with its level now counts).
- **SC-112 (12/30):** Workday is read as the first page of "product designer" and "ux" (2 requests a board, was about 15). Accepted misses: about 1 in 24 design roles in the test, mostly at very large companies. Check 5 days of reads and new roles per weekday.
- **SC-120 (1/1):** GitHub's timer started the main run only 3 times on 1/1 (gaps of 5 to 8 hours; cause not confirmed). The Render job now starts one when none has started for 20 minutes. Needs `GITHUB_DISPATCH_TOKEN` on that job. Check 24 hours of gaps.
- **SC-114 (1/1):** 218 design-role boards added (Greenhouse 75, Ashby 88, Workable 33, Lever 22), left out 5 aggregators or agencies and all Workday boards. The night run found more (see the card); a scheduled search is still to build.

### Sprint 6 retrospective (12/28)
**What got in the way**
- Ted was pulled in far too often, and said so. Setup steps (keys, phone channels, live database lines, a Render job, the night-run Mac's power) sat inside engineering cards and interrupted the work one at a time.
- Outage warnings were refused without anyone knowing: the channel had been saved as `ntfy.sh/name`, and no test was sent after it was changed (fixed, PR #78).
- The night run can merge only low-risk changes, so most of this sprint waited for a person. On 12/27 it built nothing because the Mac was at 3% battery.

**Ted's idea for next planning (not decided yet)**
- Give setup and operations steps their own tickets, kept apart from feature work.
- Call them DevOps work and mark them green on the board.
- Send outage warnings and "Needs you" alerts from Scout itself, the way job alerts are sent, and drop ntfy. A tap would open the board.
  Claude's view: worth doing. "Needs you" is low risk. Outage warnings sent this way depend on Scout's database (the phone subscription is stored there),
  so keep a second warning that does not: check that healthchecks.io emails Ted.
- Where the board lives (12/28): it stays where it is. Moving it to GitHub would not by itself send alerts, and would mean rebuilding how it saves,
  how agents read it, and its sign-in. If it ever needs to be its own home for alerts, make it a private page inside Scout: a much bigger ticket.

## Open items for the next sprint
- **First up next sprint (Ted, 12/28):** SC-96, the job-collection epic (in the backlog until then).
- **SC-94 email backup:** off; Ted is not inviting anyone for now. To turn it on, set `RESEND_API_KEY`, `RESEND_FROM` and `ALERT_EMAILS=1` as GitHub secrets/variable and on the Render Workday job. It skips anyone still on ntfy.
- **SC-72 leftovers:** the card's own text still has the older tooltip wording (the code follows Figma: "Estimate from posting and your resume."); mirror this sprint's spacing in Figma (8px gap, 18px voice intro, 8px corners); Figma lead-card list indent is 22.5px vs 20px in code (needs a redrawn list);
  the first real tailoring with the cover letter on the live site has not been read end to end since the letter rebuild; one letter inferred a situation
  from the resume's facts (the prompt forbids invented reasons; a judgement call).
- **Watch Workday:** the pause does not lift a block by itself. If it is still refused after a day or two, the fallback is sending it from another
  network (costs money). Runbook: `DELETE FROM ats_cooloff WHERE ats = 'workday'` lifts a pause by hand.
- **Alert channels:** private since 12/27. Ted saw a test on the warning channel on a phone (12/28); job alerts now come from Scout itself. Send one test after changing any alert setting.
- **Resume text drops ligatures:** pypdf drops "ti", "tt" and "fi" letter pairs in `user_resumes.text` ("foundatons"), which can mislabel a requirement as
  Not in your resume; not fixed.
- **More boards:** a later Common Crawl crawl, or checking cold boards more often than the ~4h rotation.
- **SC-64 is built (as SC-73 slice 3).** Still open: no push has gone to anyone yet (the first goes when an application turns 5 days old, after 9 AM
  Central), and "no new-job alert for an applied or hidden job" is true by construction (alerts fire only for newly discovered roles) but has no test of its own.
- **SC-20 and SC-27 closed (12/28, Ted):** no check-ins or pricing question with current testers.
- **Not yet seen on real devices:** the phone layout (SC-75, SC-73), VoiceOver on the row questions, the stage select and History, and Copy on Safari.
- **Phone layout, known rough edge (SC-73 slice 1):** a long status plus the Tailored marker can wrap onto a line that starts with "·".
- **Fit score follow-ups:** sort or filter by fit, a "what matched" detail, use fit to decide alerts. The skills part
  counts hits over all of a person's skills, so people with many skills rarely reach five pips: tune if testers say
  scores run low. A "Pay listed" filter, and Pay as a hide reason, wait on testers.
- **Viewed jobs / questions:** the question has no cap, so someone who opens many jobs sees many (the heaviest two had
  about 25 waiting on deploy; Ted: that is how people work, leave it). Watch whether anyone asks for "answer all".
- Coverage: Lever (thin), ~800 Workable names never validated, the starter-list companies
  that need a manual platform lookup. Workable, Rippling and Workday pay is only read for roles whose text is stored.
- Alert volume vs. precision: Remote-US Product Design is ~2-4 roles/day; widening Work type
  gives ~20/day. Tune with real tester feedback.
- Optional: DMARC record for the sending domain; refresh `README.md`.
