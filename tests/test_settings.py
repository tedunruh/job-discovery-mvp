"""SC-91: Settings in the payments-off state, and Sign out everywhere (no network or database)."""
import os
import unittest
from unittest import mock

from dashboard import app as dapp

ORIGIN = {"Origin": "http://localhost"}


def dialog(email="pat@example.com"):
    with dapp.app.test_request_context("/"):
        return dapp.render_template("_settings_dialog.html", email=email)


class Dialog(unittest.TestCase):
    def test_account_and_plan_in_the_payments_off_state(self):
        html = dialog()
        self.assertIn("pat@example.com", html)
        self.assertIn('action="/logout"', html)
        self.assertIn('action="/logout/everywhere"', html)
        self.assertIn(">Free</p>", html)
        self.assertIn("There's nothing to pay. If that changes, you'll hear from me first, and nothing is charged until you choose a plan.", html.replace("&#39;", "'"))

    def test_nothing_can_be_bought(self):
        html = dialog().lower()
        for word in ("price", "card ending", "change plan", "cancel plan", "receipts", "/billing", "checkout"):
            self.assertNotIn(word, html, word)


class SignOutEverywhere(unittest.TestCase):
    def test_it_ends_only_the_signed_in_persons_sessions(self):
        ended, unpushed = [], []
        with mock.patch.object(dapp, "get_conn", lambda: mock.MagicMock()), \
             mock.patch.object(dapp, "delete_all_push_subscriptions", lambda conn, user_id: unpushed.append(user_id)), \
             mock.patch.object(dapp, "get_session_user", lambda conn, token: ((7, False) if token == "mine" else (None, False))), \
             mock.patch.object(dapp, "revoke_user_sessions", lambda conn, user_id: ended.append(user_id)):
            client = dapp.app.test_client()
            client.set_cookie(dapp.SESSION_COOKIE, "mine")
            response = client.post("/logout/everywhere", data={"user_id": "1"}, headers=ORIGIN)
            self.assertEqual((response.status_code, ended, unpushed), (302, [7], [7]))  # alerts stop on every device
            self.assertIn("/login", response.headers["Location"])
            signed_out = dapp.app.test_client().post("/logout/everywhere", headers=ORIGIN)
            self.assertEqual((signed_out.status_code, ended), (302, [7]))


if __name__ == "__main__":
    unittest.main()
