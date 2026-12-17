"""SC-85: the request-access page. It saves an address once, sends nothing, creates no sign-in link, is capped, and
answers every address the same way."""
import unittest
from unittest import mock

import psycopg2

from dashboard import app as dapp
from dashboard import auth, waitlist
from db import db


class FakeList:
    """Stands in for the table: one row per address."""

    def __init__(self, recent=0):
        self.rows, self.recent, self.commits = [], recent, 0

    def count(self, conn, minutes):
        return self.recent + len(self.rows)

    def add(self, conn, email):
        if email not in self.rows:
            self.rows.append(email)


class Base(unittest.TestCase):
    def setUp(self):
        self.table = FakeList()
        self.sent = mock.Mock()
        self.link = mock.Mock()
        patches = [
            mock.patch.object(waitlist, "get_conn", lambda: mock.MagicMock()),
            mock.patch.object(waitlist, "count_recent_access_requests", lambda c, m: self.table.count(c, m)),
            mock.patch.object(waitlist, "add_access_request", lambda c, e: self.table.add(c, e)),
            mock.patch.object(auth, "send_magic_link_email", self.sent),
            mock.patch.object(dapp, "send_magic_link_email", self.sent),
            mock.patch.object(dapp, "create_magic_link", self.link),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def post(self, email, **more):
        return dapp.app.test_client().post("/request-access", data={"email": email, **more})


def shown(html, view):
    return f'data-view="{view}" role="status">' in html or f'data-view="{view}">' in html


class Form(Base):
    def test_the_page_says_invite_only_and_takes_an_email(self):
        html = dapp.app.test_client().get("/request-access").get_data(as_text=True)
        self.assertIn("Scout is invite only, for now.", html)
        self.assertRegex(html, r'<label class="fg-label" for="email">Email</label>')
        self.assertIn(">Join waitlist</span>", html)
        self.assertTrue(shown(html, "form"))
        self.assertIn('data-view="done" role="status" hidden', html)

    def test_leaving_an_email_saves_it_and_shows_the_thank_you(self):
        response = self.post("  Pat@Example.com ")
        html = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.table.rows, ["pat@example.com"])
        self.assertIn("Thank you. You're on the list.", html)
        self.assertIn('data-view="form" hidden', html)
        self.assertIn("<strong data-email>pat@example.com</strong>", html)

    def test_asking_twice_keeps_one_row_and_shows_the_same_page(self):
        first, again = self.post("pat@example.com"), self.post("PAT@example.com")
        self.assertEqual(self.table.rows, ["pat@example.com"])
        self.assertEqual(first.data, again.data)

    def test_no_sign_in_link_is_made_or_sent_and_no_cookie_is_set(self):
        response = self.post("pat@example.com")
        self.sent.assert_not_called()
        self.link.assert_not_called()
        self.assertNotIn("Set-Cookie", response.headers)

    def test_a_bad_address_is_refused_and_not_saved(self):
        for bad in ("", "pat", "pat@example", "p at@example.com", "a@b.co\x00", "x" * 250 + "@example.com"):
            response = self.post(bad)
            self.assertEqual(response.status_code, 400, repr(bad))
            self.assertIn('aria-invalid="true"', response.get_data(as_text=True))
        self.assertEqual(self.table.rows, [])

    def test_what_was_typed_is_escaped(self):
        html = self.post('"><script>x</script>@example.com').get_data(as_text=True)
        self.assertNotIn("<script>x</script>", html)

    def test_the_hidden_field_gets_a_thank_you_and_saves_nothing(self):
        response = self.post("bot@example.com", hp_note="http://spam.example")
        self.assertEqual(self.table.rows, [])
        self.assertEqual(response.data, self.post("bot@example.com").data)


class Limit(Base):
    def test_past_the_cap_nothing_is_saved_and_the_page_says_so(self):
        self.table.recent = waitlist.MAX_NEW_REQUESTS
        response = self.post("late@example.com")
        self.assertEqual(response.status_code, 429)
        self.assertEqual(self.table.rows, [])
        self.assertRegex(response.get_data(as_text=True), r'data-state="limited">Too many requests right now')

    def test_the_cap_answers_a_listed_address_like_a_new_one(self):
        self.table.rows = ["old@example.com"]
        self.table.recent = waitlist.MAX_NEW_REQUESTS
        self.assertEqual((self.post("old@example.com").status_code, self.post("new@example.com").status_code), (429, 429))

    def test_one_under_the_cap_still_saves(self):
        self.table.recent = waitlist.MAX_NEW_REQUESTS - 1
        self.assertEqual(self.post("last@example.com").status_code, 200)
        self.assertEqual(self.table.rows, ["last@example.com"])


class Queries(unittest.TestCase):
    """What the two table functions ask the database, and that the page commits what it saves."""

    def run_sql(self, call):
        conn = mock.MagicMock()
        cur = conn.cursor.return_value.__enter__.return_value
        cur.fetchone.return_value = (0,)
        call(conn)
        return cur.execute.call_args[0]

    def test_a_repeat_leaves_the_saved_row_alone(self):
        sql, args = self.run_sql(lambda c: db.add_access_request(c, "a@example.com"))
        self.assertIn("ON CONFLICT (email) DO NOTHING", sql)
        self.assertEqual(args, ("a@example.com",))

    def test_the_cap_counts_only_the_last_window(self):
        sql, args = self.run_sql(lambda c: db.count_recent_access_requests(c, 60))
        self.assertIn("created_at > now() - make_interval(mins => %s)", sql)
        self.assertEqual(args, (60,))

    def test_a_saved_request_is_committed(self):
        conn = mock.MagicMock()
        conn.cursor.return_value.__enter__.return_value.fetchone.return_value = (0,)
        with mock.patch.object(waitlist, "get_conn", lambda: conn):
            self.assertEqual(waitlist.submit("a@example.com", ""), "done")
        conn.commit.assert_called_once()
        conn.close.assert_called_once()


class Failure(Base):
    def test_a_database_problem_is_said_plainly_and_keeps_the_email(self):
        def boom():
            raise psycopg2.OperationalError("down")
        with mock.patch.object(waitlist, "get_conn", boom):
            response = self.post("pat@example.com")
        html = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 503)
        self.assertRegex(html, r"data-state=\"failed\">That didn't go through")
        self.assertIn('value="pat@example.com"', html)


class SignInPage(unittest.TestCase):
    def test_the_sign_in_page_links_to_the_waitlist(self):
        html = dapp.app.test_client().get("/login").get_data(as_text=True)
        self.assertIn('href="/request-access">Join the waitlist</a>', html)


if __name__ == "__main__":
    unittest.main()
