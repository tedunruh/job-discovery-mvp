"""SC-86: the welcome email's sender and colors (no network)."""
import os
import re
import unittest
from unittest import mock

from dashboard import auth

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(*parts):
    with open(os.path.join(ROOT, *parts)) as f:
        return f.read()


class Sender(unittest.TestCase):
    def test_sends_both_versions(self):
        with mock.patch.dict(os.environ, {"RESEND_API_KEY": "k"}), mock.patch.object(auth.requests, "post") as post:
            auth.send_welcome_email("a@example.com", "plain", "<p>html</p>", required=True)
        sent = post.call_args.kwargs["json"]
        self.assertEqual((sent["to"], sent["text"], sent["html"]), (["a@example.com"], "plain", "<p>html</p>"))
        self.assertEqual(sent["subject"], "You're in. Here's your link to Scout")

    def test_a_missing_key_on_the_live_site_is_a_failed_send_that_prints_nothing(self):
        with mock.patch.dict(os.environ, {"RESEND_API_KEY": ""}), mock.patch("builtins.print") as printed:
            with self.assertRaises(auth.EmailNotConfigured):
                auth.send_welcome_email("a@example.com", "plain", "html", required=True)
        printed.assert_not_called()

    def test_the_sign_in_email_is_unchanged(self):
        with mock.patch.dict(os.environ, {"RESEND_API_KEY": "k"}), mock.patch.object(auth.requests, "post") as post:
            auth.send_magic_link_email("a@example.com", "https://x/verify?token=t")
        sent = post.call_args.kwargs["json"]
        self.assertEqual(sent["subject"], "Your Scout sign-in link")
        self.assertEqual(sent["text"], "Sign in: https://x/verify?token=t\n\nThis link expires in 15 minutes and works once.")
        self.assertNotIn("html", sent)


class Colors(unittest.TestCase):
    def test_the_palette_colors_match_field_guide(self):
        tokens = read("field-guide", "dist", "tokens.css")
        email = read("dashboard", "templates", "email_welcome.html")
        for name in ("parchment", "ink", "forest", "parchment-light"):
            value = re.search(rf"--fg-color-palette-{name}: (#[0-9a-f]{{6}});", tokens).group(1)
            self.assertIn(value, email, name)


if __name__ == "__main__":
    unittest.main()
