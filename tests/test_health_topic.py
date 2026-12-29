"""The channel was saved as "ntfy.sh/name", so every outage warning was refused with a 400 and nobody heard."""
import os
import unittest
from unittest import mock

from scheduler import notify


class HealthTopic(unittest.TestCase):
    def sent_to(self, value):
        with mock.patch.dict(os.environ, {"NTFY_HEALTH_TOPIC": value}), mock.patch.object(notify, "_post", return_value=True) as post:
            notify.notify_health_alerts(["x"])
        return post.call_args.args[0]["topic"] if post.called else None

    def test_a_name_or_an_address_reaches_the_same_channel(self):
        for value in ("warnings-abc", "ntfy.sh/warnings-abc", "https://ntfy.sh/warnings-abc/", " warnings-abc\n"):
            self.assertEqual(self.sent_to(value), "warnings-abc", value)

    def test_unset_sends_nothing(self):
        self.assertIsNone(self.sent_to(""))


if __name__ == "__main__":
    unittest.main()
