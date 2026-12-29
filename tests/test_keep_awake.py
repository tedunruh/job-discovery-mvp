"""SC-110: the Render job keeps the website awake; nothing else does so from Python."""
import os
import time
import unittest
from datetime import datetime
from unittest import mock

from scheduler import keep_awake as ka
from scheduler import run_collectors as rc


def at(hour):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 29, hour, 30, tzinfo=tz)
    return mock.patch.object(ka, "datetime", Clock)


def on_render(value="true"):
    return mock.patch.dict(os.environ, {"RENDER": value})


class KeepAwake(unittest.TestCase):
    def setUp(self):
        self.get = mock.patch.object(ka.requests, "get").start()
        self.hold = mock.patch.object(ka, "HOLD_SECONDS", 0.2).start()
        self.addCleanup(mock.patch.stopall)

    def test_a_quiet_run_visits_at_the_start_and_again_after_the_hold(self):
        with on_render(), at(12):
            began = time.monotonic()
            with ka.while_running():
                pass
        self.assertGreaterEqual(time.monotonic() - began, 0.2)
        self.assertEqual(self.get.call_count, 2)
        self.assertEqual(self.get.call_args.args[0], "https://www.scoutmypath.com/login")

    def test_a_long_run_keeps_visiting(self):
        with on_render(), at(12), mock.patch.object(ka, "EVERY_SECONDS", 0.05):
            with ka.while_running():
                time.sleep(0.3)
        self.assertGreaterEqual(self.get.call_count, 5)

    def test_nothing_overnight_or_away_from_render(self):
        for env, hour in (("true", 3), ("", 12)):
            with on_render(env), at(hour):
                with ka.while_running():
                    pass
        self.get.assert_not_called()

    def test_a_sleeping_site_or_a_crashed_run_is_not_a_problem(self):
        self.get.side_effect = ka.requests.Timeout()
        with on_render(), at(12), self.assertRaises(RuntimeError):
            with ka.while_running():
                raise RuntimeError("the run broke")
        self.assertEqual(self.get.call_count, 2)


class OnlyTheSideJob(unittest.TestCase):
    def test_run_wraps_the_workday_job_and_not_the_main_one(self):
        for only, times in (("workday", 1), ("", 0)):
            with mock.patch.dict(os.environ, {"COLLECT_ONLY": only}), mock.patch.object(rc, "_run"), \
                 mock.patch.object(rc, "check_neon_quota", return_value=[]), mock.patch.object(rc, "previous_streak", return_value=None), \
                 mock.patch.object(rc, "ping_success"), mock.patch.object(rc, "notify_health_alerts"), \
                 mock.patch.object(rc.keep_awake, "while_running") as awake:
                rc.run()
            self.assertEqual(awake.call_count, times, only)


if __name__ == "__main__":
    unittest.main()
