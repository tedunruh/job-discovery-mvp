# Build quality log

Started 2026-10-01, after a retro on how to measure whether build-process changes
are actually helping: not "are we using the tool," but whether work ships correct
the first time, with less rework, measured against real incidents from this
project - not hypothetical QA scenarios.

Every entry below is a real piece of shipped work. **Rework count** is how many
follow-up correction messages it took after the work was first called "done"
before it was actually correct. Each rework gets a **root cause category** - a
named, specific failure mode, not "mistake was made" - and where the category is
preventable by a mechanical check, that check gets added to the standing list
below so it's never relearned the hard way twice.

The goal is the average rework count trending down over time, and fewer *novel*
root-cause categories appearing - i.e. we're actually learning, not just logging.

## Standing checks

Run these before calling any UI change done. Each exists because it caught a real
bug that already shipped once - see the dated log entry it links to.

> **Automated:** `python scripts/quality_check.py` runs the viewport, bounds,
> overflow and toolbar-alignment checks below (plus computed-style drift) across
> six viewport sizes. Verified to fail on each regression class it targets. The
> rest still need a human eye.

- [ ] **Viewport correctness.** `<meta name="viewport" content="width=device-width, initial-scale=1">`
      is present on every page - check the actual shared head partial, don't assume
      it's inherited. Verify with `window.innerWidth` at an emulated mobile size and
      confirm it reports the true width (a bare ~980 means the tag is missing or not
      taking effect, regardless of how correct the CSS looks). *(2026-10-01 #1)*
- [ ] **Numeric alignment, not eyeballed.** Any row of elements meant to align
      (toolbar items, label/value pairs, icon+text groups) gets checked via
      `getBoundingClientRect()` - compare `centerY` (or `top`, whichever is the
      actual alignment intent) across every element, not a screenshot glance. A
      few px of drift is invisible at a glance and still wrong. *(2026-10-01 #2)*
- [ ] **Selector-scope audit.** After editing a CSS rule that targets multiple
      selectors at once (e.g. unifying font-size across siblings), diff
      `getComputedStyle()` for every property that rule touches - not just the one
      you meant to fix - on every element the selector matches, before vs. after.
      A fix for one property can silently override another (color swept up while
      fixing font-size). *(2026-10-01 #3)*
- [ ] **Fixed-size decorative assets scale, never clip.** Any Figma artwork with a
      native pixel canvas (illustrations, decorative backgrounds) that's centered
      over a responsive page must scale down via `transform: scale(min(1, 100vw /
      <native-width>px, 100vh / <native-height>px))` to fit the viewport - never
      `overflow:hidden` clipping. Clipping doesn't just crop edges; elements near
      the canvas edge (often the most important ones - start/end markers, a CTA)
      disappear below ordinary viewport widths, and an arbitrary crop into the
      middle of the artwork can make unrelated elements look misaligned or
      overlapping even though their real relative positions are untouched. Verify
      with `getBoundingClientRect()` that every element in the canvas is within
      `[0, innerWidth] x [0, innerHeight]` at a width well below the native
      canvas size, not just a screenshot at native size. *(2026-10-01 #4)*

## Log

### 2026-10-01 — Dashboard/login/onboarding mobile pass
**Shipped:** viewport meta tag, toolbar side-padding (48px → 16px), toolbar
vertical alignment, link color on "Edit roles."
**Rework count:** 3
**Root causes:**
1. *Verification method didn't match the real failure mode.* The whole
   mobile-responsive redesign was "verified" via emulated viewport dimensions set
   directly by tooling - which bypasses the exact bug a real phone hits without a
   viewport meta tag. The check didn't exercise the actual failure path.
2. *Eyeballed instead of measured.* Toolbar alignment was confirmed by screenshot
   only; a 2.5-3px offset across two nested causes (font-size mismatch, then a
   `display:contents` form quirk) wasn't visible until numerically measured.
3. *Selector-scope bleed.* The fix for #2 unified `font-size`/`line-height` across
   `.fg-check`, `.fg-link`, and `.role-count` in one rule that also carried
   `color` - overriding `.fg-link`'s distinct link color as a side effect of a fix
   aimed at something else entirely.
**Standing checks added:** all three above.

### 2026-10-01 — Sign-in page route animation (Figma motion, nodes 121:2052 / 140:137)
**Shipped:** a dashed-trail reveal animation plus destination-pin bounce, implemented
from Figma's motion data across a desktop (1440x900) and mobile (390x844) canvas.
**Rework count:** 1
**Root cause:** *Fixed-size decorative canvas clipped instead of scaled.* The two
canvases were centered over the page and clipped by `overflow:hidden` whenever the
viewport was narrower than their native size - which is most real browser windows,
not an edge case. This single flaw produced four distinct-looking symptoms reported
together: the start/end markers (positioned near the canvas edges by design)
disappearing first as the window shrank, and an arbitrary crop into the middle of
the curve making unrelated dashes appear to overlap or misalign, even though their
true relative positions (re-verified against a fresh Figma fetch) were untouched.
Worth noting for next time: the user's report read as four separate bugs; it was
one. When several visual complaints arrive together about the same component,
check whether a single structural cause (here: clip vs. scale) explains all of them
before investigating each symptom individually.
**Standing checks added:** the fourth one above.

### 2026-10-01 — Route animation: destination pin too far from wordmark
**Shipped:** moved the pin closer to the wordmark; changed the animation from an
infinite 4.5s loop to running once per page load (replaying only on reload).
**Rework count:** 1
**Root cause:** *Assumed a fixed ratio between two independently-positioned
systems.* First attempt multiplied a canvas-space pixel offset by the same
`--route-scale` factor used to shrink the canvas, assuming the pin-to-wordmark gap
would then stay proportional at any viewport size. It doesn't: the wordmark is
positioned by `body`'s flexbox centering (a function of viewport height and the
card's own content height), while the canvas is positioned by a CSS transform (a
function of `--route-scale`) - two unrelated layout systems with no fixed ratio
between them. Verified correct at the viewport it was tuned on (1440x900, exactly
on target) and silently wrong elsewhere - a smaller test viewport (800x600) showed
the pin actually overlapping the wordmark (gap of -29px). Fixed by measuring the
real gap with `getBoundingClientRect()` after layout and setting the offset
precisely, recalculated on resize, instead of deriving it from a formula.
**Standing checks added:**
- [ ] **No fixed-ratio assumptions across independent layout systems.** If two
      elements are positioned by different mechanisms (flexbox/grid centering vs. a
      transform, a sibling's layout vs. an absolutely-positioned overlay, etc.),
      don't assume their relationship scales by a shared factor just because one
      side of it does. Verify a derived spacing/alignment value at more than one
      viewport size - tuning against a single size and assuming the formula
      generalizes is how this shipped wrong the first time.

### 2026-10-01 — Route animation: fixing one end pushed the other off-screen
**Shipped:** mobile route canvas now solves for scale AND offset together so both
the pin (top) and the start dot (bottom) land at independent target gaps.
**Rework count:** 1 (but caused entirely by the previous entry's own fix, not
independently reported broken until the user hit it on a real device)
**Root cause:** *A rigid transform has one vertical degree of freedom; two
constraints need two.* The previous fix pulled the canvas down (via
`--route-offset-y`) to bring the pin closer to the wordmark - correct for the top,
but `translateY` shifts the *entire* canvas as one rigid unit, so the same move
pushed the start dot, already near the bottom edge by design, further down too.
On mobile this pushed it 38px past the viewport bottom entirely (and well past
real mobile Safari/Chrome's bottom toolbar before that). Not caught at the time
because verification checked the pin-to-wordmark gap (the thing being fixed) but
not the start dot's position (a different element, unrelated to that specific
change) - the regression was real but invisible to a check scoped only to what
was being changed. Fixed by recognizing the real constraint: the on-screen
distance between the pin and the start dot is fixed by *scale* alone (translate
can't change it, since it moves both ends equally), so hitting two independent
gap targets needs solving for scale first - from the required pin-to-start
distance - then offset, rather than offset alone.
**Standing checks added:**
- [ ] **A fix verified only at the element(s) being changed can still break a
      sibling.** When a fix moves, resizes, or restyles a shared container (here:
      translating the whole canvas to fix the pin), re-check every other element
      inside that container too, not just the one the fix targeted - they share
      the same transform/layout context and a move that's correct for one can be
      wrong for another. One rigid transform has exactly as many free parameters
      as it has (translate = 1 per axis, scale = 1 more) - if a problem has more
      independent positional constraints than that, translate/offset alone cannot
      solve it and the extra parameter (usually scale) has to be solved for too.

### 2026-10-05 — SC-29: the "9 broken data sources"
**Shipped:** health detector no longer treats "no design roles right now" as an
anomaly; Amplitude and Workhuman re-mapped to Ashby; stuck sources reset.
**Rework count:** 0 (diagnosed before any fix was shipped)
**Root cause:** *A health signal that conflated two different states.* The
detector counted "fetched fine, zero design roles" as a possible schema break,
the same as "fetched nothing / titles blank." For a source with a design-role
baseline, three quiet cycles flipped it to `isolated`, and isolation is sticky
(writes are skipped until a human resets it) - so a healthy company that simply
had no design opening for a few days then silently stayed hidden when it did post
one. Clerk's Brand Designer was being missed this way. Of the 9 "broken" sources,
7 were false positives of this kind; 2 (Amplitude, Workhuman) had genuinely moved
ATS. Found by fetching each endpoint directly and checking whether it returned
real, titled postings, rather than trusting the status column. Fix separates
"endpoint alive, nothing relevant" (`record_no_design_roles`, healthy) from
"empty/blank result" (the existing anomaly path).
**Standing checks added:**
- [ ] **A sticky alarm state needs a precision check.** Any detector that latches
      (isolated, blocked, quarantined) and suppresses data until a human clears it
      must be audited against ground truth - hit the real source and compare - not
      just reviewed for whether its trigger *can* fire. A false-positive latch
      loses data silently, which is worse than a noisy alert.
- [ ] **Dry-run pipeline changes against live data inside a rolled-back
      transaction** with notifications stubbed, and read the resulting rows before
      shipping.

### 2026-10-06 — SC-45a: all roles at the existing 59 companies
**Shipped:** the collector stores every role (not just design), batched upserts
with change detection, concurrent fetching, a silent first-ingest backfill,
per-user keyword profiles, and a paginated dashboard.
**Rework count:** 0 (all defects below were caught by a rolled-back dry run
against live data before anything shipped)
**Root cause:** *Change detection hashed a volatile field.* The "skip unchanged
postings" hash included `ats_posted_at`, but Workday derives that timestamp from
relative text ("posted 3 days ago"), so its seconds differ on every fetch and all
147 Workday rows looked changed every cycle - the "do nothing" run still wrote
147 rows. Found only because the dry run's second pass was checked for write
count, not just for correctness of output. Fixed by hashing date precision only.
**Also designed up front, from the grooming:** turning the filter off would have
made ~7,800 existing postings "new" and fanned them out to notifications, and
"empty preferences = show everything" would have sent a no-profile user every
role. Both were closed before building (silent backfill; non-design roles need an
explicit keyword match).
**Standing checks added:**
- [ ] **Idempotency: a run with no upstream changes must write ~0 rows.** For any
      sync/ingest job, run it twice back-to-back in a rolled-back transaction and
      assert the second pass's insert/update counts
      (`pg_stat_xact_user_tables`). Nonzero means a volatile field is leaking into
      change detection, and the job is doing needless writes forever.
- [ ] **Before widening an ingest filter, trace what "new" triggers downstream.**
      Anything keyed off "first time seen" (alerts, counters, emails) fires for the
      whole backlog the moment the filter opens. Dry-run it and read the
      notifications it would send.

### 2026-10-06 — Dashboard refresh from Figma (node 117:2047)
**Shipped:** Work type / Posted dropdown filters (new Field Guide `.fg-filter`,
`.fg-menu`, `.fg-radio`, ghost button), whole-row job links with hover tint,
labeled Applied toggle, header "Role preferences". Quality check updated for the
new toolbar markup, plus a new menu-in-viewport and Escape-closes check.
**Rework count:** 1
3. *Mobile layout copied the desktop grouping instead of re-deciding it.* On
   phones the row kept the desktop "Second" group (Discovered + Applied) as one
   unit, so Applied lined up with the Discovered timestamp instead of the title.
   Fixed by dissolving the group (`display: contents`) and placing Applied
   beside the title, centered on its first line. New automated check:
   `Applied toggle centered on title line` at phone widths, mutation-tested.
**Caught before shipping:**
1. *Inherited rule collapsed a new component.* An old `.filters form { display:
   contents }` from the previous toolbar removed the box of the new menu (also a
   `<form>`), so menus rendered in-flow instead of floating. Caught by screenshot.
2. *Check measured against a width the bug itself changes.* The first menu-bounds
   check compared against `innerWidth`; on a mobile page an overflowing menu widens
   the layout viewport, so `innerWidth` grew to fit it and the check always passed.
   Found by mutation-testing the check (shifting the menu off-screen on purpose).
   Fixed by comparing against the requested viewport width.
**Standing checks added:**
- [ ] **Mutation-test every new check.** Break the thing a new check guards
      (deliberately, then revert) and confirm the check fails before trusting it.
      A check that can't fail is worse than none.
- [ ] **Bounds checks use the true viewport width**, never `innerWidth` or
      `scrollWidth` read after the element under test has rendered.

### 2026-10-06 — UI fallback font for non-Apple devices
**Shipped:** a self-hosted fallback face for devices without Avenir Next, each weight
mapped one step lighter so it keeps Avenir's color. Fonts installed locally so the
quality check and screenshots render real type rather than the container's default.
**Rework count:** 1 (first pass read too heavy at matching weights; Applied gap too wide)
**Root cause:** *Font substitution judged by family, not by rendered weight.*
**Standing checks added:**
- [x] Automated: `UI fallback font loads` - every UI weight of the self-hosted
      face actually loads (a 404 otherwise drops silently to generic sans-serif).
      Mutation-tested by removing one woff2 file.

### 2026-10-06 — HOTFIX: Work type filter 500'd in production
**Shipped:** Work type pill label computed in Python (`work_type_label`) instead of
a Jinja `map("extract", …)` filter, which doesn't exist in Jinja (it's Ansible's).
**Rework count:** 1 (reported from production: choosing Remote gave an Internal
Server Error)
**Root cause:** *Verification only exercised the default state.* Every check and
screenshot loaded the dashboard with Work type "Any", which short-circuits before
the broken filter call; any real selection crashed. Made worse because the choice
is saved in the session, so the user stayed locked out until it was reset.
**Standing checks added:**
- [x] Automated: `dashboard renders with Work type …` / `… Posted …` - loads the
      dashboard under every filter combination and requires HTTP 200.
      Mutation-tested against the broken code (failed on all 6 partial selections).
- [ ] **Exercise every state a control can put the page in**, not just the one it
      loads in - especially state that persists (session, cookies, DB).

### 2026-10-13 — SC-50: Rippling + scaling Workday
**Shipped:** Rippling collector (public v2 API, real remote/hybrid/on-site flag), a Workday paging
fix, a cheap per-tenant change marker, and fair (least-recently-checked-first) scan ordering.
**Rework count:** 0 user-visible; one self-inflicted production delay (below).
**Root causes found before shipping:**
1. *A "total" read from the wrong page.* Workday reports the match count only on the first results
   page; later pages say 0. The collector read it per page, so every search stopped after two pages
   (40 results). The four Workday companies already being watched were returning a fraction of
   their open roles (Wolters Kluwer: 68 of 451). Found by comparing a stored marker to the paged
   result count while building the change check - not by any alert or error.
2. *Alphabetical order starves the tail under a backlog.* With a time budget shorter than the
   work, processing by name meant the same early boards won every run. Fixed by
   least-recently-checked-first.
**Self-inflicted incident:** a rolled-back dry run held one transaction (with row locks on live
`companies`/`source_health` rows) open for ~50 minutes against the production database. The real
22:00 collector run blocked on those locks and took 23 minutes instead of ~3 until the connection
dropped. No data lost, one delayed run.
**Standing checks added:**
- [ ] **Never hold a long transaction on the live database for a dry run.** Run multi-run or
      long dry runs on a Neon branch (a copy), not in a rolled-back transaction on production:
      uncommitted writes still take row locks that block the real scheduler.
- [ ] **When a loop's stop condition comes from a response field, check it on every page, not
      only the first.** Page through a case you know is large (hundreds of results) and compare
      against the reported total.

### 2026-10-15 — Field Guide component gallery (/field-guide)
**Shipped:** a signed-in gallery page rendering every token (from tokens/*.json)
and every component in every state, each with a "use this when" note. The Applied
toggle moved out of index.html into Field Guide (`.fg-toggle` + `fg.toggle`
macro), the filter pill markup into `fg.filter`; the dashboard now uses both
macros. Disabled styles added for checkbox, radio, input and toggle.
**Rework count:** 0 so far
**Why:** there was no single place showing the approved set of controls, so each
new screen was reconstructed from memory - the root of visual drift.
**Standing checks added:**
- [x] Automated: `gallery shows every Field Guide class` - fails when a `.fg-`
      class exists in components.css with no example on /field-guide.
      Mutation-tested (added a stray `.fg-badge`, check failed naming it).
- [x] /field-guide joins the viewport, overflow and mobile-width checks at all six sizes.

### 2026-10-15 — Field Guide mirrored into Figma (variables, components, gallery)
**Shipped:** `_Primitives` + `Semantic` variable collections (95 variables, scoped,
aliased, WEB code syntax), `Elevation/Raised` effect style, a Components page of
variable-bound component sets, and a Field Guide gallery page of instances.
**Rework count:** 0 reported; 4 caught before handoff
**Caught before handoff:**
1. *Vector resized to a box distorts its path.* Check marks drawn as a path then
   `resize()`d to 18×18 stretched into slashes. Draw paths at native size and
   position them instead.
2. *`resize()` after hug sizing pins the frame (twice).* The gallery frame and 32
   swatches were created as hug-content auto-layout, then resized for width -
   which silently resets both axes to fixed, collapsing them. Set width, then
   set the primary axis back to AUTO.
3. *Default frame clipping cuts effects.* Menu shadows were clipped by their
   parent frames; gallery layout frames now have clipsContent off.
4. *Wrong component-property key.* Looked up a text property by its default
   value ("Option") instead of its name ("Label").
**Standing checks added:**
- [ ] **Figma builds: after any `resize()`, re-set `primaryAxisSizingMode` /
      `counterAxisSizingMode` explicitly, and screenshot every composed frame**
      before reporting - all four issues above were invisible in the returned
      structure and obvious in the first screenshot.

### 2026-10-15 — Field Guide gallery broke the typeface rule
**Shipped:** removed monospace from the code gallery (class/token names now use
the UI font with slight tracking) and the monospace face from the Figma gallery page.
**Rework count:** 1 (reported by Ted: "you didn't even follow the font guidelines")
**Root causes:**
1. *Wrote an exception to a rule instead of following it.* To make `--fg-…` read
   as two hyphens I set token names in monospace and documented it as a
   "gallery-only exception" - the rule says never add another typeface, full stop.
2. *Assumed a font was unavailable instead of testing it.* Figma text was set in
   a substitute face because Avenir Next didn't appear in the font list; loading it was
   never attempted. (It genuinely can't load in the Figma MCP runtime - it's a
   local font on Ted's Mac - but that was found only after the report.)
**Standing checks added:**
- [x] Automated: `only Field Guide typefaces` - every rendered text element's
      first-choice family must be Fraunces, Avenir Next or its fallback face,
      on every page. Verified against the monospace version (failed, naming `code`).
- [ ] **No self-granted exceptions to CLAUDE.md rules.** If a rule blocks a
      reasonable goal, ask - don't write the exception into a comment.

### 2026-10-15 — Control type from Ted's Figma component edits
**Shipped:** Ted edited the Figma Components (Avenir Next); his choices pushed to
code: buttons, links, checkbox/radio/toggle labels and menu rows 14→16px
demibold; input values and messages 16px medium. Onboarding's local `.fg-check`
override removed (the component now owns it). Rule recorded in the README.
**Rework count:** 0 (design change, not a defect)
**Process note:** Figma → code changes were read from the components themselves
(fonts, sizes, fills, spacing per variant) and diffed against the original
build, rather than eyeballed from a screenshot.

### 2026-10-15 — UI minimum weight is Medium
**Shipped:** `.fg-page` now sets Medium (500), so body copy, hints and notes no
longer fall back to the browser's 400. Regular is reserved for Fraunces.
**Rework count:** 0 (design rule from Ted)
**Root cause of the gap:** the base style never set a weight, so any text without
an explicit weight silently rendered Regular - including onboarding subtext/hints.
**Standing checks added:**
- [x] Automated: the typeface check now also fails any UI text whose
      computed weight is below 500. Verified against the old base style (failed on
      onboarding subtext and hints).

### 2026-10-15 — Placeholder text passes AA
**Shipped:** `--fg-color-text-tertiary` (input placeholders) 45% → 70% Ink, 2.6:1 → 5.2:1.
Secondary text stays at 70% (Ted). Typed values stay distinct at 100% Ink. Figma
`Semantic/color/text/tertiary` now aliases `ink/70`; the unused `ink/45` primitive is gone.
**Rework count:** 1 (Ted flagged secondary-text contrast; measuring showed secondary
already passed at 5.2:1 and only placeholders failed)
**Root cause:** the tertiary step was picked by look, never measured; README even
labeled it "placeholders only" as if placeholders were exempt (they aren't, WCAG 1.4.3).
**Standing checks:**
- [ ] Manual: any new or changed text-color token gets its ratio on Parchment measured
      and written in the README contrast line; text tokens must be >= 4.5:1.

### 2026-10-15 — Dashboard to Figma 226:849
**Shipped:** Sage band (support-subtle, 277px) with the topographic contours from Figma
behind the header; list moved into a raised Parchment card (radius xl, `--fg-shadow-raised`);
rows separated by an 8px gap and 16px padding instead of rules, 4px radius for the hover tile;
page inset 24/16, header-to-card 36px. Contours are `_topography.svg`, exported from the
Figma path (0.1px rounding, verified by checksum against Figma), stroked with `currentColor`
= `--fg-color-signal-attention-subtle`. Phone (no Figma frame): card padding 12px, rows 12px.
**Rework count:** 0
**Not changed (Figma disagrees with itself):** the frame's "Applied" label is loose text at
14px Medium; the Toggle component is 16px Demi Bold, which code follows. Asked Ted.
**Tooling:** `QC_SHOTS=<dir> python scripts/quality_check.py` saves a screenshot per page and
width for side-by-side review against Figma.

### 2026-10-15 — Toggle label Medium; sentence case written down
**Shipped:** `.fg-toggle` label ("Applied") 16px Demi Bold → 16px **Medium** (Ted: demibold
read too strong for a status). Control-type rule updated: status labels join values and
messages at medium. Sentence case is now a written rule (CLAUDE.md, README principle 5);
templates audited, no title-case labels.
**Rework count:** 0
**Figma not updated:** Toggle component (206:57) and dashboard frame Applied labels still
need Avenir Next Medium 16 by hand - the MCP runtime can't load Avenir Next.
**Standing checks:**
- [ ] Manual: new UI copy is sentence case (proper names excepted).

### 2026-10-15 — Fallback font no longer named in docs, gallery or Figma
**Shipped:** every mention of the fallback typeface removed from CLAUDE.md, the README,
the gallery, token descriptions, code comments, check names and this log. Its family is
now "Field Guide UI" and its files `fonts/ui-*.woff2`; the font's license stays as
`fonts/LICENSE.txt` (the open font license requires shipping it with the files).
**Rework count:** 1 (Ted: the fallback was my implementation choice, not a design rule,
so it shouldn't be documented as part of the system)
**Root cause:** *Documented an implementation detail as if it were design intent.*
The design rule is "Fraunces and Avenir Next only"; how non-Apple devices cope is plumbing.
**Standing checks:**
- [ ] Manual: docs and the gallery describe Ted's design decisions, not workarounds I chose.

### 2026-10-18 — SC-46 profile components into Field Guide
**Shipped:** 20 components for the resume and profile screens (chips with deal-breaker
and "new" variants, select, checkbox group, segmented radio group, add row, card with
eyebrow/emphasis/discovery variants, group label, page header + intro, split with sticky
side panel, status strip, action bar, file row, dropzone, list rows with placeholder and
empty states, stat, before-and-after, suggestion), each with a macro and a gallery spec row.
All controls 44px (Ted). Disabled buttons readable (secondary on secondary fill, 5.0:1)
instead of 45% fade. New token `surface.card` = palette `parchment-light` #fbf7ee (Ted
preferred the canvas's flat, lighter card with a hairline border over the raised card);
mirrored to Figma variables. Canvas "Scout Profile Review" re-skinned from the real macros
and the real tokens.css/components.css (uploaded to the canvas), so no hex or px remains.
Also carries the unmerged fallback-font cleanup (3422376) that missed PR #5.
**Rework count:** 2. (1) Floated fieldset legend squeezed the segmented options to 0px
and overflowed phones; caught by the overflow check. (2) Gallery-only `.gallery h2` style
leaked into card titles inside specimens (28px, 64px margin); scoped to `.gallery > h2`.
**Root causes:** *Fieldset/legend layout quirks* (legends aren't ordinary blocks; floats
beside a flex row collapse it). *Page-level element selectors in a gallery restyle the
components it is meant to show faithfully.*
**Standing checks added:**
- [x] Automated: `every control is at least 44px tall` on the gallery. Mutation-tested
      (buttons back to 36px → fails, naming each short button).
- [ ] Manual: gallery page styles target gallery classes or direct children only,
      never bare elements a component also uses (h2, p, ul).

### 2026-10-18 — Albert Sans replaces Avenir Next; SC-46 components in Figma
**Shipped:** Albert Sans (Ted) is the UI typeface: self-hosted 500/600, the old fallback face
removed, token/rules/checks updated. Figma: every Avenir/Roboto layer on Components (36
ranges) and the gallery page (180) moved to Albert Sans (Demi Bold→SemiBold, else Medium);
`font/family/ui` = Albert Sans. Existing Button and Text field reconciled with code (44px,
readable disabled), Checkbox/Radio rows 44px. 21 new Figma components for SC-46, bound to
Semantic variables. Foundations page left alone (Ted's exploration page; mixed fonts).
**Rework count:** 1. `resize()` after setting auto-layout sizing reset heights to FIXED, so
the Card set and fixed-width components collapsed (48px card set). Fixed by re-applying hug.
**Root cause:** the standing check from 2026-10-15 ("after any resize(), re-set sizing")
existed but the build script set sizing modes *before* resize. Order matters: resize first.
**Standing checks:**
- [ ] Figma builds: call `resize()` first, then set `primaryAxisSizingMode` /
      `counterAxisSizingMode`; check returned heights are not the resize placeholder (10px).

### 2026-10-19 — SC-46 step 1: profiles, title and level matching, dual-read
**Shipped:** `user_profiles` and `user_profile_items` tables (additive); target-title and level matching
in `role_categories.py`; alerts (`_wants_posting` in `scheduler/run_collectors.py`) and the dashboard read a
person's profile when they have one and fall back to their role categories and keywords when they don't.
`scripts/convert_profiles.py` (dry run by default, idempotent) and `scripts/compare_matchers.py` (read-only).
Nothing converts anyone yet: profiles are created when the new screens ship, because the old onboarding form
writes the old tables. Rehearsed on a Neon branch of production: old and new matchers identical for all 5
people across 29,086 open postings; dashboard shows the same roles before and after conversion; alert
matching identical; conversion is idempotent; `quality_check.py` 142/142.
**Rework count:** 2. (1) The run-isolation test's fake DB didn't know the new `get_all_user_profiles`, so 3
tests errored; caught by the suite. (2) Undoing a mutation test with `git checkout <file>` also threw away my
uncommitted real edits to that file; caught when a grep for them came back empty, and re-applied.
**Root causes:** *A new DB read added to the scheduler without updating the test's fakes.* *Reverted a test
mutation with git instead of restoring a copy, which discards uncommitted work in the same file.*
**Decisions made while building (each recorded in `docs/SC-46-decision-card.md`):** a title that states no
level passes every level (hiding it would hide most roles); existing people get `alerts_started_at` = account
creation, not onboarding, so the 2 who never finished onboarding keep their alerts.
**Standing checks added:**
- [x] Automated: `tests/test_profiles.py` (22 tests). Mutation-tested: breaking a level pattern, dropping the
      keywords from conversion, and ignoring `alerts_started_at` each fail it.
- [ ] Manual: mutation-test against a copy of the file (`cp` before, `cp` back after), never `git checkout`.
- [ ] Manual: `quality_check.py` boots the app against the database in `.env.local`. A change that reads a new
      table must run it on a Neon branch with the schema applied, and the schema goes to production before the code.

### 2026-10-19 — SC-46 step 2: the profile screen (/profile)
**Shipped:** `/profile` for first-time setup and for settings (one template, two modes), a live side panel
(`/profile/preview` returns the panel as HTML), pause and resume alerts, and the city rule in alerts and the
dashboard. `/onboarding` and the "Role preferences" link now go to `/profile`. Field Guide: `fg.chip(name=)`
and `fg.add_row(list=)`, `field-guide/js/profile.js`, a `[hidden]` rule. `quality_check.py` covers `/profile`
at every width in both modes (a second throwaway user who never onboarded). Rehearsed on a Neon branch with
headless Chromium: 44 steps (setup, error path, chips, level, unsaved count, discard, save, pause, resume,
leave warning, phone width), each with a database check; `quality_check.py` 157/157; 107 offline tests.
**Rework count:** 1. A mutation test showed no test changed the work type and expected it counted; added.
**Root cause:** *A counting function tested only on the parts the first tests happened to change.*
**Decisions made while building (recorded in `docs/SC-46-decision-card.md`):** an explicit "Any level" segment,
because a radio can't be unselected; "reached you / you opened / you applied to" use the gallery wording; the
"change vs last week" figure on This week was left out (no design for it).
**Standing checks added:**
- [x] Automated: `tests/test_profile_screen.py` (31 tests). Mutation-tested six ways; each failed it after the
      work-type test was added.
- [x] Automated: `quality_check.py` runs the profile screen's controls through the 44px check, both modes.
- [ ] Manual: a field that looks like a setting must change what Scout does. City was added to the matcher in
      the same change as its field, not left for later (the deal-breakers card was cut for the same reason).
- [ ] Manual: mutation-test against copies of files, and run each mutation against the *whole* suite.

### 2026-10-19 — SC-46 step 3: resume reading
**Shipped:** `/start` (screen 1), a "Your resume" card on `/profile` (View, Replace, Delete, or an inline dropzone),
and `dashboard/resume.py`: one call per upload to Claude Haiku 5.5 on Scout's own key, returning target titles, a
level with a one-line reason, and skills. What it reads arrives as an unsaved draft on `/profile`; nothing is saved
or alerted on until the person presses save. Caps: 3 reads per person and $5 across everyone per month (UTC), both
enforced on the server before the model is called. Every call, failed ones too, is logged in `resume_parses` with
tokens, cost, price version, model and request id. The PDF (2 MB) is stored in Postgres; Delete removes the row and
wipes the stored reads, and keeps the cost rows. New tables `user_resumes`, `resume_parses`, column
`user_profiles.level_note`. `anthropic==0.125.0` pinned; `scripts/try_resume_read.py` for one real call.
Rehearsed on a Neon branch in headless Chromium, model stubbed: 50 steps (non-PDF, read, draft, View, another
person's file and read, save, the limit and a forced 4th upload, delete, model down, spend cap, oversize, an
existing person's settings, phone); `quality_check.py` 171/171; 146 offline tests.
**Not verified:** a real call to the API (no key was configured yet). Run `python scripts/try_resume_read.py`.
**Rework count:** 2. (1) The first rehearsal expected a dropzone after deleting a resume, but that person had used
all three reads, so the limit message is right; the check was wrong. (2) The upload held a database transaction open
during the model call (up to 25s); it now commits first, with a test for the order.
**Root causes:** *A test expectation written without the rule that applies to the person in that state.*
*Held a transaction across a slow external call, which this log already warns about for production dry runs.*
**Standing checks added:**
- [x] Automated: `tests/test_resume.py` (30 tests) and the resume cases in `tests/test_profile_screen.py`.
      Mutation-tested 13 ways (price, logging, storing, PDF check, level overwrite, off-by-one limit, unknown level,
      temperature, caps, stale reason, delete form, saved-state hand-off, commit-before-call); none survived.
- [x] Automated: `quality_check.py` covers `/start` and the setup view of `/profile` at every width.
- [ ] Manual: no database transaction is open across a call to an outside service.
- [ ] Manual: a rehearsal check asserts the rule for the state the person is in (a person at a limit is not a person
      with a fresh allowance).

### 2026-10-20 — Out-of-credit API error was reported as a bad file
**Shipped:** the resume reader now treats the API's "credit balance is too low" error as "unavailable" (Scout's
problem) instead of "unreadable" (the person's file). `scripts/try_resume_read.py` now prints the API's own words
when a read fails, since the app deliberately turns every failure into a short message for the person.
**Found by:** the first real call, with the Console balance still at $0.00. The API answers an empty balance with an
HTTP 400 (`invalid_request_error`), the same status as a bad PDF, and the app mapped every 400 to "I couldn't read
that file", so a good resume would have been blamed.
**Rework count:** 1 (found live before anyone used it; nothing shipped wrong to a person).
**Root cause:** *A provider error shape the SC-42 spike marked as unverified (`[verify against a live zero-credit
key]`) was assumed, not tested.* The spike said so in writing; the build didn't carry it forward as a test.
**Standing checks added:**
- [x] Automated: a test with the real out-of-credit message maps to "unavailable"; mutation-tested (mapping removed
      -> fails).
- [ ] Manual: anything a spike or plan marks `[verify]` against a live service gets a real example before it ships,
      or a named test, or is removed from the plan. Don't let it fade into an assumption.

### 2026-10-21 — Profile screen polish: no 'Leave site?' on our own actions, progress while reading, tidier layout
**Shipped (Ted's review of the live screen):**
- Replace resume, Delete and Pause/Resume alerts no longer raise the browser's "Leave site?" dialog when you have an
  unsaved edit. Walking away from unsaved edits still asks first.
- While a resume is read: plain text that changes ("Opening your resume…" to "Almost there…") over a progress bar that
  eases toward full and never claims to finish early. The boxed "Reading your resume" message is gone. New Field Guide
  component `fg.progress`.
- The add-a-title and add-a-skill fields now sit above their chips.
- The "I read your resume and filled in what I could" banner is removed.
- The "I'm watching" strip is one compact line to the right of the page title (`fg.status(compact=True)`,
  `fg.intro` takes an aside), with a quiet Pause button.
**Found by:** the live screen, in review. The dialog reproduced exactly (edit, then upload, or edit, then Pause) on a
Neon copy before fixing.
**Rework count:** 1. At 360px the compact status beside the title made the page 3px too wide (`flex: none` on a block
that needed to wrap); the existing "mobile page reports true width" check caught it.
**Root causes:** *An unsaved-changes guard that didn't distinguish the page's own navigations from walking away.*
*A flex child that cannot shrink, placed beside a headline.*
**Standing checks added:**
- [x] Automated: `quality_check.py` now fails if an unsaved edit plus pausing alerts raises a "Leave site?" dialog,
      or if walking away from an unsaved edit stops asking. Mutation-tested (own-navigation exemption removed ->
      both checks fail).
- [x] Automated: tests that the add fields precede their chips, the banner is gone, the status is inside the title
      row, and progress exists in place of a banner (`tests/test_profile_screen.py`, `tests/test_resume.py`).
- [ ] Manual: any "unsaved changes" guard is tried both ways in a real browser: its own actions don't trip it,
      and leaving does.

### 2026-10-21 — Settings had no obvious way back to the dashboard
**Shipped:** the "Settings" label at the top right of the profile screen is now a "Back to dashboard" link
(`fg.header(back=...)`). The setup view keeps its "Getting started" label, since a new person can't use the
dashboard until they have started. The wordmark still links home.
**Found by:** Ted: "how do I go to the dashboard from this page?"
**Rework count:** 0.
**Root cause:** *The only way out was the wordmark, which doesn't read as a link.* A page a person can leave needs
a visible way out.
**Standing checks added:**
- [x] Automated: `quality_check.py` fails if settings shows no "Back to dashboard" link or it doesn't reach the
      dashboard; a test covers settings vs. setup. Mutation-tested (link removed -> both fail).

### 2026-10-21 — Trimmed four redundant items from the profile screen
**Shipped (Ted's review):** removed the "Saved. Your alerts follow this from the next scan." banner after saving, the
"What I'll match on" and "What I'll read for in each posting" group headings with their sub-lines, and the "All
changes saved." note. The save redirect no longer adds `?saved=1`. With nothing unsaved the action bar shows no note,
only the two disabled buttons; "{n} changes not saved." still shows while editing. `fg.group_label` stays in Field
Guide as a component. Browser rehearsals on a Neon copy: 46 steps (setup, settings, pause, resume, discard, leave
warning) and 61 (resume flows); `quality_check.py` 173/173; 154 offline tests.
**Rework count:** 1 (a mutation test showed the banner test never exercised the banner, since the route stopped
passing its flag; the test now passes the flag and asserts nothing renders).
**Root cause:** *Copy added in the first build to explain what the screen did, which the layout and the buttons'
state already said.* Each of the four said something already visible: the cards say what they are, the disabled Save
says nothing is unsaved, and a refreshed page says it saved.
**Standing checks added:**
- [x] Automated: tests that none of the four strings render in setup or settings (including when handed the old flag).
      Mutation-tested (each put back -> fails).
- [ ] Manual: before adding a confirmation or a heading, ask what the screen already shows. Say it once.

### 2026-10-21 — SC-61: 430 of 3,271 discovered boards failed in one run
**What happened:** The 9:26 PM (Central) run raised the health alert "13% of discovered boards failed". The database
shows 425 of the 430 were Workable (369 hot, 56 cold), all on their first failure in a row; Greenhouse and Ashby had
about 10 between them, normal noise. Workable boards had been checked without trouble in the hours before, then
nearly every request in that run was refused. Run length (6-11 min) and database connections were fine, so this was
Workable limiting us, not our run. Core-board alerts go out before the discovered-board scan, so they were not delayed.
**Fix:** once an ATS answers 5 requests in a run with 429/403, the rest of that ATS's boards are left unrequested
for that run (not counted as failures, health and queue position untouched), and the log and an hourly health alert
name the ATS. Hot Workable boards are now checked every other run instead of every run, which halves the load
(they rarely post). The 10% alert still fires for any other kind of mass failure.
**Not changed:** the 10% threshold is right; it caught this. The failure record keeps no error class per board, so the
exact status (429 vs 403) isn't visible in the database; the first lines of the next run's log will show it.
**Rework count:** 0.
**Root cause:** *Workable rate-limits per source, our request rate to it (about 380 boards every 15 min plus
rotating cold ones) was close to its limit, and nothing stopped the collector from pushing on once it was refused.*
**Standing checks added:**
- [x] Automated: tests/test_rate_limit.py (stops after the trip count, 404s don't trip it, one ATS blocked doesn't
      stop another, blocked boards aren't recorded as failed, alert names the ATS, Workable cadence covers every board).
- [ ] Manual: when adding an ATS to the discovered-board scan, check its published or observed rate limit first and
      set TAIL_PER_ATS and the cadence to stay well under it.

### 2026-10-21 — Parchment cleaned up to linen
**Shipped:** `palette.parchment` #f6f2e9 → #faf9f7 and `palette.parchment-light` #fbf7ee → #fefdfd
(Ted: page and card read too yellow and dingy; keep the ethereal feel, cleaner and a little
brighter). Chosen from four rendered options of the settings screen, then brightened. Every
surface, tint and on-action color follows through the semantic layer. Contrast re-measured and
the README updated (Ink 14.0:1, Ink 70% 5.4:1, Forest 7.9:1, disabled button 5.1:1). Figma
`_Primitives` variables updated to match; the SC-46 canvas re-linked to the new CSS.
**Rework count:** 0
**Note:** the local quality check first crashed because the local DB lacked tables added on
`main` (`user_profiles`); applying `db/schema.sql` to the local DB fixed it.
**Standing checks:**
- [ ] Before running the quality check on a fresh `main`, apply `db/schema.sql` to the local DB.

### 2026-10-22 — Alerts: a switch instead of a status line and a Pause button
**Shipped:** New Field Guide **Switch** (`fg.switch`, `.fg-switch`, `role="switch"`): 40×24 track,
Forest when on, a fixed label and a small detail line under it. It is not the Toggle: the Toggle
marks an item (Applied), while the Switch changes a setting and takes effect at once. On settings
it replaces "I'm watching. Since Oct 1. / Pause alerts" with "Alerts" plus "On since Oct 1" or
"Paused since Oct 21" (Ted's idea). `field-guide/js/switch.js` posts it with fetch and flips it
in place, so unsaved edits on the rest of the page survive. Without JavaScript it is a plain form
button: the page reloads with the switch flipped. No notice banner either way (Ted: just the switch). Gallery spec row (on, off, disabled, no detail line),
README row and Figma component added.
**Rework count:** 2 (both caught before commit by the new checks)
**Root causes:**
1. *A form control named `action` shadows `form.action`*: `sw.form.action` returned the button,
   so the fetch went to `/[object HTMLButtonElement]`, failed, and fell back to a full reload.
   Fixed by reading `getAttribute("action")`.
2. *A function-local import was copied into one route and not the other*: the no-JS post
   crashed on `resume_mod` (a NameError). The unit tests render the template, not the route, so
   only the browser check saw it.
**Standing checks added:**
- [x] Automated: quality_check flips the switch with an unsaved edit on the page. The page must
      not reload (checked with a window marker, since the fallback redirects back to the same
      URL), the edit must survive, and the detail line must say the new state. A second,
      JavaScript-disabled context checks the form fallback flips the switch and its date line.
      Mutation-tested: each check fails on its own bug.
- [ ] Manual: in page scripts, read form URLs with `getAttribute("action")`, never `form.action`.
**Note:** "Applied toggle centered on title line" @360/@390 fails locally with "no rows", on
`main` too: the local DB has no recent postings to draw. Not a regression.

### 2026-10-22 — One page header on every page
**Shipped:** The dashboard's hand-built header (an `h1` "Scout" plus its own button row) and the
settings header (wordmark plus a text link) are now one Field Guide component: `fg.header` with
the 36px wordmark first and one or two actions at the end of the row, passed as a call block
(`.fg-header-actions`). Going somewhere is a ghost button ("Role preferences" on the dashboard,
"Back to dashboard" on settings, the same button now); a second action is secondary ("Sign out").
Onboarding keeps its "Getting started" context. The wordmark went from 28px to 36px. The
dashboard's top page padding is gone, so the wordmark sits at the same height on both pages. A
ghost button at the end of the row lines its text up with the content edge. The dashboard keeps a
visually hidden `h1` ("Open roles"). Gallery row, README row and Figma component updated.
`.fg-header-link` removed.
**Rework count:** 1. The first render left the dashboard wordmark 24px lower than on settings
(page padding plus header padding), so the logo jumped between pages.
**Root cause:** *two pages each built their own header*: fonts, button styles and spacing drifted
apart because nothing compared them.
**Standing checks added:**
- [x] Automated: on dashboard and settings at every width, the page uses `header.fg-header`,
      the wordmark is 36px, there are one or two actions and each is 44px and on screen. Across
      the two pages: the wordmark styles match, the first action is the same button (class and
      computed style), and the wordmark sits at the same height. Mutation-tested (a secondary
      nav button and the old page padding both fail at every width).

### 2026-10-22 — Page headline (h1) down to 28px
**Shipped:** `.fg-display--page` (the Fraunces h1 from `fg.intro`, on settings, onboarding and
start) went from 36px (`4xl`) to 28px (`3xl`), a step under the 36px header wordmark (Ted).
Token descriptions now say which size is which. The Figma "Page intro" headline is bound to
`font/size/3xl`.
**Rework count:** 0
**Root cause of the request:** *the wordmark grew to 36px in the page-header change, the same
size as the headline under it*, so the two competed. That change should have rechecked the type
sizes next to the header.
**Standing checks added:**
- [x] Automated: quality_check checks that the settings headline is 28px at every width.
- [ ] Manual: when a header or headline size changes, look at the two together. The header wordmark
      stays a step above the page headline.

### 2026-10-22 — SC-51 slice 1: reading job descriptions (no behavior change yet)
**Shipped:** `collectors/descriptions.py` turns a role's description into plain text: Ashby and Lever
from the list response Scout already downloads (no request), Greenhouse, Workable, Rippling and
Workday with one request per role through a `FetchBudget` (run cap; a platform that answers 429/403
five times is not asked again that run, per SC-61). `collectors/http.py` now honors `Retry-After`
(capped at 30s). `db.set_posting_description` / `clear_closed_descriptions` and the two additive
`postings` columns are in `schema.sql`. Nothing calls them from the collector yet (slice 2).
**Rework count:** 2, both caught before commit. Unit tests found HTML-to-text leaving blank lines
between bullets and a lone "- " for `<li><p>`. The real-endpoint check then found Ashby's own
`descriptionPlain` carried 3+ blank lines in a row.
**Root cause:** *the unit-test fixtures were tidy, and the plain-text fields were assumed clean
while only the HTML path was cleaned.* Real payloads were the only thing that showed it.
**Standing checks added:**
- [x] Automated: tests for both HTML shapes and for plain-text tidying, and 11 mutation checks on
      file copies (budget stop, Workday path, Retry-After cap, and more) all fail when the code is
      broken. Never `git checkout` a file to undo a mutation.
- [x] Manual, done each time a platform reader changes: fetch two real roles per platform
      read-only and check for leftover tags, entities, blank-line runs and the length cap.
- [x] Schema before code: the columns were applied twice (re-runnable) to a throwaway Neon branch
      and both functions exercised there. Production has no description columns yet; apply
      `schema.sql`'s SC-51 block to production before any code that writes them ships.

### 2026-10-22 — SC-51 slice 2: the collector fetches descriptions for wanted roles
**Shipped:** `scheduler/describe.py`. A role is *wanted* when it passes at least one person's gate
(target titles, level, work type, city; old categories and keywords for people without a profile; paused
alerts don't matter). Wanted roles that are already stored get a description: from the list payload when it
has one (Ashby, Lever, Greenhouse's full core board), otherwise one request per role under a 200-request
run budget. Core roles are described after alerts are delivered, never before. A role the platform has no
text for is stored as "" so it isn't asked again. Hourly, long-closed roles lose their text. Nothing new
is stored: roles that weren't stored before still aren't (slice 2b, with the silent catch-up).
**Rework count:** 2 before commit. (1) A rehearsal with the columns missing, i.e. code shipped before the
schema, took down the whole discovered-board scan: one "which roles already have text" query sat outside
the savepoint guard. (2) The first version fetched core descriptions before alerts went out, so a big
catch-up would have delayed alerts by minutes.
**Root cause:** *two kinds of path were only tested on the happy path: the new code's own failure mode (its
table missing) and its place in the run's ordering.* Unit tests with fakes passed both times; only running
the real path on a branch showed them.
**Standing checks added:**
- [x] Automated: gate (each of title, level, work type, city, legacy users, paused alerts), the step (budget,
      failed request, nothing-to-store, nothing pending while requests run, savepoint on a database error),
      the discovered-board scan (changed, unchanged-but-newly-wanted, unchanged-and-done, columns missing)
      and "alerts before descriptions". 16 mutation checks on a copy of the repo all fail when the code is
      broken. Two first passed only because the tests were weak (a fixture that couldn't fail, an
      `AssertionError` swallowed by the code's own `except`): after a mutation survives, fix the test.
- [x] Manual, for any change to the run's order or to a table the run reads: rehearse the real
      `_run` on a throwaway Neon branch **twice**, once *before* the schema exists (the run must survive
      and say so) and once after (storing, then idempotent on the second run). Alerts, health pushes and
      pings are stubbed. Cross-check by recomputing the gate on the stored rows: wanted == described.
- [x] A wide-open gate on the same boards (700 stored on run 1, 156 left for run 2, no failures) proves
      the budget without touching production.

### 2026-10-23 — SC-51 slice 2b: discovered boards keep non-design roles that pass someone's gate
**Shipped:** a discovered board used to keep design roles only. It now also keeps any other role that
passes at least one person's gate (title, level, work type, city; their old keywords if they have no
profile). Ashby, Lever, Greenhouse, Workable and Rippling only: Workday still searches design words
only (slice 2c). A board's **first wide scan is silent**: those roles were already open, so they are
stored dated by the ATS (not "found today") and nobody is alerted. `companies.wide_scan_at` records
that it happened; after it, a new wanted role alerts like a new design role. Setting it back to NULL
asks for another silent catch-up (slice 3's job when a profile widens what is wanted). Their
descriptions come through the slice-2 step, under the same per-run budget.
**Rework count:** 0 before commit. Written from the slice-2 lesson: the column's absence was
rehearsed first.
**Root cause it guards against:** *storing more roles looks like "new roles"*, and alerting old jobs is
the one mistake nobody forgives. Silence is decided per board by a marker, not by guessing from dates.
**Standing checks added:**
- [x] Automated: first scan silent, later scan alerts, design alerts unchanged during the first wide
      scan, a board with nothing wanted still gets marked, unchanged boards cost nothing, Workday
      excluded (worker and scan), column missing means nothing non-design is stored and **nothing is
      closed**. 12 mutation checks on a copy of the repo all fail when the code is broken.
- [x] Manual rehearsal on a throwaway Neon branch with real boards and a stand-in user who wants
      "engineer": column missing (run survives, health alert says why) → first wide scan (76 stored, 0
      alerts, none dated today, 15 boards marked, Workday untouched) → repeat (0 writes) → one stored
      role deleted to look new (1 write, 1 alert).
- [x] Schema before code: `schema.sql` adds `companies.wide_scan_at`; apply it to production before the
      code ships.

### 2026-10-23 — SC-51 slice 3: a settings change that widens what is wanted triggers a quiet catch-up
**Shipped:** discovered boards only store roles somebody's gate lets through, so when a person's
settings let in more (a new target title, a broader level or "one level up", an added Work type, a
removed or changed city), roles that are already open but were never stored have to be picked up.
`role_categories.gate_widened` / `work_types_widened` decide when; the profile save and the
dashboard's Work type filter then call `ask_for_catch_up`, which sets `wide_scan_at = NULL` on every
discovered board but Workday. Each board's next scan stores the newly wanted roles **silently**
(slice 2b's first-wide-scan rule): hot boards within a run, cold ones within about 4 hours. Narrowing,
or editing only skills, asks for nothing. The request is made after the save is committed and can never
fail the save. Core boards need nothing: every role is already stored there.
**Rework count:** 0 before commit, 1 found by rehearsal (below).
**Root cause it guards against:** *a run already in flight finishes later and marks boards "done" using
the old settings*, silently cancelling a request made while it ran. `companies.wide_requested_at` plus
the database-clock time each run read everyone's settings (`DescriptionStep.settings_loaded_at`) lets a
run mark a board only if no request came after it read.
**Standing checks added:**
- [x] Automated: the widening rules (titles, levels, Work types incl. default and Any, city), both save
      routes (asks / does not ask), a failed request never raising into the save, the run handing its
      settings time to the step, and marking against that time. 14 mutation checks on a copy of the repo
      all fail when the code is broken (one first survived, "run passes no settings time", until a test
      was added for it).
- [x] Manual, on a throwaway Neon branch: column missing (run survives, feature off, health alert);
      request made through the real function (8,242 boards asked; core and Workday untouched); an in-flight
      run's marking skipped (0 of 5) and a later run's allowed (5 of 5); then two collector runs: 76
      roles stored silently, none dated "found now", 0 alerts, 15 scanned boards re-marked, the rest
      still waiting.
- [x] Found by that rehearsal: the guard compared `now()` values, which are the *transaction's start*, so
      two things in one transaction tied and the guard let the in-flight run through. Both sides now use
      `clock_timestamp()`. Lesson: compare real clock readings, never `now()`, when ordering two events.
- [x] Schema before code: `companies.wide_requested_at` (additive, in `schema.sql`). Apply it to
      production before this ships; if it isn't there the collector survives with the feature off, but
      the Work type filter and profile save would log a failed request and nothing would catch up.

### 2026-10-23 — SC-51 slice 2c: Workday boards keep non-design roles that pass someone's gate
**Shipped:** Workday only searched design words, so non-design roles never came back from it. It now
also searches each target-title phrase someone wants that the design words would not return
(`describe.extra_workday_queries`: non-design titles, or old keywords for people without a profile,
sorted, at most 6). The change marker carries each phrase's count (`design:451|product manager:184`),
so a new phrase or a moved count triggers a scan, and a quiet catch-up that is owed forces one even when
no count moved. Wanted roles are stored under the same silent first wide scan as other platforms;
Workday is no longer excluded from the catch-up request. With nobody wanting a non-design title there
are no extra phrases and Workday behaves exactly as before: no new requests.
**Paging rule (measured, not assumed):** Workday's search also matches words inside descriptions, so a
phrase's result count is mostly noise (a tenant reported 1,714 results for "product manager" and had 8
such titles). On tenants with 800 to 1,100 results, every title match was in the first five pages. An
extra search therefore stops after two pages in a row with no title containing all the phrase's words,
and never goes past 10 pages. Broad phrases ("engineer") can still outrun that: best effort, by design.
**Rework count:** 0 before commit; two weak tests found by mutation (below).
**Root cause it guards against:** *assuming a search engine's total means what it says.* The first probe
showed "design: 125 results, 0 titles containing design".
**Standing checks added:**
- [x] Automated: paging stops after two quiet pages / at the cap / at the total; titles sharing only some
      of the words are not matches; no extra phrases means exactly the old requests; markers carry each
      count; an owed catch-up forces a scan only when there are extra phrases; Workday gets the silent
      first wide scan and later alerts; the run hands the phrases to the step. 19 mutation checks on a copy
      of the repo all fail when the code is broken. Two first survived (a decoy title sharing one word;
      the run not passing the phrases), so tests were added.
- [x] Manual, throwaway Neon branch, three real tenants with product-manager titles and a stand-in user:
      stored 8, 13 and 2 real PM titles with text, none dated "found now", markers carry the phrase, repeat
      run 0 writes, a removed role with a changed count alerts once, and a catch-up request with unchanged
      markers forces the scan (9 s -> 59 s) and re-marks all three, 0 writes, 0 alerts.
- [x] Found by the rehearsal, not a defect: changing someone's keywords directly in SQL (skipping the
      app's catch-up request) made 5 old non-design roles alert. Gate changes must go through the app so
      the request is made; any script that edits what someone wants must call `request_wide_catch_up`.
- [x] No schema change in this slice.

### 2026-10-23 — SC-51 slice 4a, piece 1: the skill matching rule (no UI yet)
**Shipped:** the rule that scores a role against a person's skills, and nothing that uses it yet.
`role_categories.skill_phrases / skill_regex / skills_matched / effective_cutoff / skill_status`: a skill
matches as a whole word or phrase, any capitalisation, after bracketed text is removed from it; repeats
count once; a one-letter "skill" is not counted; the person's cutoff can never exceed the number of skills
they have; a role with no stored text is "unscored" and never hidden. `db.get_skill_matches` runs the same
rule inside Postgres, returning only a few booleans per role, not the text. No schema change, no behaviour
change for anyone.
**Rework count:** 0. The matching rule was measured on real descriptions before it was written (the card's
cutoff table), which is what changed the first design from a percent to a count.
**Root cause it guards against:** *one rule written twice drifts.* The dashboard will match in Postgres and
the preview and tests in Python, so both take the same `skill_regex` text.
**Standing checks added:**
- [x] Automated: normalising, whole-word, symbols (c++, node.js), no synonyms, repeats, no text, the cutoff
      cap, the three statuses, and the SQL's shape (one boolean per skill, text-only roles, same regex). 15
      mutation checks on a copy of the repo all fail when the code is broken. One "survivor" was a mutation
      that replaced a line with itself: check that a mutation changes something before trusting "missed".
- [x] Manual, read-only on production: Python and Postgres compared on the 735 stored descriptions, with the
      13 real skills and with awkward ones (symbols, brackets, repeats): 0 differences over 1,910 and 697
      matches. Postgres took 250 to 400 ms for 735 roles; fine now, to watch once the dashboard runs it on
      every page load.
- [x] Any change to `skill_regex` must re-run that comparison: Python's and Postgres's regex dialects are
      close but not identical.

### 2026-10-23 — SC-51 slice 4a: skills minimum on the profile and the dashboard
**Shipped:** a person can set a minimum number of their skills a role's stored text must mention
(Skills card: "Show roles that match at least [N of my skills]", 1 to 10, default no minimum). With one set,
the dashboard hides roles that mention fewer, says so ("182 roles are hidden by your skills cutoff. Show
them"), and names what each role mentions ("Mentions Figma, CSS"). A role with no stored text is never
hidden ("Not scored for your skills"). The minimum is capped at the number of skills the person has; no
skills or no minimum changes nothing and costs no lookup. The profile's live preview counts follow the
minimum. Alerts are unchanged. Nobody has a minimum yet, so nothing changes for anyone until they set one.
Reuses `fg.select` (no new Field Guide component). One additive column, `user_profiles.skill_cutoff`,
read and written only through savepoint-guarded helpers.
**Rework count:** 1. My first idea for the line on the row showed "Accessibility (WCAG 2.2)" although only
"accessibility" is matched; shown without the bracket now.
**Root cause it guards against:** *a filter that hides roles looks like a broken dashboard unless it says
what it did and what it could not judge.* So: the hidden count with a way back, the matched skills by name, and
unread roles shown, not hidden.
**Standing checks added:**
- [x] Automated: the filter (drops under the minimum and counts them, never hides unread roles, names skills as
      written, show-them keeps them with an honest line, cap at number of skills, no lookup without a minimum),
      the dashboard page, the "show more" link keeping show-them, the profile preview, the save order and the
      guarded column helpers. 20 mutation checks on a copy of the repo all fail when the code is broken (three
      first survived: the paging link, reading the saved value for the form, and the select's selected value;
      tests were added for each).
- [x] Automated, in the browser (`scripts/quality_check.py`, now 259 checks): changing the minimum counts as an
      unsaved change and putting it back clears the count. The Python tests cannot run `profile.js`, which was
      where this field could silently have been left out of the unsaved-change snapshot. Proven to fail when
      the field is dropped from the script.
- [x] Manual, throwaway Neon branch, real dashboard and real data, no mocks: with a minimum of 2 the
      dashboard goes 254 to 194 roles (60 hidden), with 4 it goes to 72 (182 hidden); every shown role has
      stored text with at least that many matches, or none (shown by rule); "show them" restores all 254. The
      minimum adds about 120 ms to a load that takes 1.8 s on that path (1810 ms to 1927 ms).
- [x] A page change that adds a column must read it through a guarded helper if the page or the collector
      would otherwise break without it (`db._optional`); the column was also applied to production first.

### 2026-10-24 — SC-53: best matches first, and a strict reading of "a design role"
**Shipped:** (1) **Ranking.** The roles a person's titles match are listed closest-first: a title that names a
seniority they wrote ("Principal Product Designer") first, then exact titles, then longer phrases over shorter,
then generic matches ("product designer" anywhere in a title); newest first among equals. Same roles, same
count, only the order: nothing is hidden by it. One saved profile exists (687 matching roles): 21 exact
seniority titles come first, 11 more that contain a seniority title, 86 exact generic ones, then 569 generic.
(2) **Strict design check** (`collectors/filters.is_strict_design_role`) for anyone who picked no role
categories and has no profile: of 11,989 stored roles that pass the loose gate only 4,555 are real design
roles; the rest were engineering and hardware with "design" in the title ("Analog IC Design Engineer"), plus
interior, apparel and instructional design. The pre-filled Role preferences for such a person are now 16 real
design titles instead of six loose words, so what they see in Role preferences is what they are matched on.
**Reality check:** all four people without a profile had already picked role categories, so (2) changes
nothing for anyone today; it protects the next person who picks nothing. (1) is what changes what the one
profile user sees. The dashboard orders the list, alerts are unaffected.
**Rework count:** 3 on the classifier before it was right: a deny-list alone kept noise ("Cafe Assistant
Manager (Design District)"), an allow-list alone lost real roles, and a team name ("Lead Product Designer |
Platform Engineering") dropped a real designer. Each was found by reading random kept and dropped titles from
the real data, not by tests.
**Root cause:** *a one-line request ("show the best matches") has several readings.* The first reading (the
design gate board note) turned out to affect nobody; asking what "best" meant, with their own numbers on the
table, found the real one. Measure who a change touches before building it.
**Standing checks added:**
- [x] Automated: 40 real design titles that must pass and 40 non-design titles that must not (engineering,
      hardware, interior, apparel, instructional, "ux" in other work); the ranking order, ties, whole-phrase
      matching, the dashboard order, and that a person without a profile keeps newest first. 18 mutation
      checks on a copy of the repo all fail when the code is broken.
- [x] Any change to the classifier or the default titles: re-read 45 random kept and 40 random dropped titles
      from `postings` (read-only) before trusting it; and rerun the before-and-after count per user.
- [x] The old-vs-new conversion test now names the real design roles the 16 default titles do not cover
      (VP of Design, UX Engineer, Design Technologist, Experience Designer) so the loss is a decision.
- [ ] `scripts/quality_check.py` was not re-run: no template, CSS or script changed, only the order of rows.

### 2026-10-24 — SC-53: the ranking was taken out again
**What happened:** the dashboard briefly listed matches "closest first". Ted had not asked for ranking: the request
was "what is set in Role preferences should show the best job matches", and the options I offered were my
guesses at it; the one he clicked was the nearest, not what he wanted. He wanted the plain rule: a job that matches
what he set is shown when it is posted, newest first as before. Removed the same day; the strict design check
(for people who picked no role categories) stays.
**Rework count:** 1 (the whole ranking feature).
**Root cause:** *I offered a menu of my own ideas instead of repeating the request back in plain words.* The
answer I should have asked for first was "show me how it works today, and what would you change?".
**Standing checks added:**
- [x] When a request is one line and could mean several things, say back what happens today in two sentences
      and ask what is wrong with it, before offering options. Options I invented are not the user's answer.
- [x] Do not add ordering, scoring or ranking to a list that is already "newest first" unless it was asked for
      by name.

### 2026-10-25 — SC-55: taps on push notifications are counted
**Shipped:** a push alert for a single new job now links to Scout (`/a/<private token>`), which logs an
`opened_alert` event and forwards to the job's own page, with no sign-in needed (a phone often has no session).
`scripts/engagement.py` has a new `from_alert` column. A link preview that only asks for headers (HEAD) is
forwarded without counting; an unknown link goes to the dashboard and reveals nothing. The token is random, one
per person and job, in one new column (`user_postings.alert_token`), read and written through guarded helpers, so
if the column is missing alerts go out with the job's own link exactly as before.
**Deliberate trade-off:** Scout's site sleeps overnight on the free plan (kept awake 6 AM to midnight Central), and
a sleeping site would make the first tap wait about a minute. So between midnight and 6 AM Central alerts keep the
direct link and those opens are NOT counted. Grouped alerts (several jobs in one push) have no single link, so they
are unchanged and not counted.
**Rework count:** 1, in my own tests: a placeholder test that asserted nothing was caught on review and replaced with
a real check of when the token helper is called.
**Root cause it guards against:** *routing a tap through a service that can be asleep or down turns a tracking
feature into an outage of the alert itself.* Hence the quiet hours, the guarded column and the fallback to the
direct link.
**Standing checks added:**
- [x] Automated: the link in the alert, the quiet-hours boundaries (5:59 off, 6:00 on, 23:59 on), the route (valid
      link forwards and counts once with no sign-in; preview not counted; unknown or address-less link goes to the
      dashboard), the token helpers (kept once made, random, missing column gives none), the whole collector run
      (link only while awake and only when a token exists; none even requested overnight) and the summary's column
      order. 18 mutation checks on a copy of the repo all fail when the code is broken.
- [x] Manual, throwaway Neon branch, real alerts: with the column missing the alert is still sent with the direct
      link; with it, the alert carries Scout's link; a tap with no sign-in forwards and counts 1, a second tap 2,
      a HEAD preview 0, an unknown link leaks nothing.
- [x] A change that puts Scout between a person and an outside page must say what happens when Scout is asleep.

### 2026-10-25 — SC-58: applied jobs leave the main list
**Shipped:** the dashboard has a **Status** filter beside Work type and Posted: *Not applied yet* (the default),
*Applied* and *All*, remembered for the session. Marking a job Applied keeps its row where it is for one more page
load, with the toggle checked and "Applied just now"; unchecking it is the undo. On the next refresh or filter
change the row leaves, and the open-roles count already excludes it. Marking returns to the same row (an anchor)
and keeps "Show more" and "Show them" as they were, so the page no longer jumps to the top and forgets where you
were. The applied state was already saved per person; nothing about it changed. No schema change, no new Field Guide
component (the filter, toggle and radio are the existing ones; the kept row's styling is page-local like the other
row classes).
**Was today's behaviour a bug?** (the card's first criterion) No: the state saved and showed the same way every time,
the row simply never left the list. The one real rough edge was the reload to the top and losing "Show more", now fixed.
**Rework count:** 1 in my own work: the kept row counted as one of the 50 shown, so "Show 50 more" miscounted by one
(found by a test I wrote for it, fixed before commit).
**Root cause it guards against:** *a confirmation row that is also a list row gets counted as both.* The kept row is
excluded from the count, from "Showing X of Y" and from the page size.
**Standing checks added:**
- [x] Automated: the three Status views and their empty state, the filter's pill and options, the choice remembered
      and an unknown value ignored (and not wiping the chosen view), the kept row (in place, checked, saying so, not a
      link, out of the count), gone on refresh, settled by a filter change, a new answer or un-marking another job,
      undo returning the job to its place, the anchor and page size on the redirect (capped), and the counts. 21
      mutation checks on a copy of the repo all fail when the code is broken (three first survived; two real gaps
      got tests, one was a cosmetic mutation).
- [x] Browser (`scripts/quality_check.py`, 277 of 277) and by hand on a throwaway Neon branch with real clicks:
      687 open roles, click Applied, 686 with "Applied just now" and the URL on the row, refresh drops it (checked by
      the job's own id, not its title: another company can have the same title), the Applied view shows it, undoing
      from there and going back gives 687, phone layout fine.
- [x] Check a row by its id, never its title, when a list can hold the same title twice.

### 2026-10-25 — SC-62: the sign-in screen shows that the email is on its way
**Shipped:** the sign-in page now says what is happening, following the design mock. The button reads "Email me a
sign-in link". Pressing it shows a working button (spinner, "Sending…", same colors and width, not disabled); the
page does not move. Then "Link sent" with a check mark, and below the button a confirmation, "Check your email" with
the address named ("If you have access, a sign-in link is on its way to <address>. It works once and expires in 15
minutes."). After 30 seconds the button becomes a secondary "Send another link". An incomplete address, too many tries
and a failed request each say so, in the same place. The form still works as a plain post with no script. New Field
Guide piece: the button's working state (`aria-busy` plus `.fg-spinner`), with a gallery section, README row and CSS.
No schema change.
**Copy I wrote that the mock did not have** (check with the designer): the failed-request message ("That didn't go
through" / "Check your connection and try again.") and a title for the bad-sign-in-link message ("That link didn't
work"). The label is now "Email" (sentence case), up from the old lower-case "email".
**SC-33 rule kept:** nothing on the page says whether an address is registered. "Too many tries" is a limit on this
device (5 links per address in 15 minutes, remembered in the browser), not the server's per-address cap, which still
answers every address identically; a test proves a registered, an unknown and a rate-limited address get the same page.
**Rework count:** 2 in my own work, both found by looking at a picture, not by a check: (1) the "Link sent" check mark
never appeared, because an SVG has no `hidden` property and my script assigned it; my browser check only read the
button's label. (2) The route's dashed trail showed through the translucent done button.
**Root cause:** *a check that reads text cannot see a missing icon or a see-through button.* Both are now checked
(the mark's size, the spinner's size and animation) and the page is photographed at desktop and phone width.
**Standing checks added:**
- [x] Automated, server: copy, wording and limits on the form, every message present and hidden, status area after the
      button as a live region, the plain-post page naming the address with "Send another link", identical answers for
      registered / unknown / capped addresses, a hostile address escaped, a bad link's reason shown. 16 mutation checks.
- [x] Automated, in the browser (`scripts/quality_check.py`, 295 checks): at rest; an incomplete address sends nothing;
      sending is busy with a drawn, turning spinner, the same width, one request, a second press ignored; sent shows
      the mark and names the address; nothing above the message moves and it sits below the button; "Send another
      link" unlocks; typing starts again; too many tries and a failed request say so; a phone has no sideways scroll;
      with no script the plain form works. 12 deliberate breakages of the page each fail a check. The request is held
      and answered by the check itself, so no email is ever sent.
- [x] Never trust `element.hidden = false` on an SVG; set the attribute.
- [ ] Not done: the Figma mirror of the Button's working state (a rebuild request for the designer; code is the source
      of truth).

### 2026-10-25 — SC-54: tester names removed from the public repo's history
**Shipped:** the repo has been public since the free Actions minutes, and two sprint write-ups
(docs/SC-42-byo-ai-key-spike.md and docs/SC-45-open-discovery-grooming.md) named testers by first name in
three lines. The current files were already clean; the history was not. History was rewritten so those lines
read "a tester": 147 commits, 18 branches, every branch tip byte-for-byte the same contents as before, only
the commit IDs changed. A full backup of the old history was made first (`before-scrub.bundle`, in the session's
scratch folder; verified complete). A fresh clone of GitHub afterwards has 0 lines mentioning a tester. The site
redeployed from the new `main` (`bf314d7`) with no change in behaviour. No accounts, database rows or sign-ins
were involved: accounts live in Neon, never in git.
**Before searching:** no real email addresses, no API keys or tokens (five provider patterns), and one
connection-string-shaped line that is a placeholder in `.env.example`.
**Rework count:** 2 in the tooling, none in the result: the first rewrite attempt failed because the shell's
plain `python3` is a stub that fails inside git's filter (use the project's own Python), and my first
verification script read the wrong column of git's output and reported "0" for the wrong reason.
**Root cause:** *names were written into documents because the people were the source of the facts.* The
documents were about testers' feedback and decisions, in a repo that was private when they were written.
**Standing checks added:**
- [x] Automated: `tests/test_no_tester_names.py` reads the tester names from `private/` at run time (so no name
      is ever written in the repo) and fails if any appears in a tracked file; it names the file, never the
      person. Skipped on machines without `private/`, so it protects the place the documents are written.
      Proven to fail when a name is added to a copy.
- [x] A verification that can't fail proves nothing: both the rewrite check and the name check were shown to
      report the "before" state (3 lines) before they were trusted to report "after" (0).
- [ ] Remaining, GitHub's side: the 20 merged pull requests keep their old commits reachable through hidden
      links (refs/pull/*) until GitHub support removes them. Not done; the names are no longer in any branch.
- [x] A local branch `backup/pre-scrub` (an older snapshot, 80 files behind `main`) still holds the old history
      on this machine only. It is not on GitHub. Do not push it.
- [x] After a history rewrite, delete stale local branches before using GitHub Desktop's Push or Sync: any of
      them would put the old commits back.

### 2026-10-25 — SC-63: "Did you apply for this one?" when someone comes back from a job
**Shipped:** a job the person has opened says **Viewed** with when (icon plus words). The job they opened *last* asks,
on its own row (a Discovery outline and a question under its details): "Welcome back. Did you apply for this one?",
"If you did, mark it Applied. You opened it 12 minutes ago.", and a **Not yet** button. Yes is the row's existing Applied
toggle (which then follows SC-58: "Applied just now"). If several jobs were opened only the latest asks and the help line
says how many others are marked Viewed. "Not yet" closes it for good until that job is opened again. It appears the moment
the tab comes back into view (a small script asks the server what is true now), and also on any reload. It never takes
focus and never blocks anything; a hidden live region announces it to screen readers. A push-alert tap counts as an open
(SC-55). No schema change: opens were already logged, and "Not yet" is a new kind of event in the same table.
**Rules chosen (check with Ted):** asked about only if opened in the last 24 hours (older opens are just Viewed); only the
single latest-opened job is ever asked about, so after "Not yet" the next-older job does not step in; a job that is not on
the current page (filtered out, or past "Show more") cannot ask, and nothing is asked about an applied job.
**Rework count:** 2, both in my own checks, none in the page: the first sign of a failure was a test that matched the hidden
`<template>` copies as well as the page; and my browser check blamed the page for a focus change that was my own click.
**Root cause:** *a check that cannot tell the thing it checks from its own scaffolding.* Tests now read the page without
its templates; the focus check is taken after the click and before the return.
**Standing checks added:**
- [x] Automated, the rule (`dashboard/return_ask.py`): nothing opened, the latest only, the 24-hour edge, older opens not counted,
      applied, "Not yet" then opened again, the next-older job not stepping in, and the help line singular and plural.
- [x] Automated, server: the question and Viewed lines on the right rows with the right help, several opens, no focus
      attributes, a live region, a job off the page, the templates the script copies, the state endpoint (JSON, never
      cached, applied jobs left out, sign-in needed) and the "Not yet" route (quiet answer for the script, back to the
      same row without it, an unknown job records nothing). 22 mutation checks on a copy of the repo.
- [x] Automated, in a real browser (`scripts/quality_check.py`, 310 checks): open a job in another tab, return, and the row asks
      with no reload and no change of focus; a second job moves the question and the first says Viewed; a reload still shows
      it; "Not yet" closes it, stays closed after a reload and asks again once the job is opened again; Applied answers it; a
      phone fits it. The job's outside page is stubbed, so nothing leaves the machine. 6 deliberate breakages of the script
      each fail a check.
- [ ] Not done: the Figma mirror of the Viewed line and the asking row (code is the source of truth).

### 2026-10-27 — SC-65: a crash that keeps happening sends one alert, not one per run
**Why:** when the database went over its quota, every run crashed and every crash pushed its own alert, a new one every
15 minutes for a day, each with the database's host name in the text. **Shipped:** when a run crashes it asks GitHub
whether the runs just before it crashed too. The first crash alerts at once; while it continues the next alert comes
only when a new two-hour stretch of the clock begins (about one reminder per two hours, "Collector has now crashed 9
runs in a row"); the first run that succeeds after crashes says once, "Collector is back". If GitHub cannot be asked
the alert is sent anyway (a duplicate beats silence). Alert text no longer carries the database address, IP numbers or
connection URL. The external watchdog (healthchecks.io) is untouched and still hears every failure. The workflow now
declares `permissions: contents: read, actions: read` and passes its own `GITHUB_TOKEN` to the collector: no new secret.
The same step also lowered the database to a fixed 0.25 compute unit (SC-65 item 2), logged on the board card.
**Rework count:** 1, caught by my own test rewrite before it left my machine. **Root cause:** *a counter used as the
timer.* The first version reminded every 8th crashed run, but GitHub returns a bounded list of runs, so in a day-long
outage the count would stop growing and the reminders would stop with it. Reminders now follow the clock; the count is
only used in the wording ("100+" when it hits the limit), and a test runs 30 hours of runs and counts 15 reminders.
**Standing checks added:**
- [x] Automated (`tests/test_crash_alerts.py`, 30 tests): the streak read (current run left out, cancelled runs ignored,
      timed-out counts as a crash, GitHub down / no token / odd answer means "unknown" and never raises), when to
      alert, the wording, nothing database-shaped in any alert, what `run()` really sends in each case (first crash,
      repeat, unknown, recovery, ordinary success; other health alerts ride with the crash; the failure ping still goes
      out when the alert is quiet), and the workflow text (read-only permission, token passed to the collect step).
      30 mutation checks on a copy of the repo, all caught (4 were first missed and led to the wiring and workflow tests).
- [ ] Not done: a real crash streak on GitHub has not been seen yet, so the first live check is the next time a run
      fails. The streak read is checked against GitHub's real answer shape in the tests, not against a live run.

### 2026-10-27 — SC-65: a warning before the Neon plan runs out
**Shipped:** each run reads the project's usage so far this billing period from Neon (with the `NEON_API_KEY` GitHub
secret): compute hours and network transfer, written to the run log. Once a day (the run that starts in the first quarter
hour of 14:00 UTC, 9 AM Central) it adds a health alert if either is at 80% or more of the $10 plan ("Neon compute is at
82% of this month's allowance (205.0 of 250 hours)"). If the figures cannot be read (Neon refuses, is down, or the record
lacks them) that daily message says "Neon usage warning is blind" instead of staying quiet, so a changed API cannot turn
the warning off unnoticed. No key: nothing happens. A failure never stops a run. Storage is not watched (0.28 of 5 GB, and
the record reports it in byte-hours).
**Rework count:** 2, both found by live runs. **Root cause:** *built on a data source nobody had read the docs for.* Version
one read usage off the project record when the console tool showed it as 0 (it had only just been refreshed); the first
real run logged "not reported". Version two used Neon's usage-history API from its docs, but that endpoint is "included
with Launch plans and above" and this project's plan answers HTTP 403. Neon's docs for plans without it point at the
project record, which by then carried real numbers (2,527 compute seconds, 59 MB transferred about six hours into the
period). Lesson: check that an API is offered on *this* plan, with a real call, before building on it; and a zero seen
early in a period is not the same as a field that is never filled.
**Not yet verified:** a warning actually firing (nothing is near 80%), and how far the record's figures lag behind real use
(Neon calls them approximate; the active-time figure was about two hours behind the clock).
**Standing checks added:**
- [x] Automated (`tests/test_quota_warning.py`, 22 tests): the conversions (seconds to hours, bytes to decimal GB), zero
      is a real answer but missing or non-numeric figures are "unknown", the 80% line for each allowance and the edges,
      the one daily run, "blind" when Neon refuses / is down / lacks the figures / several projects, the request itself
      (key, the right project's record, timeouts), the numbers and failure reason logged, and the workflow passing the
      key. 27 mutation checks on a copy of the repo, all caught.
- [ ] Not done: a real warning at 80% (see above).

### 2026-10-27 — SC-63: Open roles and Applications tabs, with "Did you apply?" and a toast
**Shipped:** the dashboard has two tabs, **Open roles** (default) and **Applications**, each with a count. An open role's row
shows one state line ("Discovered 45 minutes ago", or "Viewed 12 minutes ago" once opened) and one action spot: **Apply**
(opens the posting), which becomes **"Did you apply?" with Yes and Not yet** when you come back from that job. Not yet puts
Apply back. Yes sends the row out of Open roles at once, moves both counts, and shows a toast ("You've applied to this
role. You can find it in Applications.") with **View** (the Applications tab) and **Undo** (puts the row back). The toast
never takes focus, is announced politely, stays eight seconds and longer while pointed at or focused. Applications lists
every job applied to, newest first, as "Applied 3 days ago", with nothing to click but the job; empty, it says "No
applications yet." Removed: the Status filter, the Applied toggle on rows, the "Welcome back" sentence, help line and
outline, and the Viewed icon. New in Field Guide with gallery rows: **Tabs** and **Toast** (plus its live region).
**No schema change.** "When" for Applications is the time of the job's latest `applied` event; a job marked applied before
events were kept says just "Applied". Applications includes jobs that have since closed (you still applied to them).
**Rules kept from SC-63's first build (check with Ted):** asked about only if opened in the last 24 hours; only the latest-
opened job ever asks (after Not yet the next-older one does not step in); a job not on the current page cannot ask.
**Rework count:** 3 in my own checks, none reached a person. **Root causes:**
- *a page rule that outranks a component's own position.* The toast was drawn at the bottom of a 9,000-pixel page, not at
  the bottom of the screen, because the dashboard's `body > :not(.band) { position: relative }` beat the toast region's
  `position: fixed`. The phone check ("the toast fits the screen") caught it; the desktop screenshot hid it.
- *a fixed wait standing in for an answer.* An Undo check waited 600 ms for a database round trip; it now waits for the
  toast to go.
- *checks that cannot fail in the way that matters.* Two deliberate breakages slipped through at first ("Yes hides the row
  even if the server failed", "the toast never goes"), because no check made the server fail and the hover check never
  let the toast time out on its own. Both now have a check, and both breakages are caught.
**Standing checks added:**
- [x] Automated, the rule (`dashboard/return_ask.py`): nothing opened, the latest only, the 24-hour edge, an old latest does not
      let an older one step in, applied, "Not yet" then opened again, and the next-older job not stepping in.
- [x] Automated, server (`tests/test_applications_tab.py`, `tests/test_return_ask.py`): the tabs and counts, the default and an
      unknown tab, applied jobs out of Open roles, the Status filter and toggle gone, filters on Open roles only,
      Applications' order, wording, empty state and no controls in its rows, marking and undoing (quiet answer for the
      script, redirects without it, no new event on undo), the toast and its live region, the Apply and question markup,
      `/return.json`, and the Applications query (applied flag, newest event first, closed jobs kept). 29 mutation checks
      on a copy of the repo (one equivalent: the page cannot tell whether "applied" is read before or after filtering).
- [x] Automated, in a real browser (`scripts/quality_check.py`, 314 checks): open a job in another tab, return, and Apply
      becomes the question with no reload and no change of focus; only the latest asks; reload keeps it; Not yet restores
      Apply and stays closed after a reload; opening again asks again; a failing server makes Yes claim nothing; Yes moves
      the row, the counts and shows the toast; the toast does not take focus, is polite, left-aligned, goes by itself near
      eight seconds, and waits while pointed at; Undo restores row, counts and toast; View lands on Applications with the
      job first; Apply stays inside its card at every width and sits under the state line on a phone; the question and the
      toast fit a phone. The job's outside page is stubbed. 22 deliberate breakages of the scripts and template, all caught
      on a throwaway database branch (deleted afterwards).
- [ ] Not done: Figma mirrors of Tabs, Toast and the new row (code is the source of truth); SC-64 (alerts) and the
      Applications pipeline are not part of this.

### 2026-10-27 — Field Guide mirrored into Figma: Tabs, Toast, Switch, Progress, Button working
**Shipped (Figma file `w7hKbZWJIgb74guqh5uGUF`, Components page):** `Tab` (State=Default/Selected) and `Tabs` (two tabs on a
hairline), `Toast` (Actions=Two/One), `Switch` (On x Disabled, state in words under the label), `Progress` (Fill=0/50/100%),
and `Working` added to Button's three styles (spinner plus busy label). Fills, strokes, spacing, radii and minimum heights
are bound to the Semantic variables (the Toast's Ink fill to the `color/ink` primitive, as in the CSS); text is Albert
Sans; each has a description naming its code class or macro. The gallery page has a new "Navigation & feedback" section
with a spec row for each, built from instances. README updated. Nothing in the code changed.
**Rework count:** 0 reached Ted; 3 in my own build: cloned variants land on the page, not in the set (moved in by hand); the
first spinner was a pie wedge, not an open arc; instances cloned from the Toggle row came out squashed until the fixed-width
ones (Toast, Progress, Tabs) were sized to their components. **Root cause:** *assuming an API call put a node where the
editor would.* Each was caught by a screenshot of the result, not by the script's own return value.
**Not done (follow-ups):** Variant order inside the Button set is not grouped by style (the editor ignored the x positions
for the new variants). The job card (Open roles and Applications rows) is page-local CSS in `index.html`, not a Field Guide
component, so it is not mirrored. The Figma gallery still stops after Messages (Chips, Layout, Content not mirrored).

### 2026-10-27 — The job card is a Field Guide component (and in Figma)
**Why:** the Open roles and Applications rows were page-local CSS in `index.html` (`.posting*`), so they were neither in the
gallery nor in Figma, against the house rule that a new component goes into Field Guide first. **Shipped:** `.fg-job-list` and
`.fg-job` (+ `-lead`, `-title`, `-link`, `-subline`, `-source`, `-skills`, `-second`, `-state`, `-action`, `-question`) in
`components.css`, the `fg.job(id, title, href, company, location, source, state, skills)` macro with the action spot as its
call block, a gallery row with four states (discovered, viewed with skills line, back from the job asking, application), and the
dashboard now draws every row through the macro. No behaviour change: the browser checks, tests and screenshots are the same
as before the move. Figma: `Job card` (Action=Apply / Question / None) built from the Button instances, and a gallery row
below Progress. **Rework count:** 1 in my own checks (the gallery cards were each squeezed into half a row and the Figma
row clipped 960px cards in a 776px column); both found from screenshots, fixed by giving the states full rows.
**Root cause:** *a specimen laid out at the width of the specimen before it.* **Standing checks:** the existing 426 tests
and 314 browser checks were renamed to the new classes, and the "gallery shows every Field Guide class" check now covers
the job card's eleven.
- [ ] Not done: the Figma gallery still stops after Messages apart from the "Navigation & feedback" section.

### 2026-10-28 — SC-59: hide a job from Open roles and say why, a clearer job card, a bordered board
**Shipped (from the SC-59 card and its mock):** each Open roles card has **Apply** and a quieter **Hide** (secondary text, not
Forest) in one locked group; Hide swaps them for **"Why are you hiding?"** with a reason menu (Not my kind of role, Too
junior, Too senior, Location or remote setup, Pay, Not interested in this company, Already applied, Other) and **Skip**. A
reason or Skip hides the job: the card leaves at once, the counts move, a toast says **"Job hidden."** with Undo (no View).
**"Already applied"** is not hiding: it goes to Applications with the applied toast. Once anything is hidden the list footer
shows **"Show N hidden jobs"** on the right (pagination stays left); it opens **"Jobs you hid"** (newest first, "Hidden 2 days
ago" and the reason, an Unhide button, "Back to open roles"; focus moves to the heading; nothing hidden says so). **Unhide**
sends the job back with "Back in Open roles." and Undo. Hidden jobs are never asked about, drop off when the posting closes, and
the reason is saved per person and job (`user_postings.hidden_at`, `hidden_reason`: additive columns, applied to Neon first, on a
rehearsal branch and then production) for later profile suggestions, never applied silently. **The job card** is restyled:
company overline, title, "Remote, US" / "Hybrid, Denver, CO" / "Onsite, Austin, TX", then a blank pay line (collectors do not
capture pay yet, SC-71); the middle column says "Discovered on Ashby" over the discovery time with a quiet eye-icon **Viewed**
marker after it (no date of its own); applications read "Applied 3 days ago"; the old "Viewed 12 minutes ago" and "Found on"
lines are gone. Answers and actions are one group that never wraps apart, equal-width on a phone. The board has a 1px default
border and no shadow. Hiding is allowed at any time and does not mark a job viewed. Field Guide: `.fg-job` restyled, `.fg-job-group`,
`.fg-job-select`, `.fg-job-company`/`-pay`/`-when`/`-viewed`, the `fg.job` and `fg.job_viewed` macros, six gallery states; Figma:
Job card now has Apply / Question / Hiding / None / Unhide. No change to alerts: they fire once at discovery, before anything can
be hidden.
**Rework count:** 3 in my own checks, none reached a person. **Root causes:**
- *asking before reading the current spec.* I asked Ted three design questions from a stale local copy of the card, which had
  already been updated with all of them decided (reason menu, footer link instead of a tab, the restyle). Lesson: re-read the
  card from the board, not the copy fetched earlier in the session, before asking or building.
- *a fixed wait standing in for an answer* (again): checks waited for the toast to go and then read counts, but Undo now answers
  after a server round trip. They now wait for the card to come back.
- *a flex basis of 0 plus padding.* On a phone the menu and Skip were 132 and 166 pixels wide, not equal, because a button's
  padding is added to a basis of 0. The check caught it; the group now uses a basis of half.
**Standing checks added:**
- [x] Automated (`tests/test_hide_job.py`, 37 tests, plus the updated `test_return_ask.py` and `test_applications_tab.py`): the card's
      column order and wording, the blank pay line, state lines, Hide after Apply, the board border, the location line for 13
      real kinds of location text, hidden jobs out of Open roles and the count, the footer link and its place, the reason
      menu's options and order, the hidden list (order, when and why, Unhide only, focus, no filters, empty), hide and unhide
      routes (reason kept, Skip, no event for an Undo, unknown job, commits, no GET), return state, and the queries and schema.
      45 mutation checks on a copy of the repo; all caught except 2 that cannot change what a person sees (a hidden job passed to
      the ask rule when the page already leaves it out; the Applications tab and the hidden view, which the template guards twice).
- [x] Automated, in a real browser (`scripts/quality_check.py`, 343 checks): Hide asks why with the menu focused and nothing hidden
      yet; a failing server hides nothing; a reason hides, moves the counts, shows "Job hidden." with Undo and no View and the footer
      link; Undo restores the card, Apply and Hide, the counts and the link; Skip hides; hidden jobs stay hidden after a reload;
      the link opens "Jobs you hid" with the heading focused, no filters and when and why; Unhide and its Undo; "Already applied"
      goes to Applications; with nothing hidden the link goes; a phone fits the question, equal buttons and the toast. 25 deliberate
      breakages of the scripts, template and styles on a throwaway database branch (deleted afterwards): all caught except one
      that is equivalent (the question wraps to its own line either way).
- [ ] Not done: one run of the browser check timed out waiting for a toast and passed on the next four; I did not find the cause
      (suspect a slow database wake on the throwaway branch).

### 2026-10-28 — SC-68: the serif was rendering at weight 500 in one place
**Found:** a survey of every element set in Fraunces across the login, dashboard (all three views), profile, start and gallery
pages, at their computed weight, found exactly one offender: **"Did you apply?"** (and the same markup in the gallery) at 500.
Cause: the job card's `.fg-job p { font-weight: medium }` (specificity 0,1,1) outranked `.fg-voice` (0,1,0) on the question, a
paragraph inside the card. Everything else (wordmark, headlines, intros, the empty-state lines, "Why are you hiding?") was already 400.
**Fixed at the system level:** the card's paragraph defaults are now `:where(.fg-job) p` (lowest specificity, so a class always
wins); the font request loads Fraunces at weight 400 only (the rest of the range, 100-900, is no longer downloaded, so a stray
weight cannot render; the wordmark's rendering is unchanged to within anti-aliasing); the rule is written in the README. **Guard:**
`scripts/quality_check.py` now fails if any Fraunces text on any page computes to a weight other than 400, or if a Fraunces face
other than 400 is loaded; it also checks the two question rows in the states people see them (asking, hiding). Verified to fail
when each cause is put back (a card rule outranking the serif, the serif class set to Medium, the full weight range loaded).
**Rework count:** 0. **Root cause:** *a descendant selector outranking a class.* A component that styles `p` inside itself beats
any single-class style on one of those paragraphs; the check that would have caught it (serif weight) did not exist.
- [x] Automated: serif weight exactly 400 on every page and in the two question states; Fraunces loaded at 400 only.
- [ ] Not done: the Sprint 3 design mocks (the design canvas) have the same `.posting p` rule and set the question at 500 there; they are
      design files and were not edited.

### 2026-10-29 — SC-69: Open roles with Scout's character
**Shipped (from the SC-69 card and its mock):** **Scout's line** in the serif above the board, built from real counts ("10 new
since yesterday.", "Nothing new since yesterday.", or when caught up "You're caught up. I'll keep looking."; nothing when a filter
has emptied the list). Open roles is **grouped by day** (Today, Yesterday, Earlier this week, Last week, and Earlier for anything older; weeks run
Sunday to Saturday; each group with a true count and a hairline) and times are short ("9:40 AM" today and yesterday, "Mon" for this
week and last week, "Oct 14" beyond). Days are the person's calendar days in US Central, not UTC. Every card has a **company monogram** (two initials on a soft
palette tint; the same tint every time for a company; decorative; 40px, 36px on a phone), the company as a small-caps overline, an
18px title, tabular pay. A card that leaves (Yes or a hide) **folds closed** over 240ms, its day's count follows, and the toast
rises; with reduced motion both only fade. The **caught-up state** says so, with a faint piece of the contour line. On a phone the
monogram sits alone on the left and the state, action and pay line up with the text. New in Field Guide with gallery entries:
**Monogram, Fit (five pips and a word, display only, not on rows until SC-70), Day heading**; new tokens `font.size.title` (18px) and
`size.mono` / `size.mono-phone` (40 / 36px). Figma: Monogram (tint x size), Fit (level 1 to 5), Day heading, the Job card restyled
(desktop and phone), and gallery rows for each.
**Choices not in the card:** the design defines only Today, Yesterday and Earlier this week; after that Ted chose **Last week**
(calendar weeks, Sunday to Saturday) and anything older sits under **Earlier**; the caught-up state shows only when nothing is filtered (posted range All and Work type Any), otherwise the filter message stays
because it is truer; the card's Figma small caps are drawn as 11px capitals (Albert Sans has no small-caps feature there).
**Rework count:** 2 in my own checks. **Root causes:** *a base rule written after its media query.* The phone monogram stayed 40px
because `.fg-mono` was defined after the `@media` block that shrinks it; the phone check caught it. *a check written for the layout
it replaced.* The phone group check expected the button group to fill the card; with the new indent it fills the text column, so
the check now says that.
**Standing checks added:**
- [x] Automated (`tests/test_elevate.py`, 22 tests, plus the updated card tests): day boundaries in Central (11:59 PM vs 12:01 AM, six
      vs seven days), short times, true group counts, group order, monogram initials, a steady tint (30 names, case-insensitive),
      Scout's line for each case, the page (line above the board, groups, counts, hairlines, times, decorative monograms, no fit on rows,
      caught up vs a filter-emptied list), and the size tokens. 25 mutation checks on a copy of the repo, all caught.
- [x] Automated, in a real browser (`scripts/quality_check.py`, 366 checks): the line above the board; groups in order with a count and
      hairline; every card has a 40px aria-hidden monogram centred on the company and title lines, the same tint per company;
      small-caps company, 18px title, tabular pay; a leaving card runs the fold (a fade with reduced motion; the toast does not
      rise); the day count goes down and Undo restores it; on a phone the monogram is 36px and alone and state, action and pay line
      up with the text. 12 deliberate breakages on a throwaway database branch (deleted afterwards): all caught.
- [ ] Not done: the caught-up state is checked in unit tests and by screenshot only (the browser check's user always has jobs); the
      page does not swap to the caught-up state live when the last card leaves (it appears on the next load).

### 2026-10-28 — Figma Job card: phone states added (a gap I left, and called a limitation)
**What happened:** I mirrored the SC-59 job card into Figma at desktop width only and logged "phone state not mirrored" as a
minor not-done item. Ted pointed out the design already prescribes the phone behaviour (the question on its own line, the group
below it full width with equal buttons) and that a design system must show every state responsively; the app was right all along
(checked at seven widths from 320 to 1024 pixels: both questions visible at every one). **Fixed:** `Job card` in Figma now has
`Size=Desktop` and `Size=Phone` variants for Apply, Question, Hiding, None and Unhide (330px card, stacked, equal-width groups), and
the gallery row shows the phone states under the desktop ones. **Root cause:** *treating a responsive behaviour as optional
polish when mirroring.* The rule going forward: when a component's design has a phone layout, the Figma mirror ships with its phone
variants in the same piece of work; it is not a follow-up.
- [x] Done: Figma phone variants and gallery states. [ ] Not done: tablet width (681-1023px) is the desktop layout in the code and in Figma.

### 2026-10-29 — SC-71: pay ranges on the job card
**Shipped:** a posting's pay range is collected and the card's pay line shows it ("$150,000 - $188,000", "$45 - $60 / hour",
"£55,000 - £65,000", "$120,000+"); no pay found leaves the blank line (never a dash). **Where pay comes from:** Ashby
(`compensation.summaryComponents`, the Salary one only, asked for with `includeCompensation`), Greenhouse (`pay_input_ranges`,
asked for with `pay_transparency`, also on the light fetch of discovered boards) and Lever (`salaryRange`, already in the data) give
it as data; for every other board, and as a fallback, it is **read from the stored description**, conservatively (a range must sit
among words about pay and away from funding, equity, bonus, on-target-earnings and "total compensation + equity"; the next zone or
city listed after a range counts and several are spanned from the lowest low to the highest high; a period is only taken from a
word right beside the range or a label right before it, else only a figure of 20,000 or more is read as a year). Five additive
columns on `postings` (`pay_min`, `pay_max`, `pay_currency`, `pay_period`, `pay_source` = board or text; applied to Neon first, on a
rehearsal branch and then production). The content fingerprint ignores the bulky pay keys of the raw payload and includes the
pay only when there is some, so asking the boards for pay rewrites only the postings that have pay (verified on the branch:
249 rows once, then 0). The description step reads pay only where the board gave none. `scripts/backfill_pay.py` fills what is already
stored (dry run by default, `--sample N` for the hand check, `--write` in short batches).
**Hand check (the card's last criterion):** on a copy of the live data 722 of 11,968 stored postings have pay found (208 Lever from data,
about 420 Ashby and Greenhouse from text, the rest Workable, Workday and Rippling). I read about 120 of them beside their source text.
It found two real errors, both fixed and now tests: an Equity range merged into the base salary ("Equity: $80,000 - $100,000 / Base: $180,000 -
$275,000" read as $80,000 - $275,000), and a lower pay zone dropped (Mercury's second zone). It also found the OTE range merged into base
(Braze), two levels written "$117,000 CAD to $143,000 CAD; or $144,000 to $176,000" read as only the second, a monthly salary read as
a year (Roblox), a benefit "$950/month" setting the period of a salary, "Days 1-30" setting a day rate, and a "total compensation (base +
equity)" read as pay. After the fixes 28 of 28 ordinary readings and every unusual reading (non-dollar, hourly, very wide) matched the text.
**Not shown to testers yet:** the code ships with every pay column empty, so every line is blank until the collector rewrites a posting
or the backfill runs; the backfill is run after the sample has been seen.
**Rework count:** 0 reached Ted; 4 rounds of fixes inside my own hand check. **Root cause of those rounds:** *a rule tested only on the
example it was written for.* Each text rule was first tried on a handful of snippets; the sample of real postings broke it six times.
**Standing checks added:**
- [x] Automated (`tests/test_pay.py`, 41 tests): the three boards' parsers (Salary not bonus, cents, intervals, bi-weekly refused), what
      is believable, every wording found in the sample, every trap (funding, bonus, equity, OTE, total comp, stipend, period words in
      other sentences), spans of zones and levels, currency signs, the pay line format, the stable fingerprint (compared with the
      pre-pay formula), the upsert and description SQL, discovered boards, and the page. 49 mutation checks on a copy of the repo, all caught
      (11 first missed: each led to a test above).
- [x] Automated, in a real browser (`scripts/quality_check.py`, 370 checks, run on production and on the rehearsal copy where pay is stored): every
      pay line reads as a range, lines up with the title, uses tabular numbers, and a card with no pay keeps its blank line; 4 deliberate
      breakages caught.
- [ ] Not done: Workable, Rippling and Workday pay is read from description text only for the roles whose description Scout has stored (the ones that
      pass someone's filters); the others stay blank. Currencies are shown with their sign (CA$, A$, NZ$) or code (SEK 500,000), not converted.

### 2026-10-30 — SC-70: a fit score for each job
**What shipped:** a 0 to 10 score per job and person, shown as one to five pips on Open roles, and Scout's line counting the jobs at 4 or 5
pips ("Two look close to what you're after."). The method is the card's: requirements covered 6, the profile's skills the posting mentions 2
(SC-51's rule), title and level 2 (exact 2, one step off 1). A part that can't be judged (no resume or skills to check against, a title that
states no level, no level on the profile) is left out and the rest scaled to 10, so missing input is never a miss. 0-2 is one pip, 3-4 two,
5-6 three, 7-8 four, 9-10 five. No stored text, or requirements not read yet: no score, no pips. Applications and Hidden rows show none.
**How it runs:** `dashboard/requirements.py` reads a role's top requirements once, with the small model (the resume reader's model and
rates), on the dashboard in a background thread started by a page load, for the roles on the page being shown only (Ted, 10/29: a role nobody has looked at is never scored or paid for); the collector never holds the key. Every call is
a row in `posting_reads` (tokens, cost, price version, errors too); a monthly cap (`POSTING_MONTHLY_CAP_USD`, default $5) is checked before each
call; a service outage stops the rest; a role whose read failed is left alone for six hours. Requirements are `{label, terms}` stored on the
posting; scoring is plain matching per request, so a changed resume or profile changes the score on the next load. The resume's text is taken
with pypdf when it is uploaded (and the first time a score needs it, for earlier uploads).
**Real run (Neon branch, deleted):** 40 real roles read: $0.0148 in all (about $0.0004 a role), no errors; both real resumes gave text;
scores for the two real profiles spread over 1 to 4 pips (the skills part, hits over all saved skills, keeps most roles at 2 or 3).
**Not checked in a browser:** the quality check's test user has no profile, so it never shows pips; the pips are the Field Guide component the
gallery and `check_elevated` already check, and the data-to-page path is covered by tests that render the real template. Look at it on the live
site after the first reads.
**Rework count:** 0 reached Ted. **Root causes of rework inside my own checks:** *a rule tested on one wording* (a term "design system" did not
find "design systems": plural added), and *a check that depended on the data* (see below).
**Standing checks added:**
- [x] Automated (`tests/test_fit.py`, 37 tests): matching rule (whole word, plural, no one-letter terms), the three weights and the scaling,
      level points, pips, the line, normalizing what the model returns, every logged call, the cap (also between calls), outage, failures,
      one reader at a time, no open transaction during the call, the posting text cap, and the page (pips, line, queue, failure, no profile,
      changed resume, Applications and Hidden). 30 mutation checks on a copy of the repo, all caught (8 first missed, each led to a test).
- [x] Fixed a check that depended on the data: "cards with and without pay are the same height" failed when a job's place wrapped to two lines
      (it only allowed for a wrapped title). It now takes out the lines the title and place wrapped onto before comparing.
- [ ] Not done: no "what matched" detail, no sort or filter by fit, alerts don't use fit (the card's LATER list).

### 2026-10-30 — Viewed jobs, and "Did you apply?" that stays until answered
**What shipped:** every job you open keeps asking "Did you apply?" until you answer it (Yes, Not yet, or hide it), however long ago and however
many jobs you opened since. Before, only the one opened last asked, and only for 24 hours, so earlier questions went away and were hard to
find. A new "Viewed jobs" link in the Open roles toolbar opens a list of the jobs you opened, last opened first, with "Opened 2 days ago" on
each, the question still on the ones waiting, and no Posted or Work type filter (a job opened last week still shows). Applied and hidden jobs
are in their own lists; a job that closed drops off. `/return.json` now returns `asks` (a list) instead of `ask`.
**Rework count:** 0 reached Ted so far. **Root causes of rework inside my own checks:** *a check written for a state that stopped being true*:
"no fit line on cards until the fit score exists" and the same-height card check broke the day real fit lines showed up on the test user's
cards, a release after SC-70 shipped them.
**Standing checks added:**
- [x] Automated: `tests/test_return_ask.py` (the rule: every opened job asks, newest first, no window, applied/hidden/Not yet answer it,
      opening again asks again; the Viewed list: order, filters ignored, applied/hidden/closed left out, the question on it, empty state,
      way back, tab count; `/return.json` shape) and the browser check (two jobs both ask, also after a reload; the Viewed list; Not yet).
- [x] Replaced the stale fit check: a fit line, where there is one, is five pips and a label on the text column. The card-height check now
      compares cards with a fit line among themselves, and cards without one among themselves.
- [ ] Not done: the question can pile up for someone who opens many jobs without answering (that is the ask); no cap or "answer all"
      control. Look at how it reads for the first real users after deploy.


### 2026-11-01 — Suggested button, and one subtle outline for every outlined action
**Shipped:** New `.fg-button--suggested`: the subtle action outline, a light Forest fill
(`signal-progress-subtle`) and Forest text (6.8:1; 6.0:1 on hover), for the choice Scout points
to inside a quiet pair. Job cards: Apply is suggested and Hide is secondary (outlined), as in
Ted's mock. Yes / Not yet stay two secondary buttons, so the answer isn't nudged. New token
`--fg-color-action-outline` (Ink 18%, a card's hairline) is the one outline for actions:
secondary and suggested buttons, selects (profile and the job card's reason menu) and filter
pills. They used Ink 40%, Ink 60% and Forest 40%. Text fields keep their stronger border. README
rule 6, gallery row, README row.
**Rework count:** 1. Hide first stayed a ghost button; Ted wanted it secondary (outlined).
**Root cause:** *no rule for outlines on actions*: each control picked its own border token, so
the same kind of edge came in three strengths.
**Standing checks added:**
- [x] Automated: on the gallery, profile and dashboard, every visible outlined action (secondary,
      suggested, select, filter pill) has the action-outline color, and the gallery shows all four
      kinds. Mutation-tested: the old secondary and filter-pill outlines fail on every page.
**Figma:** new `Semantic` variable `color/action/outline` (alias of `ink/18`, stroke scope, WEB
`var(--fg-color-action-outline)`), bound on Secondary buttons, Select, Filter pill and the job card's
reason menu. Button set gains `Style=Suggested` (Default, Disabled, Working). Job card: Apply is
Suggested, Hide is Secondary.
**Note:** the container was reset; the local check DB was rebuilt from `db/schema.sql` and seeded
with sample postings (local only), so the dashboard checks have rows again.

### 2026-11-06 — SC-72 slice 1: the panel beside the list, and Prep
**What shipped:** clicking a job's title opens a panel beside the list (it pushes the list; no modal, no scrim; the open card gets the
Forest edge) that says how you line up: Scout's line ("You cover 3 of the 4 things they list."), the fit pips, what the posting asks for
marked In your resume / Not in your resume, and What I'd lead with (the top three covered requirements, by name). It is made from what is
already stored (the SC-70 requirements read, the resume text, skills and titles), so it costs nothing; a role whose requirements are not
read yet queues the ordinary background read. States: no resume (requirements without marks, Add your resume, Apply), no posting text,
still reading. Apply on a card and in the panel opens the posting; the panel stays open. The page no longer scrolls: the list and the panel
scroll in their own panes with their tops aligned, and the first scroll folds Scout's line and slims the header. Focus rules: opening moves
focus to the panel heading, Close returns it to the card, and when a row leaves (Yes or Hide) focus goes to the next row's title link and an
open panel moves to that job ("Job hidden. Now showing Evolve."); Undo returns the row and focus. Phone: the panel is a full screen sheet.
New in Field Guide: Panel, Requirement list, selected Job card (with gallery rows and README rows), `js/panel.js`. Not in this slice
(next PRs): Tailor my resume, Review, cover letter, Ready, PDF and Word, the Tailored marker, limits.
**Rework count:** 0 reached Ted so far. **Root causes of rework caught by the checks before it got to him:**
1. *A behaviour change made two old checks wrong.* A title link used to open the posting in a new tab; it now opens the panel, so the
   "come back from a job" checks waited for a tab that never came. They now open the posting the way Apply does.
2. *An entrance animation on a component that is also drawn still in the gallery.* The panel slid in from 24px to the right, so the
   three static specimens made the page 8px wider than a phone while they loaded, and the "mobile page reports true width" check failed.
   Only the page's own panel animates now.
3. *Measured a moving thing.* The new phone-sheet check read the panel's box while it was still sliding in (11px off), so it failed on a
   panel that was right. It waits for the animation to finish first, like the login artwork check.
**Standing checks added:**
- [x] Automated (`check_panel`, at 1280 and 390): the page itself does not scroll; a title opens the panel and not a new tab; focus
      moves to the heading; exactly the open card is selected and has the Forest edge; Apply has its full accessible name; no horizontal
      overflow; list and panel tops aligned; the first scroll folds Scout's line and the tops stay aligned; the top brings it back; Close
      returns focus to the card; a phone's panel fills the screen.
- [x] Automated: `tests/test_prep.py` (Scout's line, marks, lead-with, every state, escaping of posting text, sign-in).
- [x] Looked at by hand in the browser against a Neon branch: hiding the card the panel shows moves focus and the panel together and the
      toast says so once; Undo returns the row and its focus; the toast never takes focus.
- [ ] Not done: Figma mirror of Panel and Requirement list (code is ahead of Figma until it is synced). "Viewed" still means the posting
      was opened (Apply), so opening a panel does not mark a job viewed. The Applications, Viewed and Hidden lists do not open panels.

### 2026-11-06 — SC-72 slice 2: Tailor and Review
**What shipped:** in the panel, "Tailor my resume" (with "3 of 10 tailored this month" under it, and a line saying the resume and posting go
to Claude) starts a tailoring in the background. The panel shows Working (what is happening, a progress line, Cancel) and, when it ends,
Review without any press: every change with its before and after, why, and Undo (Redo once undone, "Undone" in words); a count, "Not added:
React…" for what the posting asks for and the resume lacks; Apply stays. The changes and which are kept are saved, so closing the panel or
opening another job loses nothing. A steps strip (Prep, Tailor, Apply) sits under the head. Limits: 10 per person per month (only finished
tailorings count: a cancelled or failed one, or one that found nothing to change, does not) and a Scout-wide dollar cap
(`TAILOR_MONTHLY_CAP_USD`, default 5); each says so in the panel with Apply still there. **How nothing is added:** two calls, both logged in
`tailor_calls`. Haiku reads the PDF into structure once per file and every line is checked against the PDF's text (any paraphrase throws the
read away). Sonnet 5.5 then returns *edits* (reword a line, reorder a role's bullets, reorder skills), and code throws away any edit that
changes a number, names a company or tool the resume doesn't, mentions something the resume lacks, grows the line, or isn't a permutation.
"Before" always comes from the resume, never the model. **Measured cost** (`scripts/try_tailor.py`, fake resume and posting): about $0.0076
for the first tailoring, $0.0069 after; effort `medium` cost the same as `low`. A real resume and posting should be about $0.02, so the $5 cap is
roughly 250 tailorings. New in Field Guide: Steps, Change (gallery rows, README rows), Panel stages. Not in this slice (next PR): cover
letter, Ready, PDF and Word, the Tailored marker, saving files with the application. Looks good isn't there yet, so Review ends at Apply.
**Rework count:** 0 reached Ted so far. **Root causes of rework caught by the checks before it got to him:**
1. *Applying changes in the wrong order.* A kept reorder was rebuilt from the original bullets and silently dropped a kept reword in the
   same role. Caught by a unit test (`test_kept_changes_are_made_and_the_source_is_left_alone`): rewordings are made first, reorders move the
   reworded text.
2. *Pricing by the model name the API echoes back.* Cost was chosen by comparing the response's model string, which can carry a date, so a
   real Sonnet call could have been billed at Haiku rates and undercounted against the cap. Cost is now chosen by kind of call.
3. *Counting a no-op as a mistake.* The real model sometimes "rewrites" a line to the same words; that was counted as a rejected edit, which
   would make the rejection number useless for tuning. Unchanged lines are now ignored.
4. *A check with an ambiguous selector* (the hidden error line also matched). Fixed in the check, not the app.
**Standing checks added:**
- [x] Automated (`check_tailor`, at 1280 and 390, real database, model calls faked so nothing is spent): the steps strip; the count under the
      button; focus moves to the Working stage's first line, and to Prep's after Cancel, and to Review's when it finishes by itself; a screen
      reader is told; Review lists only changes that passed the accuracy check (a rewording that adds React never reaches it) with before and
      after; Not added is listed; Undo lowers the count and keeps focus on that change's button; every button has its own name; reopening the
      job shows the same Review; a cancelled call is logged apart and doesn't count; the resume is read into structure once.
- [x] Automated: `tests/test_tailor.py` (numbers, names, the accuracy check, change building, applying kept changes, caps and the reset date,
      running one tailoring with every outcome: cancelled early and late, failed, nothing to change, a crash) and the stage and route tests in
      `tests/test_prep.py`.
- [x] Real model, once, on a fake resume and posting (`scripts/try_tailor.py`): the structure read matched the PDF line for line; the
      tailoring returned sensible reorders; rewordings were rare on a resume whose lines were already plain. Not yet tried on a real resume.
- [ ] Not done: Figma mirror of Steps, Change and the Working and Review stages. The `fallbacks` option for a refusal isn't used (a refusal
      shows the ordinary "couldn't tailor" message and doesn't count). The new tables must be applied to Neon before this is pushed.

### 2026-11-06 — SC-72 slice 3: the letter, Ready and export
**What shipped.** The optional cover letter (asked for with Tailor, or later from Review or Ready; Sonnet 5.5; written once per tailoring in the
background; free of the person's 10 but inside the Scout-wide dollar cap, logged as `tailor_calls.kind = 'letter'`). Code checks a letter before
it is shown: 60 to 330 words, every number must be in the resume, every name or tool in the resume or the company and role, nothing the posting asks
for that the resume lacks; what is in [brackets] is left for the person. A failed check writes it once more with the reason, then shows "couldn't
write one" and counts nothing. The box saves as you leave it. "Looks good" leads to Ready: PDF and Word of the resume with the kept changes, Copy
cover letter, Apply, Back to the changes; the row says Tailored; Yes saves the files with the application (Applications tab lists them) and undoing
the Yes lets them go. New in Field Guide: Check macro, Text area, Files to send, Tailored marker, and the Review/Ready letter states.
**Rework count:** 0 reached Ted so far. **Root causes caught before it got to him:**
1. *One poll address for two jobs.* The tailoring's status route also waited on the letter, so Review never opened while a letter was still being
   written. Caught by the first real-database run; the letter has its own status route and the unit test says the two don't wait on each other.
2. *The files had no name on them.* The structure read had been told to leave out the name and contact lines, so a tailored PDF would have had no
   masthead. Found by looking at the first PDF; the read now keeps a `header` (each line checked against the PDF's text) and the files use it.
3. *A letter check that was too eager in a test and too trusting in code.* In a unit test every requirement counted as missing (no resume text
   given), so a good letter was rejected; the same path in code is fed the real text. Fixed the test, kept the check.
4. *A schema test that banned the word DROP.* Widening the CHECK on `tailor_calls.kind` needs `DROP CONSTRAINT`; the two old tests now ban
   `DROP TABLE|COLUMN|INDEX|SCHEMA` instead, which is what they were protecting against.
**Standing checks added:**
- [x] Automated (`check_tailor`, 1280 and 390, real database, model calls faked): the letter is offered unticked with Tailor; asked with Tailor
      at 1280 and from Review at 390; only the letter's section changes while it is written (the changes above keep their element); focus goes to
      the section's first line; a screen reader is told; an edit is saved as the box is left; written once, no second button; Looks good moves focus
      to Ready; the PDF and Word downloads are real files with the kept changes in them and say which file and company; Apply is still there; the
      row says Tailored and loses it on Back to the changes; the files are refused while the person is back in the changes; Yes lists the files on
      Applications and they still download; undoing the Yes lets them go; the letter call is logged apart from the ten.
- [x] Automated: `tests/test_letter.py` (the letter check, drafting with a retry, the background run, one letter per tailoring, the caps, PDF and
      Word files read back, odd characters, file names) and the stage, route and download tests in `tests/test_prep.py`.
- [ ] Not done: a real model run of the letter (`scripts/try_tailor.py` doesn't write letters yet), so the real-world rate of letters the check
      throws away is unknown. Figma mirror of the new components. PDF text is Helvetica only: characters outside Latin-1 become "?". The
      SC-72 board card isn't ticked. The new columns must be applied to Neon before this is pushed.


### 2026-11-07 — SC-72: the panel's delay on open
**What shipped.** Ted reported a delay between clicking a row and the panel opening. Two causes: the panel showed nothing until the server
answered, and the server answered after 17 database round trips (the resume's text was read three times, each read being four statements
with a savepoint; the monthly usage was counted twice; two UPDATEs ran separately). Now the panel opens the moment a card is clicked with
that job's own monogram, company and title and placeholder lines (`_prep_loading.html`, filled by `panel.js` from the card), and the build
makes 9 round trips instead of 17. **Rework count:** 1 (this one, reached Ted on the live site). **Root cause:** slices 1 and 2 were only
looked at against a database a millisecond away and a server with no network latency, so a click that waits on the server felt instant in
every check. **Standing check added:** `check_tailor` holds the server's answer and requires the panel to be open with the job's company and
title, four placeholder lines and the card selected before it arrives, and to be replaced by the real panel after. Lesson for the next
panel stage: anything that waits on the server needs an immediate state in the page; count the round trips a route makes.
Not measured: the delay on the live site itself (only the trip count and the page's behaviour with the answer held).

### 2026-11-07 — SC-72: the list's scrollbar ran through the board's corners
**What shipped.** Ted pointed out that the roles list scrolled as a whole: the bordered board was the scroll container, so its scrollbar
ran the full height, over the rounded corners, unlike the panel beside it, whose head stays put and only its body scrolls. Now the board
holds still (tabs on top) and only the list under the tabs scrolls (`.board > [role=tabpanel]`), so the scrollbar starts below the tabs and
stops inside the bottom edge. The tabs are no longer sticky (nothing scrolls under them). `panel.js` watches the new scroller for the
header fold. **Rework count:** 1 (reached Ted). **Root cause:** the panel was built with a fixed head and a scrolling body, but the list it
sits beside was left as the old whole-board scroll, and no check compared the two panes. **Standing check added:** in the open-panel check,
after scrolling, the board itself must still be at 0, the list under the tabs must have scrolled, and the list must start below the tabs.


### 2026-11-13 — SC-72: the PDF ran longer than the Word file
**What shipped.** Ted exported both files: the PDF was 3 pages, the Word file 2 (and Word's own PDF export of it 2). The PDF was laid out
with its own numbers, not the Word file's: lines 1.35 x the size (Word's are Arial's 1.15 x 1.1), bigger gaps, and justified text. Now the
PDF uses the Word file's numbers (`LINE` in `resume_files.py`, same sizes, gaps, indents and margins), left-aligned text, drawn round
bullets, a heading never ends a page alone. **Rework count:** 1 (reached Ted). **Root cause:** slice 3's two files were each checked to
open and to hold the right text, never against each other, so nothing compared their layout. **Check added:** a unit test pins the PDF's
line pitch to the Word file's. Compared with the same resume exported by Pages (not Word): within a few percent (Pages spaces lines a
little tighter than Word does, so I can't confirm Word's exact page break). Not done: a look at a real Word export; resumes that fill a page to
the last line can still break a line or two differently in Word and the PDF.


### 2026-11-13 — SC-72: the cover letter read like a list of strengths
**What shipped.** Ted, after applying with the letters: strong attributes, but they read as a series of bullet points with no through line, and
claims like "I mentor designers" did nothing; they wanted the how and the result. The prompt (`letter.PROMPT`) now has the model find one
through line (what the role needs, and the thread in the resume that answers it) and tell that, with each paragraph linked by the role's
need; it gives one or two examples as what they did, how, and what changed in the resume's own numbers; it bans bare claims (a claim stays
only with its how and result, and a skill that appears only in a skills list isn't mentioned) and bans invented reasons or lessons.
Two checks the real runs exposed: the model rewrote "20%" as "a fifth", and quoted the posting's numbers ("four product teams"), so
`check_letter` now refuses a number said in words unless the resume says it that way, the prompt says to use no number outside the resume
(posting numbers too), and a paragraph's first word is no longer read as a name ("Your" was refused). `try_tailor.py --letter` runs it for
real. **Rework count:** 1 (reached Ted). **Root cause:** slice 3 was only judged on whether the letter was accurate (the check), never on whether
it read well, and no real-model letter had been read before Ted did. **Not done:** each prompt run here used the built-in fake resume, whose
bullets are thin, so how and result come out sparse; Ted's real resume will show more. Eight real letters at about $0.007 each.


### 2026-11-13 — SC-72: voice rules for the cover letter
**What shipped.** Ted gave a style rule for the letter: no "you", "your" or "yours" (name the company, team, product or role instead), no
this/that/these/those standing alone (each is followed by its noun), and every sentence specific to the posting or the resume. These are in
the prompt and enforced by `check_letter`: a draft with a second-person word outside the brackets is refused, and so is a bare
demonstrative (`vague_demonstrative`: "This shows", "I did that", "That is why"; "that" as a conjunction or relative pronoun
("a system that is shared") passes). The closing is now "Sincerely, [Name]" and the placeholders have no "your" in them ("Thank you" itself
contains "you"). **Rework count:** 0 so far (shown to Ted on a real role, Koalafi, before it ships). **Root cause of the fixtures breaking:** the
test and QC letters used "Your ..." and "Thank you", so they had to change with the rule. **Not done:** the demonstrative check is a heuristic
(a refused letter is written once more, so a false alarm costs one extra call, not a failure); the gallery specimens still show the old
"Thank you, [Your name]" wording (they are specimens, not checked).

### 2026-11-13 — SC-72: wider panel, no scroll inside the panel's scroll
**What shipped.** Ted: the right panel had a double scroll (the letter box scrolled inside the panel body) and the job list had a lot of
empty space. The panel is now `clamp(480px, 42%, 680px)` wide (was 480px), and the cover letter box grows with its text (`fitLetter` in
`panel.js` adds `is-fitted`: no scroll of its own, no resize handle), so the panel body is the only thing that scrolls. QC checks that the box shows
all its text when the letter arrives and keeps doing so while the person types. **Rework count:** 0 so far (not yet seen by Ted).
**Root cause of the double scroll:** the text area was built as a fixed-height field (14 rows), which is right for a form but wrong inside a
panel that already scrolls. **What went wrong while building it:** my first edit put the fit call in the neighbouring function (`swapChange`, same
`replaceWith` line as `swapSection`), so the QC check caught it on its first run; a string-replace on a line that appears twice should name
the function around it. **Not done:** a real look at the wider panel at several window widths (QC covers 1280 and 390, which have no overflow).

**Follow-up, same day:** Ted asked for 50/50. With the panel open the list and the panel now share the width equally (`flex: 1 1 0` on both; the panel's
minimum is 480px), replacing the `clamp(480px, 42%, 680px)` above. QC checks the two widths match (or the panel is at its 480px floor and so wider).

### 2026-11-16 — Workday: lighter schedule and a cool-off
**What shipped.** Workday refused the collector's GitHub servers from about Nov 15 22:30 UTC for over a day (the same requests from Ted's Mac
were fine; some boards still got through, so it looked like a throttle, not a ban). The per-run breaker already stopped after 5 refusals, but every
run started over, the 4 core tenants (heavy, several searches each) were outside the breaker, and a 429 on a core tenant counted as that board
"failing". Now: (1) Workday is asked less (hot tenants hourly instead of every 30 min, huge ones every 2h, core ones hourly, 3 requests at a
time instead of 6); (2) core fetches are inside the breaker and a 429 is no longer a board failure; (3) a cool-off per ATS (`ats_cooloff`, applied
to Neon before the code): after a trip the ATS is left alone for 1h, then 2h, 4h, 6h each time in a row, and one success clears it; the hourly
alert says it is paused. **Rework count:** 0 so far. **Root cause:** the breaker had no memory between runs, and its counters were reset in
the middle of the run (`_scan_tail`), so what the core stage saw was thrown away. **Cost:** new Workday roles can reach alerts up to an hour or
two later. **Not done:** nothing proves the block was caused by our request volume (it may be GitHub's shared servers); if it never lifts, the
next step is another network for Workday, which costs money.

### 2026-11-19 — Workday: one alert a day, not one an hour
**What shipped.** Ted was flooded with pipeline health alerts: 17 in 12 hours, nearly all the hourly "Workday is rate-limiting us" reminder plus
Workiva (a core Workday company) re-announcing "failed 3 consecutive cycles" each time Workday let one request through and then refused again.
Now the cool-off decides when to buzz: not on the first refusal (a blip clears itself), once on the second in a row, then at most once every
24 hours (`ALERT_EVERY_HOURS`), and once when it answers again. The scan and the start of a run no longer send reminders. Added `alerted_at` to
`ats_cooloff` (applied to Neon). **Rework count:** 0 so far. **Root cause:** I added the cool-off in the same change as the old
"remind hourly" alert and did not treat "how many phone buzzes will this cause over a multi-day block" as a design question; an alert that repeats
for as long as a problem lasts is a log, not an alert. **Standing check to add:** when adding an alert, say how often it can fire in the worst
case (a block that lasts a week) and make that number small. **Not done:** other flapping core alerts (a core Lever board timing out) still
announce after 3 failures in a row; they are rare and real.

### 2026-11-19 — Cover letter: a person's voice, a spelling check, and resume lines no longer cut mid-word
**What shipped.** Ted: the letters were "singular sentences of keyword stuffing in no person with no through line", and he saw spelling errors and
truncation. Found in the stored data: (1) two resume bullets were cut at exactly 400 characters mid-word ("...harden with each round, tr") because
`clean_structure` hard-capped every line; the limits are now generous and cut at a word (`_fit`). (2) The letters pasted the resume's bullets with a
sentence between them. Causes, all mine: the prompt said "use only the resume's words" and "every sentence names a concrete thing", so copying was
the safe move; the this/that rule was a hard rejection, so a natural draft ("That is the thread in my work") was thrown away and the retry avoided
every connecting word; and the call ran at low effort. Now: a voice-first prompt (first person, one story told in order, transitions, facts in the
model's own words, never a copied bullet), medium effort (`LETTER_EFFORT`), the this/that rule is guidance only (the no "you/your" ban is still
hard), the accuracy check accepts names and terms the posting itself uses ("Security Investigation", "PM") while the "posting asks for it, resume lacks
it" check stays strict, and a spelling check (`pyspellchecker`, words in the resume, posting, company or role are exempt) catches typos like "Heatlth".
Tried on four real postings: 3 of 4 first drafts passed, the fourth after one retry before the posting-words change. **Rework count:** 0 so far.
**Root cause:** I enforced a style rule as a code-level rejection without looking at what the rejection loop does to the model's next draft; and I
checked the letters against the rules, not by reading them as a hiring manager would. **Standing check to add:** read three real outputs end to end
before and after any prompt or rule change. **Not done:** one letter inferred a situation ("the risk was that an AI insight would show up as a bare suggestion")
from the resume's facts; the prompt forbids invented reasons but it is a judgement call. The pypdf text that feeds "Not in your resume" drops "ti", "tt"
and "fi" letter pairs ("foundatons"); not touched here.

### 2026-11-20 — SC-72: tighter panel spacing and 18px voice intro
**What shipped.** Ted's direction on the open panel: an 8px gap between the board and the panel (was 16px), the voice intro at 18px with its margin removed
(`--fg-font-size-title`; the phone rule no longer overrides it), and a smaller radius on the two sections (board and `.fg-panel`, 12px to 8px, `--fg-radius-lg`).
Tokens only; 706 tests and 543/543 checks pass. **Rework count:** 0 so far. **Not done:** the Figma file (`w7hKbZWJIgb74guqh5uGUF`) still shows 16px and 12px.
**Quality-check note:** four runs timed out loading pages right after the machine had slept (`ERR_NETWORK_IO_SUSPENDED`, then page-load and tab-return
timeouts); untouched `main` passed 543/543 and so did this branch once the machine was awake. Treat a timeout on the first page load as the machine
or network until `main` fails the same way, and rerun before changing code.

### 2026-11-20 — SC-72: the Prep footer matches the card
**What shipped.** Ted edited SC-72 on the board after PR #36 merged: Prep's footer is just Tailor my resume and Apply, with no "Write a cover letter
too" checkbox and no running count. One line sits under the buttons only when it says something new: the first time a person tailors ("To tailor, I
send your resume and this posting to Claude. I'll only say this once.") and when 2 or fewer tailorings are left; the line is tied to the Tailor button
with `aria-describedby`. The letter is written only on request from Review or Ready (unchanged, and free of the 10). The same fact now sits on the
profile page's resume card. "First time" is read from `tailor_calls` (`has_tailored`; the rows stay when a tailoring is deleted), so no schema
change. Field Guide: the panel spec shows the three footer states; the `fg.check` specimens now use a neutral label. `quality_check.py` asserts no
checkbox, the first-time line, the `aria-describedby` tie, and that a cancelled tailoring is still the first time. 705 tests and 546/546 checks pass.
**Rework count:** 0 so far. **Root cause of the gap:** I built slice 3 from my own reading of the card's old wording and never re-read the card
before calling it done; the card moved on (11/20) while the code kept the checkbox and the count. **Standing check to add:** before closing a
sprint card, read the live card and compare each acceptance line with what the panel does, not with the slice's own notes.

### 2026-11-20 — SC-72: panel header and Prep redesign (Figma 412:983)
**What shipped.** Ted redesigned the panel on the card (version of record: Figma Field Guide node 412:983). The fit now sits under the title as a
focusable thing with a tooltip (hover, keyboard focus, tap; Escape puts it away; the tooltip is its `aria-describedby`); the horizontal stepper with
connector lines is the first thing in the scrolling body (no separate steps bar); Scout's line reads "You meet 6 of the 7 attributes <company> is
looking for." and heads the list (the visible "What they're asking for" heading is now hidden but kept for screen readers); "What I would lead
with" is a Goldenrod card with Ink text and a real list. New Field Guide pieces: `fg.fit_tip` and `fg.lead` (macros), `.fg-tip*` and `.fg-lead*`
(CSS), a gallery specimen with the note showing. The tooltip says what the card says ("My estimate from the posting and your resume, not the
employer's screen."); the Figma frame shows a shorter "Estimate from posting and your resume." and the two should be reconciled.
**Verification.** 708 unit tests and 564/564 quality checks pass (a warmed Neon branch, the check run in the background). The first full run
was 563/564: the new lead card's heading came out at weight 600 on the Field Guide page because the gallery's `.spec h3` rule (one class and one
element) outranked `.fg-lead-title` (one class); the card is now `.fg-lead .fg-lead-title`. Earlier runs on cold branches timed out on page loads and on the
profile alerts switch's 5s wait (raised to 20s; untouched `main` failed the same way), and one lost the network at cleanup, so none of them counted.
**Rework count:** 1 (the weight). **Root cause:** I wrote a component's heading rule with one class and tested it only where no page rule competes; a
gallery or page that styles bare `h3` beats it. **Standing check:** the typeface check already caught it; keep heading rules in components at two
classes (`.fg-x .fg-x-title`) when the element is a bare h1-h3. **Not verified:** the new layout has not been looked at in a browser.

### 2026-11-20 — SC-72: follow Figma for copy, spacing and the footer background
**What shipped.** Ted: follow Figma (node 412:983) for everything, after PR #41. Copy: the fit tooltip is "Estimate from posting and your resume." and Scout's line
has no "Worth a look before you apply." tail. Spacing and surfaces, read from `get_design_context` and compared with a render of the gallery specimen: the
panel's radius is `--fg-radius-md` (6px, and the board matches); the header has 24px between monogram, title and close, a small uppercase Medium company line
and 2px between the title and the fit; the body pads 16px top and bottom; the step circles are 20px; requirement rows are 15px; the footer is the page surface
(it was the card surface) with 12px top, 16px bottom and 24px sides; the tooltip uses the raised surface, a subtle border and secondary text; the lead card's
list is 15px in the secondary colour; Scout's line uses the font's own line height (it was already 20px Fraunces Regular). The gallery specimens say "You meet…".
**Why it needed doing.** PR #41 built from the card's prose and a screenshot, not from the frame's numbers, so the footer background, padding and radius were
my guesses. **Standing check to add:** when a card names a Figma node, read its `get_design_context` values before building and compare a render against the
frame before opening the PR. **Not done:** the company line is 12px where Figma has 11px and the lead list indent is 20px where Figma has 22.5px (no tokens
for either); a token change needs Ted.

### 2026-11-21 — SC-72: put the off-token panel values back on tokens
**What shipped.** Ted: the panel had four values that matched Figma but not Field Guide's tokens, so Figma was changed instead of adding tokens. In Figma
(node 412:983): the company line 11px → 12px (`--fg-font-size-xs`), the gap under the header title 2px → 4px (`--fg-space-1`), and Scout's line from the font's own
line height to 135% (`--fg-font-line-height-snug`). In code: the header's row gap is `--fg-space-1` (it was half a token) and the `line-height: normal` override on
Scout's line is gone. **Not done in Figma:** the lead card's list indent is 22.5px there (the list's own hanging indent, set by the 15px font size; the plugin API
cannot change it) and 20px (`--fg-space-5`) in code; closing it means redrawing the list as one text row per point. This replaces the earlier "no tokens
for either" note: the company line is now on a token in both places.
**Why it needed doing.** The previous entry built to Figma's raw numbers, so two of them (11px, 22.5px) and the 2px gap had no token to point at; a design
value with no token is a drift waiting to happen. **Standing check to add:** when a value read from Figma is not a token, ask which side moves before building;
do not add a one-off value or round it silently. **Verification:** `scripts/quality_check.py` 564/564 on a warmed Neon branch; the first run lost the Neon connection mid-run and did not count.
**Rework count:** 0 in code. **Root cause of the original drift:** values built from Figma's raw numbers with no token behind them.
### 2026-11-21 — SC-75: open roles on a phone, more jobs above the fold
**What shipped.** Under 680px: the whole page scrolls (the list's own 100dvh box is off, the tabs are `position: sticky`, the open panel locks the page behind it);
every page's header is a 24px wordmark with 8px above and below, and the dashboard's two header buttons become one 44px account menu (a real menu: focus to the
first row, arrows, Escape returns focus); Scout's line is 16px; the filters are one row that scrolls sideways with value-only pills ("This week") and Viewed as a
pill, the open-roles count is hidden, and a filter menu opens as a sheet at the foot of the screen so the row cannot clip it; the board runs edge to edge (top border,
rounded top corners); a card's place and pay share one line (the pay wraps only if it must) and its source, time and Viewed share another ("Discovered on" stays
for a screen reader). New Field Guide pieces: `fg.filter(compact, short)`, `fg.filter_link`, `fg.account`, `.fg-job-where`, `.fg-job-pre`, `.fg-job-pay--none`, all with
gallery specimens. Desktop is unchanged (measured). Verification: 717 unit tests, `quality_check.py` 603/603 on a warmed Neon branch; the new `check_phone` measures every
item above, the fold (the first card and its buttons end above 640px, part of the second shows), the sticky tabs, the account menu's keyboard and layering, and that a wide
screen kept its header, labels, count, bordered board and place-above-pay column.
**Rework count:** 0 after "done", but four mid-build catches, each by a measurement and not by eye: (1) a long place pushed the pay to zero width in a grid, so the
place and pay moved into a flex-wrap wrapper; (2) with the body no longer clipping, a hidden-in-a-code-block `<a>` in a gallery spec widened the layout viewport to 415px
(an unescaped tag inside `<code>`); (3) the wrapper broke the card's `> p` column rule on desktop (the place fell under the monogram): the screenshot caught it and a
desktop column check now guards it; (4) the header size had to change on every page, not only the dashboard, because `check_headers_match` requires one header everywhere.
**Root causes:** *a layout rule written against one child combinator, then a wrapper added* (`.fg-job-lead > p` stops matching once a `display: contents` wrapper sits
between), and *removing `overflow: hidden` from the body exposed overflow it had been hiding*. **Standing check added:** a wide-screen column check for the card; the
horizontal-overflow check already caught the gallery. **Not verified:** a real iPhone (Safari's toolbar behaviour is modelled by a 640px fold, not observed); the account
menu with VoiceOver; the sheet-style filter menus by touch.
### 2026-11-21 — SC-73 slice 1: stages and the grouped Applications list
**What shipped.** Where each application stands is stored per person and job (`user_postings.stage`: waiting, interviewing, offer, not, mine; `stage_changed_at`;
additive block at the end of `schema.sql`, existing applied rows backfilled to waiting). Applications is grouped Waiting to hear, Interviewing, Offer, Closed (empty
groups hidden, most recent activity first inside a group), a row shows only its current status ("Waiting to hear" over "Applied 3 days ago · Tailored";
"Interviewing" over "Since Nov 4"; "Not moving forward" over "Oct 30"; "The employer closed this role", which comes from `postings.status`, not a stored stage), and
Scout's line counts what is going ("1 interview going. 3 still waiting to hear."). Over rows are dimmed by one new Field Guide piece, `fg.job(…, closed=True)` /
`.fg-job--closed`, with gallery specimens for waiting, interviewing and over. The tailored file links stay in the action spot until slice 2's panel shows them. Nothing
can move a row out of waiting yet: that is slices 2 (the panel's select) and 3 (the check-ins). Verification: 731 unit tests (14 new: grouping, status lines, the
line, the page, the SQL for apply and Undo), schema applied twice on a warmed Neon branch (idempotent; 49 applied rows backfilled), `quality_check.py` 603/603, and
screenshots of the tab at 1280 and 390 wide.
**Rework count:** 0 so far. **Known rough edge, not fixed:** on a phone a long status plus the Tailored marker wraps onto a second line that starts with the "·"
separator (the same cause as any long source name plus Viewed plus Tailored on Open roles); it wants a separator that belongs to the piece before it, in Field Guide
for every card, not a one-off here. **Not mechanically checked:** the grouped tab and the dimmed rows have no `quality_check.py` case (the check's seeded person
has no applications in other stages); the unit tests and the screenshots cover them. Add one when slice 2 can set a stage through the page.
### 2026-11-21 — SC-73 slice 2: the application panel
**What shipped.** Clicking a card in Applications opens the same side panel (a phone sheet under 680px) with the application's own content, drawn on the server
(`dashboard/applications.py`, `_application_panel.html`): *Where it stands* (Applied, waiting to hear / Interviewing / Offer / Not moving forward / Closed by me; it
saves as it changes), *History* (newest first; the last line is the application and what went with it) and *What you sent* (the tailored resume as PDF and Word, the
letter with Copy, or "You applied with your saved resume."), then Open the posting. A change moves the row to its group, updates Scout's line, shows "Moved to
Interviewing." with an Undo that takes back exactly that change (only while it is still the latest), and keeps focus on the select. The file links left the row.
`panel.js` serves both tabs (`data-panel-url` on the board). New Field Guide piece: `fg.history`; `fg.select` takes attributes. New table `application_stage_log` (additive;
undoing "applied" deletes a person's rows for the job). Verification: 749 unit tests, `quality_check.py` 623/623 on a warmed Neon branch with the schema applied twice;
the check opens the panel from a real application, downloads both files, changes the stage, watches the row move, reads the toast, Undoes, and does it at every width.
**Rework count:** 1 caught before "done", by a real run and not by tests. **Root cause:** the unit tests posted `stage=interviewing` straight to the route, so they could
not see that the page's select was named `stage-<id>` (the select macro names a field by its id), and that the script built its `FormData` *after* disabling the select
(a disabled control sends nothing). The page sent an empty stage and nothing happened. **Standing check added:** the quality check now drives the real select, not a
posted form. **Lesson for the log:** a test that bypasses the page cannot prove the page sends what the route expects; when a new control posts a form, one test must
click it.
**Not verified:** a real iPhone (the sheet), VoiceOver reading the select and History, the Copy button on Safari (the clipboard fallback is untested there).
### 2026-11-21 — SC-73 slice 3: check-ins (SC-64 built)
**What shipped.** A waiting application asks on its row: *Did you hear back?* from day 5 (Yes asks *What did they say?*: Interview, Offer, Not moving forward, which
moves the row with a toast and Undo and writes "Heard back: interview" in History; Not yet says "I'll check back in a week." and asks again on day 12), then *Should I
close it?* on day 21 (Yes, close it: closed by you; Not yet: no more check-ins). The rules are one pure module, `checkins.py`, used by the dashboard and the collector so
the row and the push cannot disagree. The collector (`scheduler/checkin_push.py`, after the new-role alerts) sends the push on days 5, 12 and 21 (so at most 3 per job):
one a day per person, jobs due together grouped ("Any word on 3 applications?", no buttons), only after 9 AM Central, never while alerts are paused or not started, and a
failed push is retried next run. A tap goes through Scout (`/a/<token>/checkin`), is counted as its own event (`opened_checkin`, not a posting opened) and lands on the row.
Columns `heard_at`, `heard_not_yet_at`, `close_not_yet_at`, `checkin_pushes` on `user_postings`, `users.checkin_pushed_on`, `application_stage_log.source` (additive, applied to
Neon first). New script `field-guide/js/applications.js` owns the list refresh and the row questions; `panel.js` uses it. Undoing "applied" now clears the answers and the push
count. Verification: 786 unit tests (37 new: every day boundary, the one-a-day and 9 AM and paused rules, the message copy, the tap, the SQL); `quality_check.py`
643/643 on the merged `main` against a warmed Neon branch with the schema applied twice (the first attempt crashed on a DNS error before any check ran, so it was rerun).
**Rework count:** 2 caught by the real run before "done". (1) The quality check passed its first width and failed the second: unapplying left `heard_at` on the row, so a
re-apply asked the wrong question. **Root cause:** state added to a row was not listed in the one place that resets the row (`set_applied`); a unit test that applies once
cannot see it, a run that applies, undoes and applies again can. (2) A check of mine read the panel before it had redrawn after Undo (the panel now redraws on an event,
after the list); the check waits for the value instead of the group. **Standing rule added in code:** every column that belongs to "this application" is cleared in `set_applied(false)`.
**Not verified:** a real push on a phone (the tests stop at the payload; the first real one will be the first check-in a person is due), VoiceOver on the row questions, a real iPhone.

### 2026-11-23 — Settings: removing a chip no longer yanks the page
**What shipped.** On Settings, removing a role title (or skill) chip handed focus back to the add box with a plain `focus()`, and the browser scrolls a focused box into view. With the box above the
fold, one click on a chip's × threw the page back up to the box (measured on the live page: 700px down, then 256 after one removal), so scrolling felt broken. `profile.js` now focuses with
`preventScroll` for both remove and add; focus still returns to the box, the page stays put. New check `check_chip_scroll` in `quality_check.py`: 24 chips, scroll to the last, remove it, the scroll
position must not move (it fails without the fix: 1292 before, 347 after).
**Rework count:** 0 after the fix; finding the cause took longer than the fix. A fresh load scrolls fine at every size (checked in headless Chromium, the built-in browser and the live page in Chrome), so the
cause was something that only happens after a click. **Root cause:** a behaviour that only shows after an interaction (focus moving) was not covered by any check, which only loaded pages. **Standing rule:** new
code that calls `.focus()` after a click passes `{ preventScroll: true }` unless moving the view is the point (the other `.focus()` calls in `field-guide/js/` were not changed or checked here).
**Also fixed (the check, not the page):** the phone check "place and pay are one line" failed on unmodified `main` against today's data (it passed 643/643 on older data). SC-75 says the pay drops to its own line
*when the two don't fit*; the check asserted one line for whatever the first card said, so a long place name failed it. It now asserts one line only when the two measure as fitting. **Root cause:** a check that read
live data and assumed its wording; same family as the other data-dependent checks.
**Verification:** 786 unit tests; `quality_check.py` 644/644 on a fresh Neon branch of today's data (the place-and-pay check is skipped on a card where the two can't share a line).
**Not verified:** this is the one scroll jump I could reproduce; if the page still feels off in another place, send the steps.

### 2026-12-04 — SC-79: a failed sign-in email answers like any other request
**What shipped.** `send_magic_link_email` raises when Resend refuses, and `/login` did not catch it: a registered address got a 500 while an unknown one got the normal page, so a wrong or unverified
`RESEND_FROM` would have broken every sign-in and shown which addresses are registered (against SC-33). The send is now caught; the answer is the same page, and the log says only the kind of failure and
the user id (never the address or link). `.env.example` shows the current sender name. Needed before the sender moves to the new domain.
**Rework count:** 0. **Root cause of the gap:** every sign-in test faked the send as succeeding. **Standing rule:** a test that fakes an outside service also covers the service refusing.
**Trade-off:** the person is told to check email when nothing went out; only the Render log shows it (the web app has no health alert).
**Verification:** 788 unit tests; `quality_check.py` 644/644 on a fresh Neon branch with only this change.
**Not verified:** a real refusal from Resend (the tests fake it).

### 2026-12-06 — SC-76 to SC-78: Scout moves to www.scoutmypath.com
**What shipped.** SC-76: scoutmypath.com is on Render with valid certificates (Cloudflare A record `@` and CNAME `www`, DNS only). Render serves `www.scoutmypath.com` and sends the bare domain on to it.
SC-77 (PR #52, PR #53): one `config.BASE_URL` (default `https://www.scoutmypath.com`; `DASHBOARD_URL` overrides it) builds sign-in, alert and check-in links and the keep-awake ping. The old Render address
302-redirects GET and HEAD requests to www with the path and query kept; POST is untouched. SC-78: the end-to-end check on the new address. SC-79: the sign-in sender stays as it was (Ted's call), so the
SPF/DKIM criterion no longer applies and no sender change shipped.
**Rework count:** 1 on the code. The patches were written for the bare domain; Render redirects the bare domain to www, so Ted chose www and the patches were amended before merging. Two non-code slips: the
first Cloudflare A record had the Render hostname in the Name field (fixed with exact steps), and my first note said no alert had gone out in a collector run without my having checked (checked afterwards: none had).
**Root cause:** the plan assumed which of the two addresses Render would treat as the main one; nobody looked until the domain was added. **Standing rule:** read what the host does with each address
(which one it serves, which it redirects) before writing the link setting, not after.
**Also found:** `quality_check.py` printed 643 on one run of unmodified `main` and 644 on later runs of the same code. The cause is not known. Read the printed total, and treat a one-off 643 as unexplained, not as data-dependent.
**Verification:** 800 unit tests. `quality_check.py` 644/644 on the deployed code (3ed37c3) on a throwaway Neon branch. Checked live: HTTPS and certificates on both addresses; http goes to https; the bare domain
redirects to www; the old address redirects to www with path and query kept; a real old alert token redirects to its job on both addresses; a sign-in link emailed from the live site starts with
`https://www.scoutmypath.com/verify` and signs in; a session renewed in `user_sessions` (last_seen_at and expires_at moved); a profile save works on the new address; one test alert sent through the real
`notify` code was tapped once and counted once as `from_alert`; the first collector run on the new code succeeded.
**Not verified:** an alert sent by the collector itself (the next real alert will show it); the job page opening on a phone after the test tap; the session cookie's Secure and HttpOnly flags in a browser; Render's
health check specifically (inferred only from the deploy being marked live); a tab left open on the old address; SPF, DKIM and DMARC results of the sign-in email; the Cloudflare proxy is still off (not decided).

### 2026-12-07 — SC-84: only invited addresses get a sign-in link (overnight agent; PR open, not merged)
**What shipped (to a PR).** An account is the invite (no new table, Ted's approved plan). `users.revoked_at` (already on Neon since 12/7 morning; now also in `db/schema.sql`) marks a removed person.
`get_user_by_email` ignores removed accounts, so `/login` answers them exactly like an address that was never invited; `verify_magic_link` refuses a link whose owner was removed after it was sent.
`db.invite_user` / `remove_user` / `restore_user` / `list_invites`: remove ends that person's sessions and unused links and keeps all their data; add never quietly restores a removed address.
The collector's recipient list (`get_all_users`) and check-in candidates skip removed people. `scripts/invite.py add | remove | restore | list` for Ted until the admin view (SC-87).
**Rework count:** 0.
**Verification:** 808 unit tests (8 new in `tests/test_invites.py`). On a throwaway Neon branch of tonight's data: the live test (invite, link signs in, remove: no link, a pending link stops working, that
session ends, another person's session and alerts untouched, profile kept, restore brings it back) passed; every existing account still has access and row counts in users, profiles, postings, events,
sessions and links were the same before and after; the collector's recipient list is identical to the old query's; the script's add, remove, refused re-add, restore and unknown-address paths behave
as written. `quality_check.py` 644/644 on the same branch, which was then deleted.
**Not verified:** anything on the deployed site (not merged; medium risk, Ted merges); a real sign-in email after the change.

### 2026-12-16 — SC-90: payments built but switched off (overnight agent; PR open, not merged)
**What shipped (to a PR).** Ted's approved plan (12/8, answers a to e as recommended). `users.plan` column, `NOT NULL DEFAULT 'early_access'` with a check that it is a known
plan, so every existing and new account is on the free early-access plan. `db.get_user_plan`. One switch: `config.payments_enabled()` is true only when `PAYMENTS_ENABLED` is exactly
`on`; it is set in no workflow, deploy file or code. `dashboard/billing.py` adds `payments_required`, which answers 404 while the switch is off. No payment route, screen, provider,
key or price was added. One change from the plan's wording: the switch is a function read at call time, not a constant read at start, so tests and a later deploy see the current value.
**Rework count:** 0.
**Verification:** 819 unit tests (11 new in `tests/test_plans.py`: the switch is off for unset, empty, "true", "ON", "on " and others; nothing in the repo sets it; the guard answers
404 off and 200 on; every app route whose path looks like pay, billing, checkout, plan, subscribe, invoice or card must be guarded (none exist); nine guessed payment paths answer 404;
no payment SDK in requirements and no provider host or card field in the code). On a throwaway Neon branch of tonight's data: the schema block applied twice (idempotent); all 5 accounts
read `early_access`; row counts in users, profiles, postings, events, sessions and links unchanged; the live test (a new account is free; an unknown plan is refused) passed, and so did
SC-84's live test. `quality_check.py` 644/644 on the same branch, which was then deleted.
**Not verified:** anything on the deployed site (not merged; medium risk, Ted merges after applying the column to Neon).

### 2026-12-16 — SC-85: request-access page (nightly run; patch only, not merged)
**What shipped (to a patch).** `/request-access`: a public page that records an email in a new `access_requests` table and nothing else (no link, no account, no email sent). Repeat requests get the same
answer. At most 30 new addresses an hour across the site; past that the page says to try again later, for listed and unlisted addresses alike (a deliberate flood of the cap could still show whether one address had asked, never who has access). A hidden field catches simple bots. Works without JavaScript.
The sign-in page gained one line: "Don't have an account? Join the waitlist".
**Rework count:** 2. The new sign-in line first pushed the route artwork outside the window at 800x600. The fix then let the "Check your email" message cover the link (found by the independent check).
**Root causes:** the artwork is sized from the sign-in card's height, so anything added to the card moves it; and the line was checked only with no message showing. **Rule:** add to that page out of the card's flow, and look at it with each status message open.
**Verification:** 823 unit tests (15 new). Schema applied twice to a throwaway local Postgres. A subset of `quality_check.py` (sign-in, waitlist states, page basics, type, artwork, gallery) 82/82 at six sizes.
**Not verified:** the full `quality_check.py` (it stopped in the phone checks on an empty local database); the real Fraunces font (blocked here); a real phone; anything deployed. The contour-line artwork
from the design is not built.

### 2026-12-17 — SC-87a: the owner's People page (overnight agent, local run; PR open, not merged)
**What shipped (to a PR).** `/admin` (`dashboard/admin.py`, `admin.html`): every account with when it was added, when it last signed in and whether it has access; Remove access asks
a second time on the same row, then calls SC-84's `remove_user` (sessions end, unused links stop, no alerts, data kept); Restore calls `restore_user`. The owner is `users.is_owner`
(new column, default false) on an account that has not been removed; everyone else, signed in or not, gets the same 404 as a made-up address, on every route. Every POST must carry an
Origin from Scout's own address (403 otherwise). The owner cannot remove themselves; the server re-reads the address from the row id. A People link shows in the owner's header (wide
screen) and account menu (phone) only. If the column is missing, `is_owner` answers false, so merging early hides the page rather than breaking the dashboard. `fg.list_row` gained an
optional actions slot (`.fg-list-actions`), with two new gallery states (with actions, confirm step). `quality_check.py` now opens `/admin` as a stand-in owner at every size.
**Rework count:** 0.
**Duplicate build:** a second nightly run (in a Claude project, no GitHub access) built the whole of SC-87 at the same time and saved it as a patch. Two copies of the same scheduled
task ran at once. Ted picks one; see the 12/17 report.
**Verification:** 856 unit tests (22 new in `tests/test_admin.py`, including a live test on a throwaway Neon branch: the flag defaults to false, only the flagged account passes, a removed
owner fails). SC-84's live test passes on the same branch. The SC-87 column applied twice there with no error; all 5 accounts read false.
**Not verified:** the full `quality_check.py`: the first attempt stopped when the Mac slept, and the second stalled on a dropped database connection at its first page, so neither
produced a total (counted as not run). The Requests tab (SC-87b). Anything deployed.

### 2026-12-22 — SC-105: GitHub's timer starts the collector (pull request; not merged)
**What shipped (to a PR).** `collect.yml` asks GitHub for a run every 15 minutes (at :07, :22, :37, :52) in place of the 6-hour backup. The outside timer stopped calling after 1 PM Central on 12/20.
**Rework count:** 0.
**Known risk:** this was tried before. With `*/30` from 9/17 to 9/21 the gaps between scheduled runs ran about 2 to 6 hours (commit c6c7335). The card asks for 20 minutes or less; only the run history after merge can say whether GitHub does better now.
**Verification:** unit tests. `quality_check.py` not run: no screen changed, and it creates a test account in the database it is pointed at.

### 2026-12-22 — SC-102: board discovery keeps names with spaces (overnight agent)
**What shipped.** `scripts/discover_boards.py` dropped any board name containing a space, so an Ashby board like "The Browser Company" was never listed. Spaces are now allowed inside a name, not at its ends;
the 63-character limit is unchanged. A trailing newline, which the old pattern let through, is now refused. The script is run by hand and never writes to the database; the collector is unchanged.
**Rework count:** 0.
**Found on the way:** the space was not why Zero Homes was missing. Ashby answers 404 for "Zero Homes" and 200 for `zerohomes`. Reejig is `reejig`. Both still have to be added to the company list.
**Verification:** 862 unit tests (6 new in `tests/test_discover_boards.py`; 2 of them fail on the old pattern). A real board with a space answers through the collector's address form (The Browser Company, 200).
My first run "without the fix" was not one (a failed `git stash` left the fix in place); redone from the committed file.
**Not verified:** a full discovery run, and how many boards have spaces: Common Crawl's index answered 503 and 504. `quality_check.py` not run: no screen or deployed code changed.

### 2026-12-23 — SC-87: the People page no longer gives itself away (overnight agent; PR open, Ted merges)
**What shipped (to a PR).** `/admin` answered OPTIONS with 200 and sent a wrong method to the dashboard, so an outsider could tell it exists. Now every method gives a visitor
who is not the owner exactly what a made-up address gives (same status, body and headers), except the doubled-slash case below. Also: a refused visitor's session is no longer renewed there (the new cookie on the "not found" was a third tell),
and Remove access / Restore answer "not found" when no account matched instead of saying it worked. Other pages still send a wrong method to the dashboard.
**Rework count:** 1 (the gap shipped in PR #58 and was already known when it merged).
**Root cause:** the first tests used only the methods the routes accept; the framework answers the others itself, before the owner check. **Rule:** a page that must look absent is compared with a made-up
address for every method, headers included (`NoMethodGivesItAway` in `tests/test_admin.py`; `quality_check.py` checks OPTIONS and PUT in the running app).
**Verification:** 866 unit tests (4 new). The live owner-flag test on a throwaway Neon branch. Only the `/admin` section of `quality_check.py` (six sizes, on the same branch): 57/57.
**Independent check: FAILED on "nobody else can tell the page exists".** A POST with a doubled slash (`/admin//people/2/remove`) is redirected to the tidy address (308) before the owner check runs; a
made-up address gives 404. Nothing can be opened or changed that way. Not fixed the same night, per the run rules. Fix the checker tried: `merge_slashes=False` on the admin routes, plus that address in the test.
**Not verified:** the full `quality_check.py`: two attempts, no total (counted as not run). Each stopped when one database connection hung for minutes; in a separate test, 1 connection in 60 hung for 13
minutes while the rest took about 0.3 seconds. This also stopped the 12/17 run, so the check needs a time limit on its connections before it can be relied on at night. Also not verified: the deployed
site. The Requests tab (SC-87b) is not built.

### 2026-12-24 — SC-87: the doubled-slash tell is closed (overnight agent; same PR #61, Ted merges)
**What shipped (to the PR).** `/admin//people/2/remove` now answers like a made-up address. The admin routes set `merge_slashes=False`, so the framework no longer sends a tidying redirect
before the owner check; the wrong-method answer also recognizes an `/admin` address however its slashes are doubled.
**Rework count:** 2 on hiding the page (OPTIONS and wrong methods, then doubled slashes).
**Root cause:** the 12/23 test tried every method but only tidy addresses. The framework answers odd addresses itself too. **Rule:** a page that must look absent is compared with a made-up address for odd
spellings of the address as well as every method (`NoMethodGivesItAway` in `tests/test_admin.py`; `quality_check.py` posts a doubled slash in the running app).
**Verification:** 866 unit tests, 3 skipped; the new addresses fail on the old code. The live owner-flag and invite tests on a throwaway Neon branch. A one-off probe of 3,976 method and address
combinations (doubled and encoded slashes, signed out and as a non-owner) against the same made-up addresses: no difference, nothing changed.
The `/admin` section of `quality_check.py` on the same branch: 58/58.
**Independent check: FAILED again on "nobody else can tell the page exists".** A WebSocket-style request (`Upgrade: websocket`) to `/admin` gets 400; a made-up address gets 404. The framework raises it
while routing, before the owner check. Also, a database error in the owner check answers 500, not 404. Nothing can be opened or changed either way. Not fixed the same night, per the run rules.
**Lesson:** three nights have each closed one tell and found another. Either refuse non-owners in one place before routing, or drop the goal: the repo is public, so the page's address is already readable in the code.
**Not verified:** the full `quality_check.py`: two attempts, no total (counted as not run). **The real cause, and a correction to the 12/23 entry:** the Mac was asleep, not the database hanging. The power log shows
it sleeping 11 times between 10:00 and 10:50 PM with the lid closed on battery, and in one test two separate connections froze for the same 157.6 seconds at the same moment. It also slept during the 12/23 run. A connection time limit would
not fix that. **Rule:** before blaming the network for a stalled night check, read `pmset -g log`. Also not verified: the deployed site.

### 2026-12-25 — SC-103: benchmark check (overnight agent)
**What shipped.** `scripts/benchmark_check.py`: for each of the ten benchmark roles, whether the company's board is listed, whether the role was collected and how long after posting, and which filter hides it.
It uses the dashboard's own matching functions, with the default design titles and remote in the US, or one saved person's (`--user <id>`). Read-only (the database session refuses writes); it asks no job site anything.
**Rework count:** 3. The independent check found that a board's first scan copies the posting time, so the script would have called those roles "within 4 hours"; it now says unknown (Workday's day-only dates too), names older open roles with the same title, and says when a shown role is past the default Posted week. Before the commit: "Never stored" claimed more than the script looks at (roles since 12/1); and the script loaded `.env.local` on import, so its tests would have put production settings in the test process.
**Rule:** a script that tests import loads its settings inside `main()`, not at the top.
**Verification:** 874 unit tests (12 new), and the same suite passes with every outgoing connection refused, with none attempted. Run against production both ways; the times match the ones measured by hand on SC-97.
**Not verified:** `quality_check.py` not run: no screen or deployed code changed. Whether the "Opal" board is the right company for the Opal Security role (taken from SC-97).

### 2026-12-27 — SC-93 step 4: the health channel name comes from a secret (pull request)
**What shipped (to a PR).** `collect.yml` reads `NTFY_HEALTH_TOPIC` from a secret in both places and falls back to the variable, so merging before the secret exists cannot silence health alerts. The unused `NTFY_TOPIC` line is gone (no code reads it, and it printed a job-alert channel name in public logs).
**Rework count:** 0.
**Root cause of the exposure:** channel names were plain Actions variables, which a public repo prints in its run logs. **Rule:** anything that works as a password, a channel name included, is a secret.
**Verification:** unit tests. `quality_check.py` not run: no screen changed, and it creates a test account in the database it is pointed at.

### 2026-12-27 — SC-99 part 1: Rippling is read from its job-board address
**What shipped.** The address Scout read began answering with a browser check on 12/17, so no Rippling board was read for 10 days. Scout now reads `api.rippling.com`'s board list and job pages. A job listed once per location becomes one posting; a stored remote or hybrid label is kept when the new list is silent; a bare state ("FL") gets "United States".
**Rework count:** 1. The first version saved the first location row in the posting, so the same job in another row order would have been rewritten every run; a test caught it.
**Rule:** when rows are merged, nothing that depends on their order goes into what is stored.
**Verification:** 877 unit tests (4 skipped). On a Neon branch, six boards saved twice: no stored label lost, nothing new on the second write. Read-only against production: 121 of 132 stored open roles on the 25 busiest boards came back under the same id.
**Not verified:** whether the new address answers GitHub's servers (the first run after the merge shows it). New remote roles whose location text does not say so will look on-site (accepted by Ted on the card). `quality_check.py` not run: no screen changed.

### 2026-12-27 — SC-99 part 2: Greenhouse is asked for fewer boards
**What shipped.** Greenhouse boards are picked by how long since each was checked (hot after 2 h, cold after 4 h, longest overdue first, at most 422 a run plus the core ones), 4 at a time instead of 8. A refusal now prints its status and Retry-After. Other sites pick exactly as before.
**Rework count:** 1. The cloud night run wrote this as a patch that only exists in a claude.ai project, so it was written again from the card.
**Rule:** a night run that cannot push leaves its change somewhere the next run can read, such as the card itself.
**Verification:** 881 unit tests (4 skipped), including a simulated 12 hours of late runs (hot under 3 h, cold under 5 h). Production counts: 1,471 hot and 3,813 cold boards, which needs exactly 422 a run if every run is on time, so late runs stretch the waits a little.
**Not verified:** whether about 503 requests a run stays under Greenhouse's limit (the next 20 runs show it). `quality_check.py` not run: no screen changed.

### 2026-12-27 — SC-87b and SC-86: the Requests tab and the welcome email
**What shipped.** `/admin` opens on waiting requests. Approve makes the account and sends the welcome email with a 24-hour sign-in link; a failed send saves nothing. Decline sends nothing.
**Rework count:** 1. An edit removed an import the page still needed; a test caught it.
**Verification:** unit tests; on a Neon branch with the send replaced: a refused send left no account and the request waiting, two presses sent one email, the link worked once and lasts 24 hours. `quality_check.py`.
**Not verified:** no real email sent, so delivery and how it looks in a mail app are unchecked. No independent check.

### 2026-12-27 — SC-91: Settings, payments switched off
**What shipped.** Settings replaces Sign out in the header: email, Sign out, Sign out everywhere, and a Plan section that says Free. New Field Guide dialog.
**Rework count:** 1. Four older tests expected Sign out in the header, and the dialog template did not import its macros.
**Rule:** an included template imports what it uses, not what the page happens to have.
**Verification:** unit tests, sign out everywhere on a Neon branch, `quality_check.py` (the dialog fits, takes and returns focus, closes three ways, and Sign out shows without scripts).
**Not verified:** a real phone and a screen reader. No independent check.

### 2026-12-27 — SC-100: requests and refusals per site
**What shipped.** Every try sent to a job site is counted, and each run saves one row per site (requests, 429s, 403s, retries, paused, boards asked and skipped). `scripts/site_requests.py` prints them. A crashed run still tries to save its counts; a failed save prints one line and the run carries on.
**Rework count:** 0. Written from the card, because the cloud run's patch could not be read from the Mac.
**Verification:** unit tests; on a Neon branch the table block ran twice, a small real run saved 8 requests where 8 were sent, and deleting the run removed its rows.
**Not verified:** a full production run against its log (the next runs show it). `quality_check.py` not run for this change: no screen changed.

### 2026-12-28 — SC-91: Settings window matched to its design
**What shipped.** "Free" is large (`--fg-font-size-4xl`), the gap between the two cards is `--fg-space-5`, and the close X is the designed 18px drawn icon.
**Rework count:** 1. SC-91 first shipped without a side-by-side comparison with the design frames.
**Root cause:** the screen checks compare against the last build, not against the design, so a wrong first build passes. Compare sizes and spacing with the frame before the first pull request.
**Verification:** `quality_check.py` 840/840; screenshots at 1280 and 390 wide.

### 2026-12-28 — SC-94: job alerts inside Scout (web push)
**What shipped.** Scout can be added to a Home Screen; Settings turns alerts on per device (all the SC-95 states) and sends a test; new jobs and check-ins go by web push; an email backup, built and switched off; a script to move testers off ntfy.
**Rework count:** 2. A new component reused the name `.fg-steps` and inherited the old component's layout; the first key check accepted any text as a private key.
**Root cause:** no check for a class name already taken (added to `quality_check.py`); base64 decoding ignores bad characters unless the result is checked.
**Verification:** unit tests; on a Neon branch a full collector run with one made-up job sent one push to the person with a device, one email to the person without, nothing real; the browser states driven with a stand-in push service; a tap opens the job's panel.
**Not verified:** a real push to a real phone, watch or browser (needs the live key); a real email.

### 2026-12-28 — SC-106: Workday read by its own job on Render
**What shipped.** `COLLECT_ONLY` / `COLLECT_SKIP` split the collector; GitHub skips Workday and warns if the Render job stops for 3 hours; a full read per board once a day; `scripts/workday_switch.py` makes the catch-up silent.
**Rework count:** 0 in the code. The rehearsal's first "job stopped" check was wrong (the test left a newer main run in the copy).
**Verification:** unit tests; on a Neon branch with Workday answers made up: first read stored roles with no alerts, a second alerted, the main run asked no Workday board, the warning fired once.
**Not verified:** real Workday answers at volume from Render (a 10-request test got 8 answers and 2 refusals, so the 5-refusal pause may trip).

### 2026-12-28 — SC-94: at most one backup email per person every 3 hours
**What shipped.** Roles found inside the 3 hours, or past the daily limit, wait in `alert_email_queue` and go out with the next email; dropped after 24h, on removal, or once a device is turned on.
**Rework count:** 0.
**Root cause of the gap:** the card gained the limit after the sender was built, and the build was not rechecked against the card before merging.

### 2026-12-28 — SC-93: one phone push for urgent "Needs you" items
**What shipped.** `scripts/push_needs.py` (dry run unless `--send`), `notify_needs_you` on the health channel, held until 7 AM Central, at most one a night.
**Rework count:** 0.
**Not verified:** a real push on the phone, and ntfy holding a message overnight.

### 2026-12-28 — SC-106: ask Workday slowly from Render
**What shipped.** One Workday request every 3s, 20s wait and four tries after a refusal, pause only on 5 refused boards in a row, smaller batches and fewer descriptions in the Workday job.
**Rework count:** 1 (the first live run was refused 29 of 39 and paused).
**Root cause:** the go/no-go test sent 10 requests; the real run sends hundreds, and Workday's refusals only show at volume. Test a rate limit at the volume the job will use.
**Verification:** unit tests; two 30-request probes from Render (19/30 answered at one per 4s; 8 of 16 refusals answered 20s later).

### 2026-12-28 — SC-106: Workday every 2 hours, daytime only
**What shipped.** Ted's schedule: each Workday board every 2 hours from 8 AM Eastern to 8 PM Pacific (accounts hold no time zone), longest unchecked first, at most 40 a run.
**Rework count:** 2 (pacing, then schedule).
**Root cause:** the collector's cadence was designed around what we wanted to read, not what Workday will answer.
**Verification:** unit tests, including a simulated day. **Not verified:** that Workday answers at this rate.

### 2026-12-28 — SC-94 fixes from the independent check
**What shipped.** Push addresses are checked strictly and redirects are never followed (a signed-in person could make the server connect elsewhere); a dead or refusing device falls back to email; a refused email keeps its roles; sign out turns alerts off on that device (everywhere: on all); Settings shows the iPhone steps and "Blocked" even when another device is on; `switch_to_web_push.py off` leaves testers without a device on ntfy.
**Rework count:** 1 (the check ran after the merge).
**Root cause:** merged before the independent check; an allow-list was checked with one URL parser while another made the connection; tests covered the happy path of each sender.

### 2026-12-28 — Ashby hybrid jobs showed as Remote
**What shipped.** The Ashby collector reads the company's stated work type first; `isRemote` decides only when none is stated. 529 open design roles were stored as remote though the company says hybrid. Stored rows correct themselves on each board's next read, with no alerts.
**Rework count:** 0.
**Root cause:** we took a field's name (`isRemote`) for its meaning and never compared it with `workplaceType` on a real board. When a source gives two fields for one fact, compare them on real data.

### 2026-12-28 — SC-106: Workday design boards first, about once a day
**What shipped.** Each board is due every 20 hours instead of every 2; boards with a product or UX design role open are read first; a refused board keeps its place; a full read every third day.
**Rework count:** 3 (pacing, schedule, then this).
**Root cause:** the 2-hour schedule was set before measuring how many boards one run really gets through (about 6 of 40 planned). Measure throughput on one real run before promising a cadence.

### 2026-12-28 — SC-94: several-jobs tap, endless retries, and who gets the email backup
**What shipped.** The several-jobs push has a tracked link to Open roles. A device that refuses a check-in is tried once a day, not every run. The email backup now skips anyone still on ntfy, and new accounts start off ntfy.
**Rework count:** 0.
**Root cause:** the email backup was written as "no device means email", and nobody asked who already hears from us another way. Before switching a new channel on, list who it would reach today.

### 2026-12-28 — Outage warnings were being refused
**What shipped.** A health channel saved as "ntfy.sh/name" is now read as its name, in the collector and the failed-run step.
**Rework count:** 1 (the phone instructions copied the address form too).
**Root cause:** the channel was set by hand and never tested end to end; a warning that only fires when something breaks was failing silently. Send one test after changing any alert setting.

### 2026-12-28 — SC-108: cold boards are picked by how long they have waited
**What shipped.** Ashby, Lever, Workable and Rippling cold boards are due after 4 hours unchecked, longest first, at most a sixteenth of a site's per run. Hot, Greenhouse and Workday picking are unchanged.
**Rework count:** 0. **Changed from the card:** it asked for hot boards to be due after 2 hours; measured first, they are read about every 12 minutes, so that would have slowed them tenfold.
**Root cause being fixed:** boards were picked by the clock's quarter hour, so a run that never started skipped its slice for 4 more hours (20 of 96 quarter hours had no run on 12/28).

### 2026-12-28 — SC-106: the Workday job crashed when its first boards were slow
**What shipped.** The scan saves its database work before it asks the first (core) boards, and reconnects afterwards if the connection was dropped. The discovered-board scan already did both.
**Rework count:** 1 (a fault in the SC-106 job, found by the night run).
**Root cause:** Neon closes a connection that sits inside a transaction for 5 minutes. The core fetch used to take seconds, so an open transaction was harmless; Workday's slow pace and retries stretched it past 5 minutes. 5 Workday runs on 12/28 crashed this way, before saving their results or their pause. When a step gets slower, check what is held open while it waits.
**Verified:** the new test fails without the fix with the same error; on a throwaway Neon branch (idle limit shortened to 15 s) the old code crashed and the new code finished; all unit tests; `quality_check.py` 841/841.
**Not verified:** a real slow Workday run on Render after the merge.

### 2026-12-28 — SC-110: the site showed Render's "waking up" page during the day
**What shipped.** The Workday job on Render also visits the site: at the start, every 5 minutes while running, and at least 2 minutes after the start.
**Rework count:** 0.
**Root cause:** the only wake-up visits came from GitHub's schedule, which skips runs; the site fell asleep about 15 times on 12/28 between 6 AM and midnight. Nothing checked that the visits were actually close enough together.

### 2026-12-28 — SC-108 follow-up: a late run takes a bigger share of the quiet boards
**What shipped.** The per-run share grows with the time since the last run, up to double.
**Rework count:** 1. **Root cause:** the share was sized for a run every 15 minutes. The replay used a whole day's run times, which averaged out; that evening runs came about 25 minutes apart and the queue never caught up. I also told Ted it would catch up within an hour without checking. Test a schedule change against the worst stretch, and check before saying it has recovered.

### 2026-12-30 — SC-115: the Level setting hid titles the person had typed
**What shipped.** A posting matching a typed title that names a level ("Senior Product Designer") counts whatever Level says.
**Rework count:** 1. **Root cause:** two settings were combined with "and" without asking what happens when they disagree. Ted saved Level = Principal with Senior and Staff titles in the list, and their list went empty with nothing on screen saying why.

### 2026-12-30 — SC-112: Workday reads fell to 8 boards a day
**What shipped.** Each board is read as the first page of two searches. A run that was answered at all is not followed by a pause.
**Rework count:** 2 (SC-106 and its follow-up). **Root cause:** we tuned the pace against refusals without counting requests per board (about 15) or checking what the 5-in-a-row pause does when half of all requests are refused: it fired on chance and climbed to 6 hours. Comparing with a second connection (0 refusals in 338) should have been the first test, not the last.

### 2027-01-01 — SC-120: GitHub's timer stopped starting the main run
**What shipped.** The Render job, which is on time, starts the main run when none has started for 20 minutes.
**Rework count:** 2 (SC-105's move to GitHub's own timer, then this). **Root cause:** the only thing that started the collector was a timer the host calls best effort, and dropping the earlier outside starter left no second way. A stall showed only as the outage watchdog going quiet.
