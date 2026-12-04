"""SC-77: every link Scout makes comes from one setting (config.BASE_URL)."""
import importlib
import os
import subprocess
import unittest
from unittest import mock

import config
from dashboard import app as dapp
from scheduler import notify

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def loaded_with(env):
    """config.BASE_URL as it would be with this environment; the module is put back afterwards."""
    clean = {k: v for k, v in os.environ.items() if k != "DASHBOARD_URL"}
    with mock.patch.dict(os.environ, dict(clean, **env), clear=True):
        value = importlib.reload(config).BASE_URL
    importlib.reload(config)
    return value


class Setting(unittest.TestCase):
    def test_the_default_is_the_new_address(self):
        self.assertEqual(loaded_with({}), "https://www.scoutmypath.com")

    def test_an_empty_variable_falls_back_to_the_default(self):
        self.assertEqual(loaded_with({"DASHBOARD_URL": ""}), "https://www.scoutmypath.com")

    def test_a_set_variable_wins_and_loses_its_trailing_slash(self):
        self.assertEqual(loaded_with({"DASHBOARD_URL": "https://example.test/"}), "https://example.test")


class SignInLink(unittest.TestCase):
    def sent_link(self, is_prod, env=None):
        sent = []
        clean = {k: v for k, v in os.environ.items() if k != "DASHBOARD_URL"}
        with mock.patch.dict(os.environ, dict(clean, **(env or {})), clear=True), \
             mock.patch.object(dapp, "IS_PROD", is_prod), \
             mock.patch.object(config, "BASE_URL", "https://www.scoutmypath.com"), \
             mock.patch.object(dapp, "get_conn", lambda: mock.MagicMock()), \
             mock.patch.object(dapp, "get_user_by_email", lambda c, e: {"id": 5}), \
             mock.patch.object(dapp, "too_many_recent_links", lambda c, uid: False), \
             mock.patch.object(dapp, "create_magic_link", lambda c, uid: "tok"), \
             mock.patch.object(dapp, "send_magic_link_email", lambda e, url: sent.append(url)):
            dapp.app.test_client().post("/login", data={"email": "pat@example.com"}, base_url="https://other.example")
        return sent[0]

    def test_live_it_uses_the_setting_even_when_the_request_came_in_elsewhere(self):
        self.assertEqual(self.sent_link(True), "https://www.scoutmypath.com/verify?token=tok")

    def test_a_local_run_links_back_to_itself(self):
        self.assertEqual(self.sent_link(False), "https://other.example/verify?token=tok")

    def test_a_set_variable_applies_off_render_too(self):
        self.assertEqual(self.sent_link(False, {"DASHBOARD_URL": "x"}), "https://www.scoutmypath.com/verify?token=tok")


class PushLinks(unittest.TestCase):
    def test_alert_and_check_in_links_start_with_the_setting(self):
        self.assertEqual(notify.DASHBOARD_URL, config.BASE_URL)
        for link in (notify.alert_link("abc"), notify.checkin_link("abc", False), notify.checkin_link("abc", True),
                     notify.checkin_link(None, False)):
            self.assertTrue(link.startswith(config.BASE_URL + "/"), link)


class OldAddress(unittest.TestCase):
    OLD = "https://job-discovery-dashboard.onrender.com"
    NEW = "https://www.scoutmypath.com"

    def ask(self, path, method="GET", host=None, base=None):
        with mock.patch.object(config, "BASE_URL", base or self.NEW), \
             mock.patch.object(dapp, "get_conn", lambda: mock.MagicMock()), \
             mock.patch.object(dapp, "verify_magic_link", lambda c, t: None):
            return dapp.app.test_client().open(path, method=method, base_url=host or self.OLD)

    def test_old_links_keep_their_path_and_query(self):
        for path in ("/a/tok_en-1", "/a/tok/checkin?all=1", "/verify?token=abc", "/login", "/"):
            response = self.ask(path)
            self.assertEqual((response.status_code, response.headers["Location"]), (302, self.NEW + path), path)

    def test_a_link_preview_is_redirected_too(self):
        self.assertEqual(self.ask("/a/tok", method="HEAD").headers["Location"], self.NEW + "/a/tok")

    def test_posts_and_other_hosts_are_left_alone(self):
        with mock.patch.object(dapp, "get_user_by_email", lambda c, e: None):
            self.assertEqual(self.ask("/login", method="POST").status_code, 200)
        for host in (self.NEW, "http://localhost:5000", "https://scoutmypath.com"):
            self.assertEqual(self.ask("/login", host=host).status_code, 200, host)

    def test_it_is_off_when_the_setting_is_the_old_address(self):
        self.assertEqual(self.ask("/login", base=self.OLD).status_code, 200)


class KeepAwake(unittest.TestCase):
    def ping_line(self, env):
        """The script's own line about what it pinged, with curl replaced so nothing leaves the machine."""
        clean = {k: v for k, v in os.environ.items() if k != "DASHBOARD_URL"}
        script = "curl() { printf 200; }; export -f curl; bash scripts/keep_awake.sh"
        return subprocess.run(["bash", "-c", script], cwd=ROOT, capture_output=True, text=True,
                              env=dict(clean, KEEP_AWAKE_FROM_HOUR="0", **env)).stdout

    def test_it_pings_the_setting(self):
        self.assertIn("pinged https://www.scoutmypath.com/login ->", self.ping_line({}))
        self.assertIn("pinged https://example.test/login ->", self.ping_line({"DASHBOARD_URL": "https://example.test/"}))


if __name__ == "__main__":
    unittest.main()
