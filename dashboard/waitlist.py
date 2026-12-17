"""The request-access page (SC-85): someone who is not invited leaves their email.

It never looks at accounts, sends nothing and creates no sign-in link, so a new, repeated, invited or removed address
all get the same answer and the page cannot say who has access (SC-33). Spam is held off by a site-wide cap counted
from the table (not by the visitor's address, which SC-33 chose not to trust) and by a field people never see."""
import re

import psycopg2
from flask import render_template, request

from db.db import add_access_request, count_recent_access_requests, get_conn

MAX_NEW_REQUESTS = 30
WINDOW_MINUTES = 60
MAX_EMAIL_LENGTH = 254
_EMAIL_RE = re.compile(r"[^@\s\x00-\x1f]+@[^@\s\x00-\x1f]+\.[^@\s\x00-\x1f]+")
STATUS_CODES = {"form": 200, "done": 200, "invalid": 400, "limited": 429, "failed": 503}


def submit(email, decoy):
    """What happens to one press of Join waitlist: "done", "invalid", "limited" or "failed"."""
    if len(email) > MAX_EMAIL_LENGTH or not _EMAIL_RE.fullmatch(email):
        return "invalid"
    if decoy:
        return "done"  # only a bot fills the hidden field: thank it and save nothing
    try:
        conn = get_conn()
        try:
            # Checked before the insert, so a listed and a new address get the same answer once the cap is reached. It
            # counts saved rows, so someone who spends the hour's room on purpose can still learn whether one address had
            # already asked (never who has access). Accepted for SC-85; counting every attempt would need another table.
            if count_recent_access_requests(conn, WINDOW_MINUTES) >= MAX_NEW_REQUESTS:
                print("[rate-limit] access requests capped")
                return "limited"
            add_access_request(conn, email)
            conn.commit()
        finally:
            conn.close()
    except psycopg2.Error as e:
        print(f"[access request] not saved: {type(e).__name__}")  # never the address
        return "failed"
    return "done"


def register(app):
    @app.route("/request-access", methods=["GET", "POST"])
    def request_access():
        if request.method == "GET":
            return render_template("request.html", state="form", email="")
        email = request.form.get("email", "").strip().lower()
        state = submit(email, request.form.get("hp_note", ""))
        return render_template("request.html", state=state, email=email), STATUS_CODES[state]
