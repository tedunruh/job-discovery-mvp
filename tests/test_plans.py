"""SC-90: everyone is on the free early-access plan, and one switch keeps payments off for everyone. Offline tests check
the switch, the guard and every route; the Live class checks the plan column against a throwaway database when
SCOUT_TEST_DATABASE_URL points at one (never production), and is skipped otherwise."""
import os
import pathlib
import re
import unittest
from unittest import mock

from flask import Flask

import config
from dashboard import app as dapp
from dashboard.billing import payments_required
from db import db

ROOT = pathlib.Path(__file__).resolve().parent.parent
PAYMENT_WORDS = re.compile(r"pay|bill|checkout|plan|subscri|invoice|card", re.I)


class OneCursor:
    def __init__(self, row):
        self.row, self.sql = row, []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        self.sql.append(" ".join(sql.split()))

    def fetchone(self):
        return self.row


class OneConn:
    def __init__(self, row):
        self.cur = OneCursor(row)

    def cursor(self, *a, **k):
        return self.cur


class TheSwitch(unittest.TestCase):
    def test_off_unless_exactly_on(self):
        for value in (None, "", "true", "True", "1", "yes", "ON", "On", "on ", " on", "off"):
            env = {k: v for k, v in os.environ.items() if k != "PAYMENTS_ENABLED"}
            if value is not None:
                env["PAYMENTS_ENABLED"] = value
            with mock.patch.dict(os.environ, env, clear=True):
                self.assertFalse(config.payments_enabled(), repr(value))
        with mock.patch.dict(os.environ, {"PAYMENTS_ENABLED": "on"}):
            self.assertTrue(config.payments_enabled())

    def test_nothing_turns_it_on(self):
        # The switch is set in no workflow, deploy file or code: only a person can turn it on, on purpose.
        hits = []
        for path in ROOT.rglob("*"):
            if any(part in (".venv", ".git", "node_modules", "private") for part in path.parts) or not path.is_file():
                continue
            if path.suffix not in (".py", ".yml", ".yaml", ".toml", ".sh", ".json", ".env", ".cfg", ".ini"):
                continue
            if path.name == "test_plans.py":
                continue
            text = path.read_text(errors="ignore")
            if re.search(r"PAYMENTS_ENABLED\s*[:=]", text) or re.search(r"PAYMENTS_ENABLED['\"]\]\s*=", text):
                hits.append(str(path.relative_to(ROOT)))
        self.assertEqual(hits, [])


class TheGuard(unittest.TestCase):
    def setUp(self):
        self.app = Flask("guard-test")

        @self.app.route("/pay-test")
        @payments_required
        def pay_test():
            return "charged"

        self.client = self.app.test_client()

    def test_off_answers_404(self):
        with mock.patch.dict(os.environ, {"PAYMENTS_ENABLED": ""}):
            self.assertEqual(self.client.get("/pay-test").status_code, 404)

    def test_on_reaches_the_page(self):
        with mock.patch.dict(os.environ, {"PAYMENTS_ENABLED": "on"}):
            self.assertEqual(self.client.get("/pay-test").status_code, 200)


class NoPaymentScreenIsReachable(unittest.TestCase):
    def test_every_payment_looking_route_is_guarded(self):
        unguarded = []
        for rule in dapp.app.url_map.iter_rules():
            if rule.endpoint == "static" or not PAYMENT_WORDS.search(rule.rule):
                continue
            if not getattr(dapp.app.view_functions[rule.endpoint], "payments_guarded", False):
                unguarded.append(rule.rule)
        self.assertEqual(unguarded, [])

    def test_guessed_payment_paths_are_not_found(self):
        client = dapp.app.test_client()
        with mock.patch.dict(os.environ, {"PAYMENTS_ENABLED": ""}):
            for path in ("/pay", "/payments", "/billing", "/checkout", "/plan", "/plans", "/subscribe",
                         "/settings/billing", "/settings/plan"):
                self.assertEqual(client.get(path).status_code, 404, path)

    def test_no_payment_provider_is_connected(self):
        reqs = (ROOT / "requirements.txt").read_text().lower()
        for sdk in ("stripe", "paddle", "braintree", "lemonsqueezy", "chargebee", "square", "paypal"):
            self.assertNotIn(sdk, reqs)
        code = "\n".join(p.read_text(errors="ignore") for d in ("dashboard", "db", "scheduler", "collectors")
                         for p in (ROOT / d).rglob("*.py"))
        code += "\n".join(p.read_text(errors="ignore") for p in (ROOT / "dashboard" / "templates").rglob("*.html"))
        for host in ("api.stripe.com", "js.stripe.com", "paddle.com", "braintreegateway", "paypal.com"):
            self.assertNotIn(host, code)
        self.assertIsNone(re.search(r'autocomplete="cc-|name="(card|cc)[-_]?(number|num)', code))


class ThePlan(unittest.TestCase):
    def test_reads_the_column(self):
        conn = OneConn(("early_access",))
        self.assertEqual(db.get_user_plan(conn, 7), "early_access")
        self.assertIn("SELECT plan FROM users WHERE id = %s", conn.cur.sql[0])

    def test_no_row_or_no_value_reads_as_free(self):
        self.assertEqual(db.get_user_plan(OneConn(None), 7), "early_access")
        self.assertEqual(db.get_user_plan(OneConn((None,)), 7), "early_access")

    def test_schema_defaults_everyone_to_early_access(self):
        schema = " ".join((ROOT / "db" / "schema.sql").read_text().split())
        self.assertIn("ALTER TABLE users ADD COLUMN IF NOT EXISTS plan TEXT NOT NULL DEFAULT 'early_access'", schema)
        self.assertIn("CHECK (plan IN ('early_access'))", schema)


LIVE_URL = os.environ.get("SCOUT_TEST_DATABASE_URL")


@unittest.skipUnless(LIVE_URL, "SCOUT_TEST_DATABASE_URL not set (a throwaway database, never production)")
class Live(unittest.TestCase):
    A = "sc90-test-a@example.com"

    def setUp(self):
        import psycopg2
        self.conn = psycopg2.connect(LIVE_URL)
        self._cleanup()

    def tearDown(self):
        self._cleanup()
        self.conn.close()

    def _cleanup(self):
        with self.conn.cursor() as cur:
            cur.execute("DELETE FROM users WHERE email = %s", (self.A,))
        self.conn.commit()

    def test_everyone_and_a_new_account_are_free(self):
        c = self.conn
        with c.cursor() as cur:
            cur.execute("SELECT DISTINCT plan FROM users")
            self.assertEqual({r[0] for r in cur.fetchall()} - {"early_access"}, set())
        uid = db.invite_user(c, self.A)[1]
        c.commit()
        self.assertEqual(db.get_user_plan(c, uid), "early_access")
        import psycopg2
        with self.assertRaises(psycopg2.errors.CheckViolation):
            with c.cursor() as cur:
                cur.execute("UPDATE users SET plan = 'paid' WHERE id = %s", (uid,))
        c.rollback()


if __name__ == "__main__":
    unittest.main()
