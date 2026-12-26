"""The benchmark check's rules (SC-103). Offline: no database, no job sites."""
import unittest
from datetime import datetime, timedelta, timezone

from scripts.benchmark_check import (
    BENCHMARK, POSTED_DEFAULT, DEFAULT_SETTINGS, SINCE, age_note, board_line, hidden_by, is_the_role, lag_line, why_not_collected,
)

NOW = datetime(2026, 12, 15, 18, 0, tzinfo=timezone.utc)


def role(**over):
    return {"title": "Product Designer", "location": "Remote, United States", "remote_type": "remote",
            "status": "open", "applied": None, "hidden_at": None, **over}


def settings(**over):
    return {**DEFAULT_SETTINGS, **over}


class Benchmark(unittest.TestCase):
    def test_there_are_ten_companies(self):
        self.assertEqual(len({b[0] for b in BENCHMARK}), 10)

    def test_the_title_must_hold_every_word_whole(self):
        self.assertTrue(is_the_role("Lead Product Designer (AI Experience)", ["lead", "product designer"]))
        self.assertFalse(is_the_role("Senior Product Designer", ["lead", "product designer"]))
        self.assertFalse(is_the_role("Design Engineer", ["product designer"]))
        self.assertFalse(is_the_role(None, ["product designer"]))


class Boards(unittest.TestCase):
    def test_unknown_missing_off_and_listed(self):
        self.assertFalse(board_line(None, None)[1])
        self.assertEqual(board_line(None, "zerohomes"), ("not listed", False))
        self.assertEqual(board_line({"tier": "off", "last_success_at": NOW}, "x"), ("listed, but switched off", False))
        self.assertEqual(board_line({"tier": "hot", "last_success_at": NOW}, "x"),
                         ("listed, last read 12/15 12:00 PM", True))

    def test_why_a_role_is_missing(self):
        self.assertIn("does not read", why_not_collected(None, False))
        for last in (None, SINCE - timedelta(days=1)):
            self.assertIn("not managed to read", why_not_collected({"last_success_at": last}, True))
        self.assertIn("no role with this title", why_not_collected({"last_success_at": NOW}, True))


class Filters(unittest.TestCase):
    def test_a_us_remote_role_shows_by_default(self):
        self.assertEqual(hidden_by(role(), settings()), [])

    def test_each_rule_is_named(self):
        cases = [
            ("closed", role(status="closed"), settings()),
            ("on-site", role(location="London, UK", remote_type=None), settings()),
            ("outside the US", role(location="Cairo"), settings()),
            ("target titles", role(), settings(titles=["ux researcher"])),
            ("level", role(title="Senior Product Designer"), settings(level="principal")),
            ("city", role(location="Austin, TX", remote_type=None), settings(work_types=[], city="Denver")),
            ("marked applied", role(applied=True), settings()),
            ("hidden by hand", role(hidden_at=NOW), settings()),
        ]
        for word, r, s in cases:
            rules = hidden_by(r, s)
            self.assertEqual(len(rules), 1, (word, rules))
            self.assertIn(word, rules[0])

    def test_every_rule_that_applies_is_listed(self):
        self.assertEqual(len(hidden_by(role(location="Cairo", status="closed"), settings(titles=["x"]))), 3)


class Timing(unittest.TestCase):
    def test_the_four_hour_target(self):
        self.assertEqual(lag_line(NOW, NOW + timedelta(minutes=7)), "stored 7m after posting (within 4 hours)")
        self.assertEqual(lag_line(NOW, NOW + timedelta(hours=4)), "stored 4h 00m after posting (within 4 hours)")
        self.assertEqual(lag_line(NOW, NOW + timedelta(hours=5, minutes=3)), "stored 5h 03m after posting (OVER 4 hours)")

    def test_a_repost_or_no_posting_time_gives_no_delay(self):
        self.assertIn("reposted", lag_line(NOW, NOW - timedelta(minutes=1)))
        self.assertIn("no posting time", lag_line(None, NOW))

    def test_a_first_scan_or_a_day_only_date_is_never_called_within_the_target(self):
        for line in (lag_line(NOW, NOW), lag_line(NOW, NOW + timedelta(hours=1), "workday")):
            self.assertIn("unknown", line)
            self.assertNotIn("4 hours", line)

    def test_a_role_older_than_the_default_week_says_so(self):
        self.assertEqual(age_note(NOW, NOW + timedelta(days=6)), "")
        self.assertIn("Posted filter", age_note(NOW, NOW + timedelta(days=8)))

    def test_the_week_matches_the_dashboard(self):
        from dashboard import app as dapp
        self.assertEqual(dapp.RANGES[dapp.DEFAULT_RANGE][2], POSTED_DEFAULT)


if __name__ == "__main__":
    unittest.main()
