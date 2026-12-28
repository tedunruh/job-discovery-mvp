import os
import secrets
from datetime import datetime, timedelta, timezone

import psycopg2.extras
import requests

MAGIC_LINK_TTL_MINUTES = 15
# Max sign-in emails per address in any 15 min window. Stops /login being used
# to flood a tester's inbox (or burn Resend quota). Counted from magic_links
# itself - every link we send is a row there, so no extra table.
MAX_LINKS_PER_WINDOW = 5
LINK_WINDOW_MINUTES = 15
RESEND_URL = "https://api.resend.com/emails"


def get_user_by_email(conn, email):
    """The account for this address if it still has access (SC-84): an account is an invite, and a removed one
    (revoked_at set) is treated exactly like an address that was never invited."""
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute("SELECT * FROM users WHERE email = %s AND revoked_at IS NULL", (email,))
        return cur.fetchone()


def too_many_recent_links(conn, user_id):
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT count(*) FROM magic_links
            WHERE user_id = %s AND created_at > now() - make_interval(mins => %s)
            """,
            (user_id, LINK_WINDOW_MINUTES),
        )
        return cur.fetchone()[0] >= MAX_LINKS_PER_WINDOW


def create_magic_link(conn, user_id, ttl_minutes=MAGIC_LINK_TTL_MINUTES):
    """Insert a fresh single-use token for this user. Returns the token."""
    token = secrets.token_urlsafe(32)
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=ttl_minutes)
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO magic_links (token, user_id, expires_at) VALUES (%s, %s, %s)",
            (token, user_id, expires_at),
        )
    return token


def verify_magic_link(conn, token):
    """Validate and consume a token in one step. Returns the user_id on
    success, or None if the token doesn't exist, already expired, or was
    already used, or the person's access was removed after it was sent (SC-84) -
    callers can't distinguish which, by design (same as not revealing whether an
    email is registered)."""
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(
            """
            UPDATE magic_links m
            SET used_at = now()
            FROM users u
            WHERE m.token = %s AND m.used_at IS NULL AND m.expires_at > now()
              AND u.id = m.user_id AND u.revoked_at IS NULL
            RETURNING m.user_id
            """,
            (token,),
        )
        row = cur.fetchone()
        return row["user_id"] if row else None


def _send(email, subject, text, html=None):
    """Hand one email to Resend. Raises if it is refused or unreachable."""
    message = {"from": os.environ.get("RESEND_FROM", "Scout <onboarding@resend.dev>"),
               "to": [email], "subject": subject, "text": text}
    if html:
        message["html"] = html
    resp = requests.post(RESEND_URL, headers={"Authorization": f"Bearer {os.environ['RESEND_API_KEY']}"},
                         json=message, timeout=10)
    resp.raise_for_status()


def send_magic_link_email(email, link_url):
    """Send the login link via Resend. If RESEND_API_KEY isn't set, prints
    the link instead - lets the whole flow be tested locally (and on a fresh
    Render/Railway deploy before secrets are configured) without a live
    email account."""
    if not os.environ.get("RESEND_API_KEY"):
        print(f"[dev] RESEND_API_KEY not set — magic link for {email}: {link_url}")
        return
    _send(email, "Your Scout sign-in link",
          f"Sign in: {link_url}\n\nThis link expires in {MAGIC_LINK_TTL_MINUTES} minutes and works once.")


class EmailNotConfigured(Exception):
    """No email key where one is required."""


def send_welcome_email(email, text, html, required):
    """SC-86: the welcome email. `required` (the live site) makes a missing key a failed send, so an approval is never
    saved without the email and neither the address nor the link is printed to the log."""
    if not os.environ.get("RESEND_API_KEY"):
        if required:
            raise EmailNotConfigured()
        print("[dev] RESEND_API_KEY not set — welcome email not sent")
        return
    _send(email, "You're in. Here's your link to Scout", text, html)
