"""SC-87: the owner's People page. Only the owner can open it (everyone else gets the same 404 as a made-up address),
every POST must come from Scout's own address, it lists every account with when they last signed in, and Remove
access / Restore call the SC-84 functions for that one account only. The Live class runs against a throwaway database
when SCOUT_TEST_DATABASE_URL points at one (never production), and is skipped otherwise."""
import copy
import os
import unittest
from datetime import datetime, timezone
from unittest import mock

import psycopg2

from dashboard import admin
from dashboard import app as dapp
from db import db

OWNER, PAT, SAM = 1, 2, 3
ORIGIN = {"Origin": "http://localhost"}


def at(day):
    return datetime(2026, 12, day, 15, 0, tzinfo=timezone.utc)


class Base(unittest.TestCase):
    """A stand-in for the database: three accounts, one of them the owner, sessions by cookie value."""

    def setUp(self):
        self.accounts = {
            OWNER: {"id": OWNER, "email": "owner@example.com", "created_at": at(1), "revoked_at": None,
                    "last_sign_in": at(16), "is_owner": True},
            PAT: {"id": PAT, "email": "pat@example.com", "created_at": at(7), "revoked_at": None,
                  "last_sign_in": None, "is_owner": False},
            SAM: {"id": SAM, "email": "sam@example.com", "created_at": at(2), "revoked_at": at(10),
                  "last_sign_in": at(3), "is_owner": False},
        }
        self.sessions = {"owner-token": OWNER, "pat-token": PAT, "sam-token": SAM}
        self.removed, self.restored = [], []
        self.requests = {7: {"id": 7, "email": "new@example.com", "created_at": at(12), "status": "waiting"}}
        self.links, self.sent, self.send_error = [], [], None

        def session_user(conn, token):
            return self.sessions.get(token), False

        def owner(conn, user_id):
            a = self.accounts.get(user_id)
            return bool(a and a["is_owner"] and a["revoked_at"] is None)

        def email(conn, user_id):
            a = self.accounts.get(user_id)
            return a["email"] if a else None

        def remove(conn, address):
            self.removed.append(address)
            for a in self.accounts.values():
                if a["email"] == address:
                    a["revoked_at"] = at(17)
                    self.sessions = {t: u for t, u in self.sessions.items() if u != a["id"]}
                    return a["id"]
            return None

        def restore(conn, address):
            self.restored.append(address)
            for a in self.accounts.values():
                if a["email"] == address:
                    a["revoked_at"] = None
                    return a["id"]
            return None

        # the database as one object, so a rollback really undoes the account, the link and the decision
        saved = {}

        def snapshot():
            saved["state"] = copy.deepcopy((self.accounts, self.requests, self.links))

        def rollback():
            if "state" in saved:
                accounts, requests_, links = saved.pop("state")
                self.accounts.clear(), self.accounts.update(accounts)
                self.requests.clear(), self.requests.update(requests_)
                self.links[:] = links

        def connect():
            conn = mock.MagicMock()
            conn.rollback.side_effect = rollback
            conn.commit.side_effect = lambda: saved.pop("state", None)
            return conn

        def claim(conn, request_id):
            snapshot()
            r = self.requests.get(request_id)
            return r["email"] if r and r["status"] == "waiting" else None

        def decide(conn, request_id, status):
            self.requests[request_id]["status"] = status

        def invite(conn, address):
            for a in self.accounts.values():
                if a["email"] == address:
                    return ("removed" if a["revoked_at"] else "exists"), a["id"]
            new_id = max(self.accounts) + 1
            self.accounts[new_id] = {"id": new_id, "email": address, "created_at": at(27), "revoked_at": None,
                                     "last_sign_in": None, "is_owner": False}
            return "added", new_id

        def link(conn, user_id, ttl_minutes):
            self.links.append((user_id, ttl_minutes))
            return "tok123"

        def send(address, text, html, required):
            if self.send_error:
                raise self.send_error
            self.sent.append((address, text, html, required))

        patches = [
            mock.patch.object(admin, "get_conn", connect),
            mock.patch.object(admin, "claim_waiting_request", claim),
            mock.patch.object(admin, "decide_request", decide),
            mock.patch.object(admin, "invite_user", invite),
            mock.patch.object(admin, "create_magic_link", link),
            mock.patch.object(admin, "send_welcome_email", send),
            mock.patch.object(admin, "get_alert_topic", lambda conn, user_id: f"scout-topic-{user_id}"),
            mock.patch.object(admin, "list_waiting_requests",
                              lambda conn: [dict(r) for r in self.requests.values() if r["status"] == "waiting"]),
            mock.patch.object(admin, "get_session_user", session_user),
            mock.patch.object(admin, "is_owner", owner),
            mock.patch.object(admin, "list_invites", lambda conn: [dict(a) for a in self.accounts.values()]),
            mock.patch.object(admin, "get_user_email", email),
            mock.patch.object(admin, "remove_user", remove),
            mock.patch.object(admin, "restore_user", restore),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def client(self, token=None):
        c = dapp.app.test_client()
        if token:
            c.set_cookie(dapp.SESSION_COOKIE, token)
        return c


ROUTES = [("get", "/admin"), ("get", "/admin?confirm=2"), ("post", f"/admin/people/{PAT}/remove"),
          ("post", f"/admin/people/{SAM}/restore"), ("get", "/admin?tab=people"),
          ("post", "/admin/requests/7/approve"), ("post", "/admin/requests/7/decline")]


class OnlyTheOwner(Base):
    def not_found_body(self):
        return dapp.app.test_client().get("/no-such-page").data

    def test_signed_out_visitors_get_the_same_not_found_as_a_made_up_address(self):
        for method, path in ROUTES:
            response = getattr(self.client(), method)(path, headers=ORIGIN)
            self.assertEqual(response.status_code, 404, path)
            self.assertEqual(response.data, self.not_found_body(), path)
        self.assertEqual(self.removed + self.restored, [])

    def test_a_signed_in_tester_gets_not_found_and_changes_nothing(self):
        for method, path in ROUTES:
            response = getattr(self.client("pat-token"), method)(path, headers=ORIGIN)
            self.assertEqual(response.status_code, 404, path)
            self.assertEqual(response.data, self.not_found_body(), path)
        self.assertEqual(self.removed + self.restored, [])

    def test_a_removed_owner_gets_not_found(self):
        self.accounts[OWNER]["revoked_at"] = at(17)
        for method, path in ROUTES:
            self.assertEqual(getattr(self.client("owner-token"), method)(path, headers=ORIGIN).status_code, 404, path)

    def test_an_unknown_or_expired_session_gets_not_found(self):
        self.assertEqual(self.client("stale-token").get("/admin").status_code, 404)

    def test_the_owner_opens_it(self):
        self.assertEqual(self.client("owner-token").get("/admin").status_code, 200)

    def test_every_admin_route_is_behind_the_owner_check(self):
        rules = [r for r in dapp.app.url_map.iter_rules() if r.rule.startswith("/admin")]
        self.assertTrue(rules)
        for rule in rules:
            self.assertTrue(getattr(dapp.app.view_functions[rule.endpoint], "owner_only", False), rule.rule)


class NoMethodGivesItAway(Base):
    """SC-87: whatever the method, and whoever asks, /admin answers exactly like an address that does not exist."""
    METHODS = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE", "PROPFIND"]
    PATHS = ["/admin", "/admin/", "/admin/people", f"/admin/people/{PAT}/remove", f"/admin/people/{SAM}/restore",
             "/admin/people/99/remove", "/admin/requests/7/approve", "/admin/requests/7/decline", "/admin//requests/7/approve",
             # doubled slashes: the framework tidies these with a redirect before the owner check runs
             "/admin//", f"/admin//people/{PAT}/remove", f"/admin/people//{SAM}/restore", f"/admin/people/{PAT}//remove",
             f"/admin///people/{PAT}/remove"]

    def answer(self, token, method, path):
        response = self.client(token).open(path, method=method, headers=ORIGIN)
        return response.status_code, response.data, sorted((k, v) for k, v in response.headers)

    def test_every_method_on_every_address_matches_a_made_up_address(self):
        for token in (None, "stale-token", "pat-token", "sam-token"):
            for method in self.METHODS:
                expected = self.answer(token, method, "/no-such-page")
                self.assertEqual(expected[0], 404)
                for path in self.PATHS:
                    self.assertEqual(self.answer(token, method, path), expected, (token, method, path))
        self.assertEqual(self.removed + self.restored, [])

    def test_a_refused_visitors_cookie_is_not_renewed(self):
        with mock.patch.object(admin, "get_session_user", lambda conn, token: (self.sessions.get(token), True)):
            refused = self.client("pat-token").get("/admin")
            self.assertEqual(refused.status_code, 404)
            self.assertNotIn("Set-Cookie", refused.headers)
            self.assertIn("Set-Cookie", self.client("owner-token").get("/admin").headers)

    def test_other_pages_still_send_a_wrong_method_to_the_dashboard(self):
        response = self.client().get("/logout")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/")


class SecondGuard(Base):
    def test_a_post_with_no_origin_is_refused(self):
        response = self.client("owner-token").post(f"/admin/people/{PAT}/remove")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.removed, [])

    def test_a_post_from_another_site_is_refused(self):
        response = self.client("owner-token").post(f"/admin/people/{PAT}/remove", headers={"Origin": "https://evil.example"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.removed, [])

    def test_a_post_from_scouts_own_address_is_accepted(self):
        response = self.client("owner-token").post(f"/admin/people/{PAT}/remove",
                                                   headers={"Origin": "https://www.scoutmypath.com"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.removed, ["pat@example.com"])


class ThePage(Base):
    def page(self, path="/admin?tab=people"):
        return self.client("owner-token").get(path).get_data(as_text=True)

    def test_lists_every_account_with_added_last_sign_in_and_access(self):
        html = self.page()
        self.assertIn("pat@example.com", html)
        self.assertIn("Added Dec 7, 2026 · Never signed in", html)
        self.assertIn("Has access", html)
        self.assertIn("Added Dec 2, 2026 · Last sign-in Dec 3, 2026", html)
        self.assertIn("Removed Dec 10, 2026", html)
        self.assertIn("owner@example.com (you)", html)

    def test_each_row_offers_the_right_action_and_never_removing_yourself(self):
        html = self.page()
        self.assertIn(f'href="/admin?confirm={PAT}">Remove access</a>', html)
        self.assertIn(f'action="/admin/people/{SAM}/restore"', html)
        self.assertNotIn(f"confirm={OWNER}", html)
        self.assertNotIn(f"/admin/people/{OWNER}/", html)

    def test_remove_access_asks_a_second_time_before_anything_changes(self):
        html = self.page(f"/admin?confirm={PAT}")
        self.assertIn("Remove access for pat@example.com? They are signed out everywhere and stop getting alerts. "
                      "Their data is kept.", html)
        self.assertIn(f'action="/admin/people/{PAT}/remove"', html)
        self.assertIn('href="/admin?tab=people">Cancel</a>', html)
        self.assertEqual(self.removed, [])

    def test_the_page_follows_field_guide(self):
        html = self.page()
        self.assertIn('<body class="fg-page">', html)
        self.assertIn("field-guide/dist/tokens.css", html)
        self.assertIn('class="fg-list-actions"', html)


class RemoveAndRestore(Base):
    def post(self, path, token="owner-token"):
        return self.client(token).post(path, headers=ORIGIN)

    def test_remove_takes_access_from_that_one_person_and_signs_them_out(self):
        response = self.post(f"/admin/people/{PAT}/remove")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.removed, ["pat@example.com"])
        self.assertIsNone(self.accounts[OWNER]["revoked_at"])
        self.assertEqual(self.client("pat-token").get("/admin").status_code, 404)
        self.assertNotIn("pat-token", self.sessions)
        page = self.client("owner-token").get(response.headers["Location"]).get_data(as_text=True)
        self.assertIn("Access removed for pat@example.com.", page)

    def test_the_owner_cannot_remove_themselves(self):
        self.post(f"/admin/people/{OWNER}/remove")
        self.assertEqual(self.removed, [])
        self.assertEqual(self.client("owner-token").get("/admin").status_code, 200)

    def test_an_unknown_account_is_not_found(self):
        self.assertEqual(self.post("/admin/people/99/remove").status_code, 404)
        self.assertEqual(self.post("/admin/people/99/restore").status_code, 404)

    def test_it_never_says_it_worked_when_nothing_matched(self):
        for name, path in (("remove_user", f"/admin/people/{PAT}/remove"), ("restore_user", f"/admin/people/{SAM}/restore")):
            with mock.patch.object(admin, name, lambda conn, address: None):
                self.assertEqual(self.post(path).status_code, 404, path)

    def test_restore_gives_access_back(self):
        response = self.post(f"/admin/people/{SAM}/restore")
        self.assertEqual(self.restored, ["sam@example.com"])
        page = self.client("owner-token").get(response.headers["Location"]).get_data(as_text=True)
        self.assertIn("Access restored for sam@example.com.", page)
        self.assertIn(f'href="/admin?confirm={SAM}">Remove access</a>', page)

    def test_a_get_cannot_remove_anyone(self):
        self.client("owner-token").get(f"/admin/people/{PAT}/remove")
        self.assertEqual(self.removed, [])


class Requests(Base):
    def post(self, action="approve", request_id=7):
        return self.client("owner-token").post(f"/admin/requests/{request_id}/{action}", headers=ORIGIN)

    def follow(self, response):
        return self.client("owner-token").get(response.headers["Location"]).get_data(as_text=True)

    def test_the_page_opens_on_waiting_requests_with_both_actions(self):
        html = self.client("owner-token").get("/admin").get_data(as_text=True)
        self.assertIn("new@example.com", html)
        self.assertIn("Asked Dec 12, 2026", html)
        self.assertIn('action="/admin/requests/7/approve"', html)
        self.assertIn('action="/admin/requests/7/decline"', html)

    def test_approve_makes_the_account_and_sends_one_email_with_a_24_hour_link(self):
        response = self.post()
        self.assertEqual(self.requests[7]["status"], "approved")
        self.assertEqual(self.links, [(4, 24 * 60)])
        self.assertEqual(len(self.sent), 1)
        address, text, html, _ = self.sent[0]
        self.assertEqual(address, "new@example.com")
        for body in (text, html):
            self.assertIn("/verify?token=tok123", body)
            self.assertIn("expires in 24 hours", body)
            self.assertIn("Thank you for waiting.", body)
        page = self.follow(response)
        self.assertIn("Approved. The welcome email was sent to new@example.com.", page)
        self.assertIn("scout-topic-4", page)
        self.assertIn("No one is waiting.", page)

    def test_a_second_press_sends_nothing(self):
        self.post()
        self.post()
        self.assertEqual(len(self.sent), 1)

    def test_a_failed_send_saves_nothing_and_logs_no_address_or_link(self):
        self.send_error = TimeoutError("new@example.com tok123")
        with mock.patch("builtins.print") as printed:
            response = self.post()
        self.assertEqual(response.status_code, 200)
        self.assertIn("The email could not be sent. Nothing was saved; try again.", response.get_data(as_text=True))
        self.assertEqual(self.requests[7]["status"], "waiting")
        self.assertNotIn(4, self.accounts)
        self.assertEqual(self.links, [])
        log = " ".join(str(c) for c in printed.call_args_list)
        self.assertNotIn("new@example.com", log)
        self.assertNotIn("tok123", log)
        self.send_error = None
        self.post()
        self.assertEqual(self.requests[7]["status"], "approved")

    def test_a_removed_person_is_not_brought_back(self):
        self.requests[7]["email"] = "sam@example.com"
        html = self.post().get_data(as_text=True)
        self.assertIn("sam@example.com was removed before. Restore them under People first.", html)
        self.assertEqual(self.sent, [])
        self.assertIsNotNone(self.accounts[SAM]["revoked_at"])
        self.assertEqual(self.requests[7]["status"], "waiting")

    def test_decline_marks_it_and_creates_and_sends_nothing(self):
        response = self.post("decline")
        self.assertEqual(self.requests[7]["status"], "declined")
        self.assertEqual((self.sent, self.links, len(self.accounts)), ([], [], 3))
        self.assertIn("Declined. Nothing was sent.", self.follow(response))

    def test_an_unknown_request_does_nothing(self):
        self.assertEqual(self.post(request_id=99).status_code, 302)
        self.assertEqual(self.sent, [])


class TheDashboardLink(unittest.TestCase):
    def test_only_the_owner_sees_people(self):
        with open(os.path.join(os.path.dirname(dapp.__file__), "templates", "index.html")) as f:
            source = f.read()
        self.assertEqual(source.count('href="/admin"'), 2)
        self.assertEqual(source.count("{% if owner %}") + source.count("{%- if owner %}"), 2)


class OwnerFlag(unittest.TestCase):
    def test_a_missing_column_means_not_the_owner(self):
        conn = mock.MagicMock()
        conn.cursor.return_value.__enter__.return_value.execute.side_effect = psycopg2.errors.UndefinedColumn()
        self.assertFalse(db.is_owner(conn, 1))
        conn.rollback.assert_called_once()

    def test_the_query_requires_access_not_removed(self):
        conn = mock.MagicMock()
        cur = conn.cursor.return_value.__enter__.return_value
        cur.fetchone.return_value = (True,)
        self.assertTrue(db.is_owner(conn, 1))
        self.assertIn("revoked_at IS NULL", cur.execute.call_args[0][0])
        cur.fetchone.return_value = None
        self.assertFalse(db.is_owner(conn, 1))


@unittest.skipUnless(os.environ.get("SCOUT_TEST_DATABASE_URL"), "needs a throwaway database")
class Live(unittest.TestCase):
    """The real functions on a throwaway branch: the flag defaults to false and only the owner passes."""

    def test_owner_flag_on_a_real_database(self):
        conn = psycopg2.connect(os.environ["SCOUT_TEST_DATABASE_URL"])
        try:
            _, a = db.invite_user(conn, "sc87-live-a@example.com")
            _, b = db.invite_user(conn, "sc87-live-b@example.com")
            self.assertFalse(db.is_owner(conn, a))
            with conn.cursor() as cur:
                cur.execute("UPDATE users SET is_owner = true WHERE id = %s", (a,))
            self.assertTrue(db.is_owner(conn, a))
            self.assertFalse(db.is_owner(conn, b))
            db.remove_user(conn, "sc87-live-a@example.com")
            self.assertFalse(db.is_owner(conn, a))
        finally:
            conn.rollback()
            conn.close()


if __name__ == "__main__":
    unittest.main()
