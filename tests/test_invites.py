"""SC-84: only invited addresses get a sign-in link, and Ted can remove or restore one person without touching anyone
else. Offline tests check the rules in the SQL and the /login answer; the Live class runs the real functions against a
throwaway database when SCOUT_TEST_DATABASE_URL points at one (never production), and is skipped otherwise."""
import os
import re
import unittest
from unittest import mock

from dashboard import app as dapp
from dashboard import auth
from db import db


class RecordingCursor:
    def __init__(self, rows=None):
        self.sql = []
        self.rows = list(rows or [])
        self.rowcount = 0

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        self.sql.append(" ".join(sql.split()))

    def fetchone(self):
        return self.rows.pop(0) if self.rows else None

    def fetchall(self):
        return []


class RecordingConn:
    def __init__(self, rows=None):
        self.cur = RecordingCursor(rows)

    def cursor(self, *a, **k):
        return self.cur


class TheRulesAreInTheQueries(unittest.TestCase):
    def test_a_removed_account_is_not_found_at_sign_in(self):
        conn = RecordingConn()
        auth.get_user_by_email(conn, "pat@example.com")
        self.assertIn("revoked_at IS NULL", conn.cur.sql[0])

    def test_a_link_sent_before_removal_no_longer_signs_in(self):
        conn = RecordingConn()
        auth.verify_magic_link(conn, "tok")
        self.assertRegex(conn.cur.sql[0], r"u\.revoked_at IS NULL")
        self.assertIn("used_at IS NULL", conn.cur.sql[0])

    def test_removed_people_get_no_alerts_and_no_check_ins(self):
        conn = RecordingConn()
        db.get_all_users(conn)
        self.assertIn("WHERE revoked_at IS NULL", conn.cur.sql[0])
        conn = RecordingConn()
        db.get_checkin_candidates(conn)
        self.assertIn("u.revoked_at IS NULL", conn.cur.sql[0])

    def test_remove_touches_only_that_address(self):
        conn = RecordingConn(rows=[(7,)])
        self.assertEqual(db.remove_user(conn, " Pat@Example.com "), 7)
        update, links, sessions = conn.cur.sql
        self.assertIn("UPDATE users SET revoked_at", update)
        self.assertIn("WHERE email = %s", update)
        self.assertIn("UPDATE magic_links SET expires_at = now() WHERE user_id = %s", links)
        self.assertEqual(sessions, "DELETE FROM user_sessions WHERE user_id = %s")

    def test_nothing_is_deleted_but_the_sessions(self):
        conn = RecordingConn(rows=[(7,)])
        db.remove_user(conn, "pat@example.com")
        deletes = [s for s in conn.cur.sql if s.startswith("DELETE")]
        self.assertEqual(deletes, ["DELETE FROM user_sessions WHERE user_id = %s"])

    def test_add_refuses_a_non_address_and_never_quietly_restores(self):
        with self.assertRaises(ValueError):
            db.invite_user(RecordingConn(), "not an email")
        conn = RecordingConn(rows=[(7, "2026-12-07")])
        self.assertEqual(db.invite_user(conn, "pat@example.com"), ("removed", 7))
        self.assertFalse(any(s.startswith(("INSERT", "UPDATE")) for s in conn.cur.sql))


class LoginAnswersTheSame(unittest.TestCase):
    """An address that is not invited, or was removed, gets the identical page and no link (SC-33)."""

    def post(self, user):
        created = []
        with mock.patch.object(dapp, "get_conn", lambda: mock.MagicMock()), \
             mock.patch.object(dapp, "get_user_by_email", lambda c, e: user), \
             mock.patch.object(dapp, "too_many_recent_links", lambda c, uid: False), \
             mock.patch.object(dapp, "create_magic_link", lambda c, uid: created.append(uid) or "tok"), \
             mock.patch.object(dapp, "send_magic_link_email", lambda e, url: None):
            html = dapp.app.test_client().post("/login", data={"email": "pat@example.com"}).get_data(as_text=True)
        return html, created

    def test_invited_gets_a_link_and_not_invited_gets_none_with_the_same_page(self):
        invited_html, invited_links = self.post({"id": 5})
        other_html, other_links = self.post(None)   # unknown and removed both come back as None
        self.assertEqual(invited_links, [5])
        self.assertEqual(other_links, [])
        self.assertEqual(invited_html, other_html)


LIVE_URL = os.environ.get("SCOUT_TEST_DATABASE_URL")


@unittest.skipUnless(LIVE_URL, "SCOUT_TEST_DATABASE_URL not set (a throwaway database, never production)")
class Live(unittest.TestCase):
    A, B = "sc84-test-a@example.com", "sc84-test-b@example.com"

    def setUp(self):
        import psycopg2
        self.conn = psycopg2.connect(LIVE_URL)
        self._cleanup()

    def tearDown(self):
        self._cleanup()
        self.conn.close()

    def _cleanup(self):
        with self.conn.cursor() as cur:
            cur.execute("DELETE FROM users WHERE email = ANY(%s)", ([self.A, self.B],))
        self.conn.commit()

    def test_invite_sign_in_remove_restore(self):
        c = self.conn
        self.assertEqual(db.invite_user(c, self.A)[0], "added")
        b = db.invite_user(c, self.B)[1]
        self.assertEqual(db.invite_user(c, self.A)[0], "exists")
        c.commit()

        a = auth.get_user_by_email(c, self.A)["id"]
        link = auth.create_magic_link(c, a)
        self.assertEqual(auth.verify_magic_link(c, link), a)            # invited gets in
        sa, sb = db.create_session(c, a), db.create_session(c, b)
        pending = auth.create_magic_link(c, a)
        db.save_profile(c, a, titles=["Product Designer"], skills=["Figma"], level=None, one_level_up=False,
                        city=None, work_types=None)
        c.commit()

        self.assertEqual(db.remove_user(c, self.A), a)
        c.commit()
        self.assertIsNone(auth.get_user_by_email(c, self.A))              # no more links
        self.assertIsNone(auth.verify_magic_link(c, pending))             # a link already sent stops working
        self.assertIsNone(db.get_session_user(c, sa)[0])                  # signed out everywhere
        self.assertEqual(db.get_session_user(c, sb)[0], b)                # the other person is untouched
        self.assertNotIn(a, [u["id"] for u in db.get_all_users(c)])       # no alerts
        self.assertIn(b, [u["id"] for u in db.get_all_users(c)])
        self.assertEqual(db.invite_user(c, self.A)[0], "removed")         # add never quietly restores
        self.assertEqual(db.get_user_profile(c, a)["titles"], ["Product Designer"])   # data kept

        self.assertEqual(db.restore_user(c, self.A), a)
        c.commit()
        self.assertEqual(auth.get_user_by_email(c, self.A)["id"], a)
        self.assertEqual(db.get_user_profile(c, a)["titles"], ["Product Designer"])
        self.assertIsNone(auth.verify_magic_link(c, pending))             # old links stay dead after restore


if __name__ == "__main__":
    unittest.main()
