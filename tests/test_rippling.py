"""Offline tests for collectors/rippling.py (no network)."""
import unittest
from unittest import mock

from collectors import rippling
from dashboard.filters import work_type


def row(i, label, title="Designer"):
    return {"uuid": f"id-{i}", "name": title, "url": f"https://ats.rippling.com/acme/jobs/id-{i}",
            "department": {"label": "X"}, "workLocation": {"label": label, "id": label} if label else None}


def fetch(rows):
    with mock.patch.object(rippling, "request_with_retries", lambda *a, **k: mock.Mock(json=lambda: rows)):
        return rippling.fetch("acme")


class Fetch(unittest.TestCase):
    def test_one_request_for_the_whole_board(self):
        calls = []

        def fake(method, url, **kwargs):
            calls.append(url)
            return mock.Mock(json=lambda: [row(1, "Austin, TX")])

        with mock.patch.object(rippling, "request_with_retries", fake):
            rippling.fetch("acme")
        self.assertEqual(calls, ["https://api.rippling.com/platform/api/ats/v1/board/acme/jobs"])

    def test_a_job_listed_once_per_location_is_one_posting(self):
        out = fetch([row(1, "Seattle, WA"), row(1, "New York, NY"), row(1, "Seattle, WA"), row(2, "Austin, TX")])
        self.assertEqual([p["ats_posting_id"] for p in out], ["id-1", "id-2"])
        self.assertEqual(out[0]["location"], "New York, NY; Seattle, WA")

    def test_location_order_does_not_change_the_posting(self):
        self.assertEqual(fetch([row(1, "B, NY"), row(1, "A, CA")]), fetch([row(1, "A, CA"), row(1, "B, NY")]))

    def test_title_is_trimmed_and_the_id_and_link_are_kept(self):
        p = fetch([row(7, "Austin, TX", "  Senior Product Designer ")])[0]
        self.assertEqual((p["ats_posting_id"], p["title"], p["url"]),
                         ("id-7", "Senior Product Designer", "https://ats.rippling.com/acme/jobs/id-7"))

    def test_remote_and_hybrid_are_read_from_the_location_text(self):
        for label, kind in (("Remote (United States)", "remote"), ("US Remote", "remote"), ("Hybrid - Denver, CO", "hybrid")):
            p = fetch([row(1, label)])[0]
            self.assertEqual((p["remote_type"], p["keep_remote_type"]), (kind, False), label)

    def test_a_silent_location_keeps_the_stored_work_type(self):
        p = fetch([row(1, "Austin, TX")])[0]
        self.assertEqual((p["remote_type"], p["keep_remote_type"]), (None, True))

    def test_a_bare_state_still_counts_as_us(self):
        p = fetch([row(1, "FL"), row(1, "Remote")])[0]
        self.assertEqual(p["location"], "FL, United States; Remote")
        self.assertEqual(work_type(p["location"], p["remote_type"]), "remote")

    def test_no_location_and_an_empty_board(self):
        self.assertIsNone(fetch([row(1, None)])[0]["location"])
        self.assertEqual(fetch([]), [])

    def test_an_answer_that_is_not_a_list_is_a_failure(self):
        with self.assertRaises(ValueError):
            fetch({"error": "nope"})


if __name__ == "__main__":
    unittest.main()
