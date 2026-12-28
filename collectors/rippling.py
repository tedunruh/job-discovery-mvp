import re

from collectors.http import request_with_retries

# Rippling's job-board address. The one Scout read before (ats.rippling.com/api/v2) started answering with a
# browser check on 2026-12-17 (SC-99); Scout does not try to get past that.
BOARD_URL = "https://api.rippling.com/platform/api/ats/v1/board/{slug}/jobs"

_US_STATES = frozenset(
    "AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK "
    "OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split())


def fetch(ats_identifier: str) -> list[dict]:
    """All open jobs on one company's Rippling board (ats_identifier = the board slug in
    ats.rippling.com/<slug>/jobs). One request returns the whole board, with one row per job per location."""
    resp = request_with_retries("GET", BOARD_URL.format(slug=ats_identifier), timeout=30)
    rows = resp.json()
    if not isinstance(rows, list):  # an unexpected answer is a failed read, never an empty board
        raise ValueError("Rippling board answered with something other than a list of jobs")
    jobs = {}
    for row in rows:
        job = jobs.setdefault(row.get("uuid"), {"row": row, "labels": set()})
        label = ((row.get("workLocation") or {}).get("label") or "").strip()
        if label:
            job["labels"].add(label)
    return [_normalize(j["row"], sorted(j["labels"])) for j in jobs.values()]


def _normalize(job: dict, labels: list) -> dict:
    remote_type = _remote_type(labels)
    return {
        "ats_posting_id": job.get("uuid"),
        "title": (job.get("name") or "").strip(),
        "location": _location_text(labels),
        "remote_type": remote_type,
        # The list has no workplace field: when the location text is silent, keep what is already stored for this role.
        "keep_remote_type": remote_type is None,
        "url": job.get("url"),
        # The list gives no posting date. A board's first scan treats these as old; roles that
        # appear after that are stamped with the time we first saw them.
        "ats_posted_at": None,
        # the per-row workLocation is left out: it would depend on row order and rewrite the posting every run
        "raw_json": {**{k: v for k, v in job.items() if k != "workLocation"}, "workLocations": labels},
    }


def _location_text(labels):
    """One entry per location. A bare state ("FL") gets the country, so the dashboard's US check sees it."""
    return "; ".join(f"{l}, United States" if l in _US_STATES else l for l in labels) or None


def _remote_type(labels):
    """remote or hybrid when a location says so, else None (on-site, or the board does not say)."""
    text = " ".join(labels)
    if re.search(r"\bremote\b", text, re.IGNORECASE):
        return "remote"
    if re.search(r"\bhybrid\b", text, re.IGNORECASE):
        return "hybrid"
    return None
