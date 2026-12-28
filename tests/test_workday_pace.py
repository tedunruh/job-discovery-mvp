import unittest
from unittest import mock

from collectors import http
from scheduler import run_collectors as rc

URL = "https://acme.wd1.myworkdayjobs.com/wday/cxs/acme/jobs/jobs"


class Clock:
    def __init__(self):
        self.now, self.slept = 1000.0, []

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


def answer(status):
    resp = mock.Mock(status_code=status, headers={})
    resp.raise_for_status.side_effect = None if status == 200 else http.requests.HTTPError(str(status))
    return resp


class Pace(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        http._next_slot.clear()
        self.addCleanup(http._next_slot.clear)
        for patch in (mock.patch.object(http.time, "monotonic", lambda: self.clock.now),
                      mock.patch.object(http.time, "sleep", self.clock.sleep)):
            patch.start()
            self.addCleanup(patch.stop)

    def ask(self, url, *statuses):
        with mock.patch.object(http.requests, "request", side_effect=[answer(s) for s in statuses]) as request:
            try:
                http.request_with_retries("POST", url)
            except http.requests.HTTPError:
                pass
        return request.call_count

    def test_workday_is_asked_one_request_every_three_seconds(self):
        self.ask(URL, 200)
        self.ask(URL, 200)
        self.ask(URL, 200)
        self.assertEqual(self.clock.slept, [3.0, 3.0])

    def test_a_refusal_waits_twenty_seconds_and_gets_four_tries(self):
        self.assertEqual(self.ask(URL, 429, 429, 429, 429), 4)
        self.assertEqual([s for s in self.clock.slept if s >= 20], [20.0, 20.0, 20.0])

    def test_other_sites_are_unchanged(self):
        other = "https://api.lever.co/v0/postings/acme"
        self.assertEqual(self.ask(other, 429, 429, 429), 3)
        self.assertEqual(self.clock.slept, [1.0, 2.0])


class PauseOnlyWhenRefusedInARow(unittest.TestCase):
    def setUp(self):
        for d in (rc._rate_limited, rc._succeeded):
            saved = dict(d)
            d.clear()
            self.addCleanup(lambda d=d, saved=saved: (d.clear(), d.update(saved)))

    def refuse(self, ats, times):
        error = http.requests.HTTPError("429")
        error.response = mock.Mock(status_code=429, headers={})
        for _ in range(times):
            rc._note_rate_limit(ats, error)

    def test_an_answer_starts_the_workday_count_again_but_not_the_others(self):
        for ats in ("workday", "lever"):
            self.refuse(ats, 4)
            rc._note_success(ats)
            self.refuse(ats, 1)
        self.assertEqual((rc._rate_limited["workday"], rc._rate_limited["lever"]), (1, 5))

    def test_once_tripped_it_stays_tripped(self):
        self.refuse("workday", rc.RATE_LIMIT_TRIP)
        rc._note_success("workday")
        self.assertEqual(rc._rate_limited["workday"], rc.RATE_LIMIT_TRIP)


if __name__ == "__main__":
    unittest.main()
