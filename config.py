"""Where Scout lives (SC-77): www.scoutmypath.com, because Render serves the www address and sends the bare domain on to
it, so links built on www skip a redirect. One setting for every link Scout makes: sign-in emails, alert and check-in pushes and
the keep-awake ping. DASHBOARD_URL overrides it. "or", not a default argument: a workflow that passes an unset
variable hands over an empty string, which would make broken links."""
import os

BASE_URL = (os.environ.get("DASHBOARD_URL") or "https://www.scoutmypath.com").rstrip("/")
# The address testers had before. Alerts already on their phones still point at it, so it stays switched on.
OLD_HOST = "job-discovery-dashboard.onrender.com"

# SC-90: the one switch for payments. On only when PAYMENTS_ENABLED is exactly "on"; unset, empty or anything else
# is off. Nothing sets it today (not Render, not GitHub Actions), so payments are off everywhere. Read at call time
# so a test (or a later deploy) sees the current value.
def payments_enabled():
    return os.environ.get("PAYMENTS_ENABLED") == "on"
