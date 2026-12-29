"""Offline tests for discovered-board scheduling and work-type matching (no network/DB)."""
import unittest
from datetime import datetime, timedelta, timezone

from role_categories import matches_work_type
from scheduler import run_collectors as rc


def board(i, tier):
    return {"id": i, "name": f"b{i}", "ats_type": "greenhouse", "ats_identifier": f"b{i}", "full_ingest_at": None, "tier": tier}


START = datetime(2026, 12, 29, tzinfo=timezone.utc)


class SelectTail(unittest.TestCase):
    def setUp(self):
        # Ashby: hot every run, cold by time since last check. Greenhouse and Workday pick their own (below).
        self.companies = [dict(c, ats_type="ashby", last_checked_at=None) for c in
                          [board(i, "hot") for i in range(1, 51)] + [board(i, "cold") for i in range(1000, 1500)]]

    def run_at(self, minutes):
        """Run the collector's picking at each of these minutes, remembering what was checked.
        Returns (cold ids picked per run, longest any cold board went between checks, in hours)."""
        boards = [dict(c) for c in self.companies]
        per_run, longest = [], 0.0
        previous = None
        for m in minutes:
            now = START + timedelta(minutes=m)
            picked = rc.select_tail(boards, now=now.timestamp(), gap_minutes=None if previous is None else m - previous)
            previous = m
            per_run.append([c["id"] for c in picked if c["tier"] == "cold"])
            for c in picked:
                if c["tier"] == "cold" and c["last_checked_at"] is not None:
                    longest = max(longest, (now - c["last_checked_at"]).total_seconds() / 3600)
                c["last_checked_at"] = now
        for c in boards:
            if c["tier"] == "cold" and c["last_checked_at"] is not None:
                longest = max(longest, (START + timedelta(minutes=minutes[-1]) - c["last_checked_at"]).total_seconds() / 3600)
        return per_run, longest

    def test_hot_boards_scanned_every_run(self):
        for slot in range(rc.COLD_SLICES):
            picked = rc.select_tail(self.companies, now=slot * rc.RUN_INTERVAL_SECONDS)
            self.assertEqual({c["id"] for c in picked if c["tier"] == "hot"}, set(range(1, 51)))

    def test_cold_boards_are_each_checked_about_every_four_hours(self):
        per_run, longest = self.run_at([15 * i for i in range(96)])
        self.assertLessEqual(longest, 4.25)
        counts = {}
        for ids in per_run:
            for i in ids:
                counts[i] = counts.get(i, 0) + 1
        self.assertEqual(set(counts), set(range(1000, 1500)))
        self.assertEqual(set(counts.values()), {6})

    def test_skipped_runs_delay_a_board_by_runs_not_by_a_whole_cycle(self):
        # one run in five never starts, as GitHub's schedule did on 12/28 (20 of 96 quarter hours)
        per_run, longest = self.run_at([15 * i for i in range(192) if i % 5 != 3])
        self.assertEqual({i for ids in per_run for i in ids}, set(range(1000, 1500)))
        self.assertLessEqual(longest, 5)

    def test_runs_that_are_all_late_still_keep_up(self):
        # GitHub started runs about 25 minutes apart on the night of 12/28, and a fixed sixteenth fell behind
        per_run, longest = self.run_at([25 * i for i in range(60)])
        self.assertLessEqual(longest, 5)
        self.assertLessEqual(max(len(ids) for ids in per_run), 53)  # ceil(500 / 16 * 25 / 15)

    def test_an_on_time_run_takes_a_sixteenth_and_no_run_more_than_two(self):
        per_run, _ = self.run_at([0, 15, 600, 615, 630])
        self.assertEqual([len(ids) for ids in per_run], [32, 32, 63, 32, 32])

    def test_a_cold_board_checked_recently_waits(self):
        now = START.timestamp()
        boards = [dict(c, last_checked_at=START - timedelta(hours=h))
                  for c, h in zip(self.companies[50:53], (3.5, 3.9, 9))]
        self.assertEqual([c["id"] for c in rc.select_tail(boards, now=now)], [boards[2]["id"]])

    def test_each_site_has_its_own_share(self):
        both = self.companies + [dict(c, id=c["id"] + 10000, ats_type="rippling") for c in self.companies[50:82]]
        picked = [c for c in rc.select_tail(both, now=START.timestamp()) if c["tier"] == "cold"]
        self.assertEqual(sum(c["ats_type"] == "ashby" for c in picked), 32)
        self.assertEqual(sum(c["ats_type"] == "rippling" for c in picked), 2)

    def test_off_and_core_never_in_tail(self):
        mixed = self.companies + [board(9001, "off"), board(9002, "core")]
        for slot in range(rc.COLD_SLICES):
            ids = {c["id"] for c in rc.select_tail(mixed, now=slot * rc.RUN_INTERVAL_SECONDS)}
            self.assertNotIn(9001, ids)
            self.assertNotIn(9002, ids)


NOW = datetime(2026, 12, 27, 12, tzinfo=timezone.utc)


def gh(i, tier, hours_ago=None):
    last = None if hours_ago is None else NOW - timedelta(hours=hours_ago)
    return dict(board(i, tier), ats_type="greenhouse", last_checked_at=last)


class GreenhousePacing(unittest.TestCase):
    def picked(self, boards):
        return [c["id"] for c in rc.select_tail(boards, now=NOW.timestamp())]

    def test_hot_is_due_after_two_hours_and_cold_after_four(self):
        boards = [gh(1, "hot", 1.9), gh(2, "hot", 2), gh(3, "cold", 3.9), gh(4, "cold", 4)]
        self.assertEqual(sorted(self.picked(boards)), [2, 4])

    def test_never_checked_leads_then_the_longest_overdue(self):
        boards = [gh(1, "hot", 3), gh(2, "cold", 30), gh(3, "hot", 9), gh(4, "cold")]
        self.assertEqual(self.picked(boards), [4, 2, 3, 1])

    def test_never_more_than_the_cap_and_core_and_off_stay_out(self):
        boards = [gh(i, "hot", 5) for i in range(1000)] + [gh(5000, "core", 50), gh(5001, "off", 50)]
        ids = self.picked(boards)
        self.assertEqual(len(ids), rc.GREENHOUSE_TAIL_CAP)
        self.assertLess(max(ids), 5000)

    def test_twelve_hours_of_late_and_missed_runs(self):
        boards = [gh(i, "hot", 2) for i in range(1500)] + [gh(i, "cold", 4) for i in range(1500, 3000)]
        by_id = {c["id"]: c for c in boards}
        now, worst = NOW, {"hot": 0.0, "cold": 0.0}
        gaps = [15, 18, 36, 13, 15, 9]  # minutes between runs, as GitHub's timer really behaves
        for n in range(48):
            now += timedelta(minutes=gaps[n % len(gaps)])
            for c in rc.select_tail(boards, now=now.timestamp()):
                board_ = by_id[c["id"]]
                if n > 16:  # after the start, when everything was due at once
                    wait = (now - board_["last_checked_at"]).total_seconds() / 3600
                    worst[board_["tier"]] = max(worst[board_["tier"]], wait)
                board_["last_checked_at"] = now
        self.assertLess(worst["hot"], 3)
        self.assertLess(worst["cold"], 5)


def wd(i, tier="hot", hours_ago=None, now=NOW):
    last = None if hours_ago is None else now - timedelta(hours=hours_ago)
    return dict(board(i, tier), ats_type="workday", last_checked_at=last)


class WorkdayCadence(unittest.TestCase):
    # NOW is noon UTC = 7 AM in New York; DAY is noon in New York
    DAY = datetime(2026, 12, 28, 17, tzinfo=timezone.utc)

    def at(self, *utc):
        return datetime(*utc, tzinfo=timezone.utc).timestamp()

    def test_open_from_eight_in_the_east_to_eight_in_the_west(self):
        self.assertFalse(rc.workday_hours(self.at(2026, 12, 28, 12, 59)))  # 7:59 AM New York
        self.assertTrue(rc.workday_hours(self.at(2026, 12, 28, 13, 0)))
        self.assertTrue(rc.workday_hours(self.at(2026, 12, 29, 3, 59)))    # 7:59 PM Los Angeles
        self.assertFalse(rc.workday_hours(self.at(2026, 12, 29, 4, 0)))
        self.assertTrue(rc.workday_hours(self.at(2027, 6, 1, 12, 0)))      # summer: 8 AM New York is 12:00 UTC

    def test_due_once_a_day_design_boards_first_then_longest_overdue_and_capped(self):
        boards = [wd(1, hours_ago=19, now=self.DAY), wd(2, hours_ago=21, now=self.DAY), wd(3, hours_ago=50, now=self.DAY), wd(4, now=self.DAY),
                  dict(wd(5, hours_ago=22, now=self.DAY), posts_design=True)]
        picked = rc.order_for_fairness(rc.select_tail(boards, now=self.DAY.timestamp()))
        self.assertEqual([c["id"] for c in picked], [5, 4, 3, 2])
        many = [wd(i, now=self.DAY) for i in range(300)] + [dict(wd(999, now=self.DAY), posts_design=True)]
        picked = rc.select_tail(many, now=self.DAY.timestamp())
        self.assertEqual((len(picked), picked[0]["id"]), (rc.WORKDAY_CAP, 999))
        self.assertEqual(rc.select_tail(many, now=self.at(2026, 12, 29, 6, 0)), [])  # night

    def test_core_workday_waits_its_turn_and_other_core_runs_every_time(self):
        core = [wd(1, "core", 5, self.DAY), wd(2, "core", 21, self.DAY), board(100, "core")]
        self.assertEqual(sorted(c["id"] for c in rc.select_core(core, now=self.DAY.timestamp())), [2, 100])
        self.assertEqual([c["id"] for c in rc.select_core(core, now=self.at(2026, 12, 29, 6, 0))], [100])

    def test_when_only_some_boards_fit_the_design_ones_are_read_every_day(self):
        # as measured: about 6 boards answered per run and a run about every 30 minutes, for 289 boards
        boards = [dict(wd(i), posts_design=i <= 119) for i in range(1, 290)]
        by_id, reads = {c["id"]: c for c in boards}, {c["id"]: 0 for c in boards}
        now = datetime(2026, 12, 28, 13, 1, tzinfo=timezone.utc)
        for day in range(5):
            while rc.workday_hours(now.timestamp()):
                for c in rc.order_for_fairness(rc.select_tail(boards, now=now.timestamp()))[:6]:
                    by_id[c["id"]]["last_checked_at"] = now
                    reads[c["id"]] += 1
                now += timedelta(minutes=30)
            while not rc.workday_hours(now.timestamp()):
                now += timedelta(minutes=30)
        self.assertGreaterEqual(min(reads[i] for i in range(1, 120)), 4)
        self.assertGreaterEqual(min(reads.values()), 1)  # the others still come round

    def test_a_full_read_every_third_day(self):
        days = [self.at(2026, 12, d, 17, 0) for d in (28, 29, 30)]
        self.assertEqual([sum(rc._workday_full_turn(i, t) for t in days) for i in range(1, 7)], [1] * 6)


class WorkTypeMatching(unittest.TestCase):
    def test_default_when_never_chosen_is_remote(self):
        self.assertTrue(matches_work_type("remote", None))
        self.assertFalse(matches_work_type("onsite", None))
        self.assertFalse(matches_work_type("hybrid", None))
        self.assertFalse(matches_work_type(None, None))  # remote outside the US only shows under Any

    def test_any(self):
        for prefs in ([], ["remote", "hybrid", "onsite"]):
            for wt in ("remote", "hybrid", "onsite", None):
                self.assertTrue(matches_work_type(wt, prefs), (wt, prefs))

    def test_specific_choices(self):
        self.assertTrue(matches_work_type("hybrid", ["remote", "hybrid"]))
        self.assertFalse(matches_work_type("onsite", ["remote", "hybrid"]))


class TailFetch(unittest.TestCase):
    def test_keeps_only_storable_design_postings(self):
        postings = [
            {"ats_posting_id": "1", "title": "Senior Product Designer", "url": "http://x/1"},
            {"ats_posting_id": "2", "title": "Account Executive", "url": "http://x/2"},
            {"ats_posting_id": "3", "title": "UX Researcher", "url": None},          # no URL: unusable
            {"ats_posting_id": None, "title": "Brand Designer", "url": "http://x/4"},  # no id: unusable
        ]
        rc.TAIL_COLLECTORS["greenhouse"] = lambda ident: postings
        res, err = rc._fetch_tail(board(1, "hot"))
        self.assertIsNone(err)
        self.assertEqual([p["title"] for p in res["design"]], ["Senior Product Designer"])
        self.assertTrue(res["alive"])

    def test_empty_board_is_not_alive_and_errors_are_returned_not_raised(self):
        rc.TAIL_COLLECTORS["greenhouse"] = lambda ident: []
        res, err = rc._fetch_tail(board(1, "hot"))
        self.assertFalse(res["alive"])

        def boom(ident):
            raise RuntimeError("down")
        rc.TAIL_COLLECTORS["greenhouse"] = boom
        res, err = rc._fetch_tail(board(1, "hot"))
        self.assertIsNone(res)
        self.assertIsInstance(err, RuntimeError)


if __name__ == "__main__":
    unittest.main()


class Fairness(unittest.TestCase):
    def test_least_recently_checked_first_and_never_checked_leads(self):
        from datetime import datetime, timedelta, timezone
        now = datetime.now(timezone.utc)
        boards = [dict(board(1, "hot"), last_checked_at=now - timedelta(minutes=5)),
                  dict(board(2, "hot"), last_checked_at=None),
                  dict(board(3, "hot"), last_checked_at=now - timedelta(hours=3)),
                  dict(board(4, "hot"), last_checked_at=now - timedelta(minutes=20))]
        self.assertEqual([c["id"] for c in rc.order_for_fairness(boards)], [2, 3, 4, 1])

    def test_a_cut_off_board_goes_first_next_time(self):
        # a run scans only the first two; the other two keep their old timestamps and so lead next run
        from datetime import datetime, timedelta, timezone
        now = datetime.now(timezone.utc)
        boards = [dict(board(i, "hot"), last_checked_at=now - timedelta(hours=i)) for i in range(1, 5)]
        order = [c["id"] for c in rc.order_for_fairness(boards)]
        self.assertEqual(order, [4, 3, 2, 1])
