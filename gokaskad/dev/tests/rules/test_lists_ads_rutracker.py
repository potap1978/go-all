"""q24 hotfix: prevent false ad-blocking of rutracker.org when torrent blocking is OFF."""

import unittest

from kaskad.rules import lists


class RutrackerAdBlockExclusionTest(unittest.TestCase):
    def _cats(self):
        return {
            "category-ads": {
                "domains": [
                    "doubleclick.net",
                    "rutracker.org",
                    "www.rutracker.org",
                    "static.rutracker.org",
                    "forum.rutracker.org",
                    "notrutracker.org",
                ]
            },
            "win-spy": {
                "domains": [
                    "vortex.data.microsoft.com",
                    "dl.rutracker.org",
                ]
            },
            "torrent": {
                "domains": [
                    "rutracker.org",
                    "rutor.info",
                ]
            },
            "category-ru": {
                "domains": [
                    "yandex.ru",
                ]
            },
        }

    def test_ads_on_torrent_off_excludes_rutracker(self):
        g = lists.groups(self._cats(), block_ads=True, block_torrent=False)
        for dom in ("rutracker.org", "www.rutracker.org", "static.rutracker.org",
                    "forum.rutracker.org", "dl.rutracker.org"):
            self.assertNotIn(dom, g["block"], dom)
        self.assertIn("doubleclick.net", g["block"])
        self.assertIn("vortex.data.microsoft.com", g["block"])
        self.assertIn("notrutracker.org", g["block"])

    def test_ads_on_torrent_on_blocks_rutracker(self):
        g = lists.groups(self._cats(), block_ads=True, block_torrent=True)
        self.assertIn("rutracker.org", g["block"])
        self.assertIn("rutor.info", g["block"])
        self.assertIn("doubleclick.net", g["block"])

    def test_ads_on_torrent_on_via_extra_blocks_rutracker(self):
        cats = self._cats()
        del cats["torrent"]
        g = lists.groups(cats, block_ads=True, block_torrent=True, torrent_extra=("rutracker.org",))
        self.assertIn("rutracker.org", g["block"])

    def test_ads_off_torrent_off_empty_block(self):
        g = lists.groups(self._cats(), block_ads=False, block_torrent=False)
        self.assertEqual(g["block"], [])

    def test_uppercase_and_trailing_dot_still_excluded_from_ads(self):
        cats = {
            "category-ads": {"domains": ["RuTracker.org.", "WWW.RUTRACKER.ORG", "ads.example.com"]},
        }
        g = lists.groups(cats, block_ads=True, block_torrent=False)
        self.assertEqual(g["block"], ["ads.example.com"])


if __name__ == "__main__":
    unittest.main()
