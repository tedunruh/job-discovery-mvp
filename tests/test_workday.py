"""Offline tests for the Workday read: one page of each search (SC-112), and what a read is allowed to change."""
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from collectors import workday
from scheduler import run_collectors as rc


class FakeWorkday:
    """Each search returns one role of its own plus one they all share."""
    def __init__(self):
        self.calls = []

    def __call__(self, method, url, json=None, **kw):
        q = json["searchText"]
        self.calls.append((q, json["offset"], json["limit"]))
        jobs = [{"title": f"{q} role", "externalPath": f"/job/{q}", "locationsText": "X", "postedOn": "Posted Today"},
                {"title": "UX Designer", "externalPath": "/job/both", "locationsText": "X", "postedOn": "Posted 9 Days Ago"}]
        m = mock.Mock(); m.json.return_value = {"total": 900, "jobPostings": jobs}; return m


class FirstPages(unittest.TestCase):
    def read(self, extra=()):
        fake = FakeWorkday()
        with mock.patch.object(workday, "request_with_retries", fake):
            return fake.calls, workday.fetch_first_pages("acme.wd1/Careers", extra)

    def test_one_request_per_search_however_many_results_there_are(self):
        calls, found = self.read()
        self.assertEqual(calls, [("product designer", 0, 20), ("ux", 0, 20)])
        self.assertEqual(sorted(p["ats_posting_id"] for p in found), ["/job/both", "/job/product designer", "/job/ux"])

    def test_a_title_someone_wants_costs_one_more_request(self):
        calls, _ = self.read(("product manager",))
        self.assertEqual([c[0] for c in calls], ["product designer", "ux", "product manager"])

    def test_recent_means_posted_in_the_last_few_days(self):
        now = datetime(2026, 12, 30, tzinfo=timezone.utc)
        ago = lambda days: {"ats_posted_at": now - timedelta(days=days)}
        self.assertTrue(workday.recently_posted(ago(0), now))
        self.assertTrue(workday.recently_posted(ago(3), now))
        self.assertFalse(workday.recently_posted(ago(4), now))
        self.assertFalse(workday.recently_posted({"ats_posted_at": None}, now))


class SavingARead(unittest.TestCase):
    def save(self, first, roles):
        upserts, alerts, kept = [], [], []

        def upsert(conn, cid, postings, backfill=False):
            upserts.append(([p["ats_posting_id"] for p in postings], backfill))
            return {p["ats_posting_id"]: i for i, p in enumerate(postings)}

        with mock.patch.object(rc, "upsert_postings", upsert), \
             mock.patch.object(rc, "keep_seen_postings_open", lambda conn, cid, ids, days, start_clock: kept.append((ids, days, start_clock))), \
             mock.patch.object(rc, "mark_stale_postings_closed") as close_missing:
            rc._write_workday(None, {"id": 1}, {"design": roles}, first, None, lambda c, company, p, i: alerts.append(p["ats_posting_id"]), None)
        close_missing.assert_not_called()  # a first page is never the whole board
        return upserts, alerts, kept

    ROLES = [{"ats_posting_id": "new", "ats_posted_at": datetime.now(timezone.utc)},
             {"ats_posting_id": "old", "ats_posted_at": datetime.now(timezone.utc) - timedelta(days=30)}]

    def test_only_a_role_posted_in_the_last_few_days_alerts(self):
        upserts, alerts, kept = self.save(False, self.ROLES)
        self.assertEqual(upserts, [(["new"], False), (["old"], True)])
        self.assertEqual(alerts, ["new"])
        self.assertEqual(kept, [(["new", "old"], rc.WORKDAY_CLOSE_DAYS, False)])

    def test_a_boards_first_read_alerts_nobody_and_starts_the_closing_clock(self):
        upserts, alerts, kept = self.save(True, self.ROLES)
        self.assertEqual((upserts, alerts), ([(["new", "old"], True)], []))
        self.assertTrue(kept[0][2])


class Refusals(unittest.TestCase):
    def settle(self, succeeded):
        saved, cleared = [], []
        with mock.patch.dict(rc._rate_limited, {"workday": rc.RATE_LIMIT_TRIP}, clear=True), \
             mock.patch.object(rc, "_succeeded", {"workday": 2} if succeeded else {}), \
             mock.patch.object(rc, "save_ats_cooloff", lambda conn, ats, level, minutes, alerted: saved.append((level, minutes))), \
             mock.patch.object(rc, "clear_ats_cooloff", lambda conn, ats: cleared.append(ats)):
            paused = rc.settle_cooloffs(None, {"workday": {"level": 3, "active": False, "alerted_hours": 1}}, [])
        return paused, saved, cleared

    def test_a_run_that_was_answered_is_not_followed_by_a_pause(self):
        paused, saved, cleared = self.settle(True)
        self.assertEqual((paused, saved, cleared), ({}, [], ["workday"]))

    def test_a_run_that_got_nothing_pauses_longer_each_time(self):
        paused, saved, _ = self.settle(False)
        self.assertEqual(saved, [(4, 360)])
        self.assertEqual(paused, {"workday": 360})


if __name__ == "__main__":
    unittest.main()
