import threading
import time
from urllib.parse import urlsplit

import requests

MAX_ATTEMPTS = 3
BACKOFF_SECONDS = 1.0
MAX_RETRY_AFTER_SECONDS = 30.0  # never wait longer than this for one retry, whatever the server asks
RETRYABLE_STATUS_CODES = {429, 403, 500, 502, 503, 504}

# SC-106: Workday refuses a burst, and from Render about half of requests even at a slow pace; the same request 20
# seconds later was answered about half the time (measured 12/28). So it is asked one request every few seconds, waits
# longer before asking again, and gets one more try.
MIN_GAP_SECONDS = {"workday": 3.0}       # across all threads of the run
REFUSED_WAIT_SECONDS = {"workday": 20.0}  # at least this long after a 429/403
ATTEMPTS = {"workday": 4}
_next_slot = {}
_pace_lock = threading.Lock()


def _pace(url):
    """Wait for this site's next free slot (only sites in MIN_GAP_SECONDS)."""
    site = _site(url)
    gap = MIN_GAP_SECONDS.get(site)
    if not gap:
        return
    with _pace_lock:
        now = time.monotonic()
        at = max(now, _next_slot.get(site, 0.0))
        _next_slot[site] = at + gap
    if at > now:
        time.sleep(at - now)


# SC-100: every try sent to a job site, counted per site for the run. A refusal that works on a later try is counted
# too: the board-level counters never see it.
SITES = {"greenhouse.io": "greenhouse", "lever.co": "lever", "ashbyhq.com": "ashby",
         "myworkdayjobs.com": "workday", "workable.com": "workable", "rippling.com": "rippling"}
COUNTED = ("requests", "refused_429", "refused_403", "retries")
_counts = {}  # site -> {name: number}
_counts_lock = threading.Lock()


def site_of(url):
    host = (urlsplit(url).hostname or "").lower()
    return next((site for domain, site in SITES.items() if host == domain or host.endswith("." + domain)), None)


def _site(url):
    """site_of, but never raises: working out the site must not make a request fail."""
    try:
        return site_of(url)
    except Exception:  # noqa: BLE001
        return None


def _count(url, *names):
    """Add one to each name for this address's site. Counting never makes a request fail."""
    try:
        site = site_of(url)
        if site:
            with _counts_lock:
                row = _counts.setdefault(site, dict.fromkeys(COUNTED, 0))
                for name in names:
                    row[name] += 1
    except Exception:  # noqa: BLE001
        pass


def reset_counts():
    with _counts_lock:
        _counts.clear()


def get_counts():
    with _counts_lock:
        return {site: dict(row) for site, row in _counts.items()}


def retry_delay(resp, attempt):
    """How long to wait before the next try: the server's Retry-After (seconds), capped, when it sends
    one; otherwise exponential backoff."""
    header = resp.headers.get("Retry-After") if getattr(resp, "headers", None) else None
    if header:
        try:
            return max(0.0, min(float(header), MAX_RETRY_AFTER_SECONDS))
        except ValueError:
            pass  # a date form of Retry-After: fall back to backoff
    return BACKOFF_SECONDS * (2**attempt)


def request_with_retries(method, url, max_attempts=None, **kwargs):
    """requests.request() with exponential backoff for transient failures
    (429/403/5xx, timeouts, connection errors) within a single cycle. Honors Retry-After (capped).
    Raises the last error once attempts are exhausted, for the caller's
    cross-cycle health tracking to pick up.
    """
    site = _site(url)
    max_attempts = max_attempts or ATTEMPTS.get(site, MAX_ATTEMPTS)
    last_exc = None
    for attempt in range(max_attempts):
        try:
            _pace(url)
            _count(url, *(("requests", "retries") if attempt else ("requests",)))
            resp = requests.request(method, url, **kwargs)
            if resp.status_code in (429, 403):
                _count(url, "refused_%s" % resp.status_code)
            if resp.status_code in RETRYABLE_STATUS_CODES:
                last_exc = requests.HTTPError(f"{resp.status_code} from {url}")
                if attempt < max_attempts - 1:
                    wait = retry_delay(resp, attempt)
                    if resp.status_code in (429, 403):
                        wait = max(wait, REFUSED_WAIT_SECONDS.get(site, 0.0))
                    time.sleep(wait)
                    continue
                resp.raise_for_status()
            resp.raise_for_status()
            return resp
        except (requests.ConnectionError, requests.Timeout) as e:
            last_exc = e
            if attempt < max_attempts - 1:
                time.sleep(BACKOFF_SECONDS * (2**attempt))
                continue
    raise last_exc
