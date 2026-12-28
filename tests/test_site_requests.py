"""SC-100: requests and refusals counted per site, per run (no network or database)."""
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

import requests

from collectors import http
from scheduler import run_collectors as rc
from scripts import site_requests

GH = "https://boards-api.greenhouse.io/v1/boards/x/jobs"


def answer(status):
    resp = mock.Mock(status_code=status, headers={})
    resp.raise_for_status.side_effect = requests.HTTPError(response=resp) if status >= 400 else None
    return resp


def ask(statuses, url=GH, **kwargs):
    http.reset_counts()
    with mock.patch.object(http.requests, "request", side_effect=statuses), mock.patch.object(http.time, "sleep"):
        try:
            http.request_with_retries("GET", url, **kwargs)
        except requests.RequestException:
            pass
    return http.get_counts()


class Counting(unittest.TestCase):
    def test_a_refusal_that_works_on_the_next_try_is_counted(self):
        self.assertEqual(ask([answer(429), answer(200)])["greenhouse"],
                         {"requests": 2, "refused_429": 1, "refused_403": 0, "retries": 1})

    def test_three_403s_are_three_requests_two_retries(self):
        self.assertEqual(ask([answer(403)] * 3)["greenhouse"],
                         {"requests": 3, "refused_429": 0, "refused_403": 3, "retries": 2})

    def test_a_job_detail_request_stops_at_two_tries(self):
        self.assertEqual(ask([answer(429)] * 2, max_attempts=2)["greenhouse"]["requests"], 2)

    def test_timeouts_are_requests_and_not_refusals(self):
        row = ask([requests.Timeout()] * 3)["greenhouse"]
        self.assertEqual((row["requests"], row["refused_429"], row["refused_403"]), (3, 0, 0))

    def test_every_site_is_recognised_and_others_are_not_counted(self):
        for url, site in ((GH, "greenhouse"), ("https://api.lever.co/v0/postings/x", "lever"),
                          ("https://api.ashbyhq.com/posting-api/job-board/x", "ashby"),
                          ("https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/x/jobs", "workday"),
                          ("https://apply.workable.com/api/v1/widget/accounts/x", "workable"),
                          ("https://api.rippling.com/platform/api/ats/v1/board/x/jobs", "rippling"),
                          ("https://greenhouse.io.example.com/x", None), ("https://example.com", None)):
            self.assertEqual(http.site_of(url), site, url)

    def test_requests_at_once_lose_no_counts(self):
        http.reset_counts()
        with mock.patch.object(http.requests, "request", return_value=answer(200)):
            with ThreadPoolExecutor(max_workers=16) as pool:
                list(pool.map(lambda _: http.request_with_retries("GET", GH), range(200)))
        self.assertEqual(http.get_counts()["greenhouse"]["requests"], 200)

    def test_an_error_while_counting_does_not_stop_the_request(self):
        with mock.patch.object(http, "site_of", side_effect=RuntimeError), \
             mock.patch.object(http.requests, "request", return_value=answer(200)):
            self.assertEqual(http.request_with_retries("GET", GH).status_code, 200)


class Saving(unittest.TestCase):
    def test_every_site_gets_a_row_and_a_paused_one_says_so(self):
        http.reset_counts()
        rows = rc._run_request_rows({"workday"})
        self.assertEqual(sorted(rows), sorted(rc.COLLECTORS))
        self.assertEqual((rows["workday"]["paused"], rows["workday"]["requests"], rows["lever"]["paused"]), (True, 0, False))

    def test_a_missing_table_prints_a_line_and_the_run_carries_on(self):
        conn = mock.MagicMock()
        with mock.patch.object(rc, "save_run_requests", side_effect=RuntimeError("relation does not exist")), \
             mock.patch.object(rc, "ensure_conn", lambda c: c):
            self.assertIs(rc._save_request_counts(conn, 1, set()), conn)
        conn.rollback.assert_called_once()
        conn.commit.assert_not_called()


class Report(unittest.TestCase):
    def test_runs_with_no_counts_show(self):
        row = {"ats": "greenhouse", "runs": 3, "paused": 1, "partway": 1, "requests": 900, "refused_429": 7,
               "refused_403": 0, "retries": 7, "boards_asked": 880, "boards_skipped": 40}
        text = site_requests.table(4, 1, [row], 24)
        self.assertIn("4 collector run(s), 1 with no counts saved", text)
        self.assertIn("greenhouse", text)
        self.assertIn("900", text)


if __name__ == "__main__":
    unittest.main()
