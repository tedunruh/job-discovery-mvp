"""Board names read from crawled URLs (scripts/discover_boards.py). Offline."""
import unittest

import requests

from collectors import ashby
from scripts.discover_boards import SOURCES, _extract


def name_from(url, ats="ashby"):
    return _extract(ats, SOURCES[ats][1], url)


class BoardNames(unittest.TestCase):
    def test_a_name_with_a_space_is_kept(self):
        self.assertEqual(name_from("https://jobs.ashbyhq.com/Zero%20Homes/1234"), "Zero Homes")
        self.assertEqual(name_from("https://jobs.ashbyhq.com/A%20Long%20Company%20Name"), "A Long Company Name")

    def test_plain_names_still_work(self):
        for name in ("zerohomes", "reejig", "a", "linear.app", "some-co_2", "trailing-"):
            self.assertEqual(name_from(f"https://jobs.ashbyhq.com/{name}"), name)
        self.assertEqual(name_from("https://boards.greenhouse.io/figma/jobs/1", "greenhouse"), "figma")

    def test_spaces_at_the_ends_and_other_whitespace_are_dropped(self):
        for bad in ("%20Zero", "Zero%20", "%20", "Zero%09Homes", "Zero%0AHomes", "Zero%0A", "Zero%2FHomes"):
            self.assertIsNone(name_from(f"https://jobs.ashbyhq.com/{bad}"), bad)

    def test_the_length_limit_is_unchanged(self):
        self.assertEqual(name_from("https://jobs.ashbyhq.com/" + "a" * 63), "a" * 63)
        self.assertIsNone(name_from("https://jobs.ashbyhq.com/" + "a" * 64))

    def test_the_collector_can_ask_for_a_name_with_a_space(self):
        url = requests.Request("GET", ashby.BOARD_URL.format(org="Zero Homes")).prepare().url
        self.assertTrue(url.endswith("/job-board/Zero%20Homes"), url)

    def test_site_pages_are_still_not_boards(self):
        self.assertIsNone(name_from("https://jobs.ashbyhq.com/favicon.ico"))
