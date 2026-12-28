"""Ashby marks hybrid jobs isRemote too; Scout showed them as Remote (found on a benchmark role, Sprint 6)."""
import unittest

from collectors import ashby
from dashboard.filters import work_type


def kind(**job):
    posting = ashby._normalize({"id": "1", "title": "Product Designer", "location": "Denver (Hybrid)", **job})
    return work_type(posting["location"], posting["remote_type"])


class AshbyWorkType(unittest.TestCase):
    def test_hybrid_marked_remote_by_ashby_is_hybrid(self):
        self.assertEqual(kind(isRemote=True, workplaceType="Hybrid"), "hybrid")

    def test_remote(self):
        self.assertEqual(kind(location="United States", isRemote=True, workplaceType="Remote"), "remote")

    def test_on_site(self):
        self.assertEqual(kind(location="Denver, CO", isRemote=False, workplaceType="OnSite"), "onsite")

    def test_nothing_stated_falls_back_to_is_remote(self):
        self.assertEqual(kind(location="United States", isRemote=True, workplaceType=None), "remote")
        self.assertEqual(kind(location="Denver, CO", isRemote=None), "onsite")


if __name__ == "__main__":
    unittest.main()
