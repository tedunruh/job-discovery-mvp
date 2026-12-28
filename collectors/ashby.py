from collectors.http import request_with_retries

BOARD_URL = "https://api.ashbyhq.com/posting-api/job-board/{org}"


def fetch(ats_identifier: str) -> list[dict]:
    # Note: not every org exposes this public board endpoint — some disable it.
    url = BOARD_URL.format(org=ats_identifier)
    # includeCompensation adds each job's pay (compensation.summaryComponents); without it the board gives none (SC-71).
    resp = request_with_retries("GET", url, params={"includeCompensation": "true"}, timeout=30)
    jobs = resp.json().get("jobs", [])
    return [_normalize(job) for job in jobs]


def _normalize(job: dict) -> dict:
    return {
        "ats_posting_id": job.get("id"),
        "title": job.get("title", ""),
        "location": job.get("location"),
        "remote_type": _work_type(job),
        "url": job.get("jobUrl") or job.get("applyUrl"),
        "ats_posted_at": job.get("publishedAt"),
        "raw_json": job,
    }


def _work_type(job: dict):
    """Ashby's isRemote is true for hybrid jobs too, so what the company states (workplaceType) comes first.
    "OnSite" gives None, as isRemote false always has; isRemote decides only when nothing is stated."""
    stated = (job.get("workplaceType") or "").lower()
    if stated:
        return stated if stated in ("remote", "hybrid") else None
    return "remote" if job.get("isRemote") else None
