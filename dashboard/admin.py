"""The owner's page (SC-87a): who has an account, when they last signed in, and Remove access / Restore.

Only the owner can open it: an account with users.is_owner set whose access has not been removed. Everyone else,
signed in or not, gets the same "not found" as an address that does not exist, so the page does not reveal itself:
that includes OPTIONS, any wrong method and an address with doubled slashes, which Flask would otherwise answer in a
way that shows the page is there.
Every POST must also come from Scout's own address (the Origin header), a second guard on top of the cookie's
SameSite=Lax. Remove and restore call the same functions as scripts/invite.py (SC-84). The Requests tab is SC-87b."""
import re
from functools import wraps
from urllib.parse import urlsplit

from flask import abort, g, redirect, render_template, request, url_for

import config
from db.db import (
    get_conn,
    get_session_user,
    get_user_email,
    is_owner,
    list_invites,
    remove_user,
    restore_user,
)

PREFIX = "/admin"

# What the page says after an action, by ?done=.
DONE_MESSAGES = {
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


def register(app, session_cookie):
    owner_only = owner_required(session_cookie)

    @app.route(PREFIX, provide_automatic_options=False, merge_slashes=False)
    @owner_only
    def admin():
        conn = get_conn()
        try:
            rows = list_invites(conn)
        finally:
            conn.close()
        confirm = request.args.get("confirm", type=int)
        people = []
        for row in rows:
            meta, detail = describe(row)
            people.append(dict(row, meta=meta, detail=detail, me=row["id"] == g.user_id))
        done = request.args.get("done")
        who = request.args.get("id", type=int)
        email = next((p["email"] for p in people if p["id"] == who), None)
        message = DONE_MESSAGES[done].format(email=email) if done in DONE_MESSAGES and email else None
        return render_template("admin.html", people=people, confirm=confirm, message=message)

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
