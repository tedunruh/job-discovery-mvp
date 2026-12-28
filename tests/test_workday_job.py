"""SC-106: Workday is read by its own job; the main run leaves it alone and notices if that job stops."""
import os
import unittest
from unittest import mock

from scheduler import run_collectors as rc


def env(**kw):
    base = {"COLLECT_ONLY": "", "COLLECT_SKIP": ""}
    base.update(kw)
    return mock.patch.dict(os.environ, base)


class WhichSites(unittest.TestCase):
    def test_unset_means_every_site(self):
        with env():
            self.assertEqual(rc._sites(), set(rc.COLLECTORS))

    def test_github_leaves_workday_out_and_render_reads_only_it(self):
        with env(COLLECT_SKIP="workday"):
            self.assertEqual(rc._sites(), set(rc.COLLECTORS) - {"workday"})
        with env(COLLECT_ONLY=" Workday "):
            self.assertEqual(rc._sites(), {"workday"})


class OnceADay(unittest.TestCase):
    def test_every_board_gets_one_full_read_a_day_in_a_run_that_picks_it(self):
        day = 96 * rc.RUN_INTERVAL_SECONDS
        for company_id in range(200, 400):
            turns = [t for t in range(0, day, rc.RUN_INTERVAL_SECONDS) if rc._workday_full_turn(company_id, t)]
            self.assertEqual(len(turns), 1)
            for total in ("design:3", "design:900"):  # an ordinary and a very large employer
                board = {"id": company_id, "ats_type": "workday", "tier": "hot", "scan_marker": total}
                self.assertEqual(rc.select_tail([board], turns[0]), [board])
            board = {"id": company_id, "ats_type": "workday", "tier": "cold", "scan_marker": None}
            self.assertEqual(rc.select_tail([board], turns[0]), [board])


class SilentJob(unittest.TestCase):
    def test_said_once_when_it_passes_three_hours(self):
        self.assertFalse(rc.side_job_went_silent(None, 15))   # never ran: not set up yet
        self.assertFalse(rc.side_job_went_silent(170, 15))
        self.assertTrue(rc.side_job_went_silent(188, 15))
        self.assertFalse(rc.side_job_went_silent(203, 15))


class SideJobIsQuiet(unittest.TestCase):
    def test_its_crash_does_not_alert_or_touch_the_watchdog(self):
        with env(COLLECT_ONLY="workday"), mock.patch.object(rc, "_run", side_effect=RuntimeError("x")), \
             mock.patch.object(rc, "notify_health_alerts") as notify, mock.patch.object(rc, "ping_failure") as fail, \
             mock.patch.object(rc, "check_neon_quota") as quota:
            with self.assertRaises(RuntimeError):
                rc.run()
        notify.assert_not_called(); fail.assert_not_called(); quota.assert_not_called()

    def test_a_finished_run_pings_nothing(self):
        with env(COLLECT_ONLY="workday"), mock.patch.object(rc, "_run"), mock.patch.object(rc, "ping_success") as ok, \
             mock.patch.object(rc, "previous_streak") as streak:
            rc.run()
        ok.assert_not_called(); streak.assert_not_called()


if __name__ == "__main__":
    unittest.main()
