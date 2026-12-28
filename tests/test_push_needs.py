import os
import tempfile
import unittest
from datetime import datetime, timezone
from unittest import mock

from scheduler import notify
from scripts import push_needs

NOW = datetime(2026, 12, 29, 4, 0, tzinfo=timezone.utc)  # 10 PM Central


def item(n, urgency="today", **more):
    return {"id": f"n-{n}", "data": {"title": f"Do thing {n}", "urgency": urgency, "status": "open", **more}}


class PushNeeds(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.record = os.path.join(folder.name, "sent.json")
        env = mock.patch.dict(os.environ, {"NTFY_HEALTH_TOPIC": "test-only"})
        env.start()
        self.addCleanup(env.stop)
        post = mock.patch.object(notify.requests, "post")
        self.post = post.start()
        self.addCleanup(post.stop)

    def run_it(self, items, send=True, now=NOW):
        return push_needs.run(items, send, now, self.record)

    def test_one_push_for_the_urgent_ones_most_urgent_first(self):
        items = [item(1, "sprint"), item(2), item(3, "now"), item(4, "today"), item(5, "sprint")]
        _, ids = self.run_it(items)
        self.assertEqual(ids, ["n-3", "n-2", "n-4"])
        self.post.assert_called_once()
        sent = self.post.call_args.kwargs["json"]
        self.assertEqual((sent["topic"], sent["message"]), ("test-only", "Do thing 3\nand 2 more on the board"))
        self.assertTrue(sent["click"].endswith("#needs"))

    def test_this_sprint_answered_and_pushed_items_send_nothing(self):
        items = [item(1, "sprint"), item(2, status="closed"), item(3, pushedAt="2026-12-28T13:00:00Z")]
        self.assertEqual(self.run_it(items), ("nothing to push", []))
        self.post.assert_not_called()

    def test_no_status_and_an_ended_snooze_count_as_open(self):
        items = [item(1, status=None), item(2, status="snoozed", snoozedUntil="2026-12-28T00:00:00Z"),
                 item(3, status="snoozed", snoozedUntil="2027-01-05T00:00:00Z"), item(4, status="snoozed")]
        self.assertEqual(self.run_it(items)[1], ["n-1", "n-2"])

    def test_a_second_call_the_same_night_sends_nothing(self):
        self.run_it([item(1)])
        _, ids = self.run_it([item(2)])
        self.assertEqual(ids, [])
        self.post.assert_called_once()
        _, ids = self.run_it([item(2)], now=datetime(2026, 12, 30, 4, 0, tzinfo=timezone.utc))
        self.assertEqual(ids, ["n-2"])

    def test_without_send_nothing_leaves_and_nothing_is_marked(self):
        message, ids = self.run_it([item(1)], send=False)
        self.assertEqual(ids, [])
        self.assertNotIn("test-only", message)
        self.post.assert_not_called()

    def test_a_failed_send_or_no_channel_marks_nothing(self):
        self.post.side_effect = notify.requests.ConnectionError("down")
        self.assertEqual(self.run_it([item(1)]), ("failed", []))
        with mock.patch.dict(os.environ, {"NTFY_HEALTH_TOPIC": ""}):
            self.assertEqual(self.run_it([item(1)]), ("no channel", []))
        self.assertFalse(os.path.exists(self.record))

    def test_it_arrives_at_the_next_seven_am_central(self):
        def at(*utc):
            return notify.next_seven_am(datetime(*utc, tzinfo=timezone.utc)).astimezone(timezone.utc)

        self.assertEqual(at(2026, 12, 29, 4, 0), datetime(2026, 12, 29, 13, 0, tzinfo=timezone.utc))   # 10 PM
        self.assertEqual(at(2026, 12, 29, 12, 0), datetime(2026, 12, 29, 13, 0, tzinfo=timezone.utc))  # 6 AM
        self.assertEqual(at(2026, 12, 29, 14, 0), datetime(2026, 12, 30, 13, 0, tzinfo=timezone.utc))  # 8 AM
        self.assertEqual(at(2027, 3, 14, 4, 0), datetime(2027, 3, 14, 12, 0, tzinfo=timezone.utc))     # clocks go forward
        self.assertEqual(at(2027, 11, 7, 4, 0), datetime(2027, 11, 7, 13, 0, tzinfo=timezone.utc))     # clocks go back


if __name__ == "__main__":
    unittest.main()
