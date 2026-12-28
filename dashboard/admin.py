"""The owner's page (SC-87): requests to join (Approve / Decline), and who has an account, when they last signed in,
and Remove access / Restore.

Only the owner can open it: an account with users.is_owner set whose access has not been removed. Everyone else,
signed in or not, gets the same "not found" as an address that does not exist, so the page does not reveal itself:
that includes OPTIONS, any wrong method and an address with doubled slashes, which Flask would otherwise answer in a
way that shows the page is there.
Every POST must also come from Scout's own address (the Origin header), a second guard on top of the cookie's
SameSite=Lax. Remove, restore and invite call the same functions as scripts/invite.py (SC-84). Approve creates the
account and sends the welcome email (SC-86) as one action: if the email fails, nothing is saved."""
import re
from functools import wraps
from urllib.parse import urlsplit

from flask import abort, g, redirect, render_template, request, url_for

import config
from dashboard.auth import create_magic_link, send_welcome_email
from db.db import (
    claim_waiting_request,
    decide_request,
    get_alert_topic,
    get_conn,
    get_session_user,
    get_user_email,
    invite_user,
    is_owner,
    list_invites,
    list_waiting_requests,
    remove_user,
    restore_user,
)

PREFIX = "/admin"

WELCOME_LINK_HOURS = 24   # longer than a sign-in link: the welcome email may be opened the next morning

# What the page says after an action, by ?done=.
DONE_MESSAGES = {
    "declined": "Declined. Nothing was sent.",
    "removed": "Access removed for {email}. They are signed out everywhere and get no more alerts. Their data is kept.",
    "restored": "Access restored for {email}. They can ask for a sign-in link again.",
}


def _date(ts):
    return f"{ts:%b} {ts.day}, {ts.year}" if ts else None


def describe(row):
    """The row's two lines for one account: (meta, detail)."""
    signed_in = _date(row["last_sign_in"])
    meta = f"Added {_date(row['created_at'])} · " + (f"Last sign-in {signed_in}" if signed_in else "Never signed in")
    detail = f"Removed {_date(row['revoked_at'])}" if row["revoked_at"] else "Has access"
    return meta, detail


def is_admin_path(path):
    """Whether this address belongs to the owner's page, however its slashes are doubled (used by the app's
    wrong-method answer)."""
    path = re.sub("/+", "/", path)
    return path == PREFIX or path.startswith(PREFIX + "/")


def same_origin():
    """A POST counts only if the browser says it came from this site: Scout's own address or the host it was sent to."""
    origin = request.headers.get("Origin")
    if not origin:
        return False
    netloc = urlsplit(origin).netloc
    return bool(netloc) and netloc in {request.host, urlsplit(config.BASE_URL).netloc}


def owner_required(session_cookie):
    def decorate(view):
        @wraps(view)
        def guarded(*args, **kwargs):
            token = request.cookies.get(session_cookie)
            g.renewed_session = False
            if not token:
                abort(404)
            conn = get_conn()
            try:
                user_id, renewed = get_session_user(conn, token)
                allowed = bool(user_id) and is_owner(conn, user_id)
                if allowed:
                    conn.commit()
                    g.renewed_session = renewed
                else:
                    conn.rollback()   # no renewed cookie on the "not found": a made-up address never sends one
            finally:
                conn.close()
            if not allowed:
                abort(404)
            if request.method == "POST" and not same_origin():
                abort(403)
            g.user_id = user_id
            return view(*args, **kwargs)

        guarded.owner_only = True
        return guarded

    return decorate


def day(when):
    return when.strftime("%b %-d, %Y")


def register(app, session_cookie, sign_in_link, live):
    owner_only = owner_required(session_cookie)

    def page(**extra):
        """The page, on the Requests tab unless the address asks for People (or is a step or result of an action there)."""
        conn = get_conn()
        try:
            rows = list_invites(conn)
            requests_ = list_waiting_requests(conn)
            done = request.args.get("done")
            who = request.args.get("id", type=int)
            topic = get_alert_topic(conn, who) if done == "approved" and who else None
        finally:
            conn.close()
        confirm = request.args.get("confirm", type=int)
        tab = extra.pop("tab", None) or request.args.get("tab")
        if tab not in ("requests", "people"):
            tab = "people" if confirm or done in ("removed", "restored") else "requests"
        people = []
        for row in rows:
            meta, detail = describe(row)
            people.append(dict(row, meta=meta, detail=detail, me=row["id"] == g.user_id))
        email = next((p["email"] for p in people if p["id"] == who), None)
        message = DONE_MESSAGES[done].format(email=email) if done in DONE_MESSAGES and (email or done == "declined") else None
        if done == "approved" and email:
            message = f"Approved. The welcome email was sent to {email}."
        waiting = [dict(r, meta="Asked " + day(r["created_at"])) for r in requests_]
        return render_template("admin.html", people=people, waiting=waiting, tab=tab, confirm=confirm,
                               message=extra.get("message", message), problem=extra.get("problem"), topic=topic)

    @app.route(PREFIX, provide_automatic_options=False, merge_slashes=False)
    @owner_only
    def admin():
        return page()

    @app.route("/admin/requests/<int:request_id>/approve", methods=["POST"], provide_automatic_options=False, merge_slashes=False)
    @owner_only
    def admin_approve(request_id):
        conn = get_conn()
        try:
            email = claim_waiting_request(conn, request_id)
            if email is None:
                return redirect(url_for("admin"))   # already decided (a double press): nothing to do, nothing sent
            status, user_id = invite_user(conn, email)
            if status == "removed":
                conn.rollback()
                return page(tab="requests", problem=f"{email} was removed before. Restore them under People first.")
            link = sign_in_link(create_magic_link(conn, user_id, ttl_minutes=WELCOME_LINK_HOURS * 60))
            words = {"link": link, "hours": WELCOME_LINK_HOURS}
            try:
                send_welcome_email(email, render_template("email_welcome.txt", **words),
                                   render_template("email_welcome.html", **words), required=live)
            except Exception as e:
                conn.rollback()   # no account, no link, the request still waiting
                status_code = getattr(getattr(e, "response", None), "status_code", None)
                print(f"[welcome email] send failed for request {request_id}: {type(e).__name__}"
                      + (f" (HTTP {status_code})" if status_code else ""))   # never the address or the link
                return page(tab="requests", problem="The email could not be sent. Nothing was saved; try again.")
            decide_request(conn, request_id, "approved")
            conn.commit()
        finally:
            conn.close()
        return redirect(url_for("admin", done="approved", id=user_id))

    @app.route("/admin/requests/<int:request_id>/decline", methods=["POST"], provide_automatic_options=False, merge_slashes=False)
    @owner_only
    def admin_decline(request_id):
        conn = get_conn()
        try:
            if claim_waiting_request(conn, request_id) is None:
                return redirect(url_for("admin"))
            decide_request(conn, request_id, "declined")
            conn.commit()
        finally:
            conn.close()
        return redirect(url_for("admin", done="declined"))

    @app.route("/admin/people/<int:user_id>/remove", methods=["POST"], provide_automatic_options=False, merge_slashes=False)
    @owner_only
    def admin_remove(user_id):
        if user_id == g.user_id:
            return redirect(url_for("admin"))   # the page offers no way to remove yourself; a forged post does nothing
        conn = get_conn()
        try:
            email = get_user_email(conn, user_id)   # the server re-reads the address; the form only names the row
            if email is None:
                abort(404)
            if remove_user(conn, email) is None:
                abort(404)   # nothing matched, so never say it worked
            conn.commit()
        finally:
            conn.close()
        return redirect(url_for("admin", done="removed", id=user_id))

    @app.route("/admin/people/<int:user_id>/restore", methods=["POST"], provide_automatic_options=False, merge_slashes=False)
    @owner_only
    def admin_restore(user_id):
        conn = get_conn()
        try:
            email = get_user_email(conn, user_id)
            if email is None:
                abort(404)
            if restore_user(conn, email) is None:
                abort(404)
            conn.commit()
        finally:
            conn.close()
        return redirect(url_for("admin", done="restored", id=user_id))
