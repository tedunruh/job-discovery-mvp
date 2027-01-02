"""The Render job starts the main run when GitHub's timer is late."""
import os
import unittest
from unittest import mock

from scheduler import backup_timer as bt
from scheduler import run_collectors as rc


class BackupTimer(unittest.TestCase):
    def call(self, since, token="t0ken", status=204, db_error=None):
        response = mock.Mock(ok=status < 400, status_code=status)
        with mock.patch.dict(os.environ, {"GITHUB_DISPATCH_TOKEN": token}), \
             mock.patch.object(bt, "get_conn", side_effect=db_error), \
             mock.patch.object(bt, "minutes_since_main_run", return_value=since), \
             mock.patch.object(bt.requests, "post", return_value=response) as post:
            return bt.start_main_run_if_late(), post

    def test_does_nothing_without_a_token(self):
        asked, post = self.call(since=600, token="", db_error=AssertionError("must not look"))
        self.assertFalse(asked)
        post.assert_not_called()

    def test_leaves_an_on_time_run_alone(self):
        asked, post = self.call(since=bt.LATE_AFTER_MINUTES)
        self.assertFalse(asked)
        post.assert_not_called()

    def test_starts_a_late_run_on_main(self):
        asked, post = self.call(since=bt.LATE_AFTER_MINUTES + 1)
        self.assertTrue(asked)
        self.assertEqual(post.call_args.args[0], bt.DISPATCH_URL)
        self.assertEqual(post.call_args.kwargs["json"], {"ref": "main"})
        self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer t0ken")

    def test_a_refusal_or_a_broken_database_does_not_raise(self):
        with mock.patch.object(bt, "get_ats_cooloffs", side_effect=RuntimeError("down")):
            self.assertFalse(self.call(since=600, status=401)[0])
        self.assertFalse(self.call(since=600, db_error=RuntimeError("down"))[0])

    def test_a_refused_key_is_said_once_a_day_and_never_shows_the_key(self):
        for told_hours, sent in ((None, 1), (2.0, 0), (25.0, 1)):
            rows = {} if told_hours is None else {bt.NOTICE_KEY: {"alerted_hours": told_hours}}
            with mock.patch.object(bt, "get_ats_cooloffs", return_value=rows), \
                 mock.patch.object(bt, "save_ats_cooloff") as save, \
                 mock.patch.object(bt, "notify_health_alerts", return_value=True) as notify, \
                 mock.patch("builtins.print") as printed:
                self.assertFalse(self.call(since=600, token="s3cret", status=401)[0])
            self.assertEqual((notify.call_count, save.call_count), (sent, sent), told_hours)
            self.assertNotIn("s3cret", str(printed.call_args_list) + str(notify.call_args_list))

    def test_only_the_side_job_uses_it(self):
        for only, times in (("workday", 1), ("", 0)):
            with mock.patch.dict(os.environ, {"COLLECT_ONLY": only, "COLLECT_SKIP": ""}), \
                 mock.patch.object(rc.backup_timer, "start_main_run_if_late") as start, \
                 mock.patch.object(rc, "_run"), mock.patch.object(rc, "check_neon_quota", return_value=[]), \
                 mock.patch.object(rc, "previous_streak", return_value=None), mock.patch.object(rc, "ping_success"):
                rc.run()
            self.assertEqual(start.call_count, times, only)


if __name__ == "__main__":
    unittest.main()
