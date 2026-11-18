import unittest
from eva.capabilities.site_search import (
    parse_site_search, build_url, run_site_search,
)


class ParseTests(unittest.TestCase):
    def test_original_bug(self):
        self.assertEqual(parse_site_search("search marathi songs on youtube"),
                         ("youtube", "marathi songs"))

    def test_hinglish(self):
        self.assertEqual(parse_site_search("youtube pe arijit singh ke gaane dhundo"),
                         ("youtube", "arijit singh gaane"))

    def test_hindi_script(self):
        self.assertEqual(parse_site_search("यूट्यूब पर मराठी गाने खोजो"),
                         ("youtube", "मराठी गाने"))
        self.assertEqual(parse_site_search("यूट्यूब पर मराठी गाने सर्च करो"),
                         ("youtube", "मराठी गाने"))

    def test_play(self):
        self.assertEqual(parse_site_search("play kesariya on youtube"),
                         ("youtube", "kesariya"))

    def test_youtube_music_beats_youtube(self):
        self.assertEqual(parse_site_search("search lofi on youtube music"),
                         ("youtube_music", "lofi"))

    def test_maps_and_shopping(self):
        self.assertEqual(parse_site_search("search pizza near me on google maps")[0], "maps")
        self.assertEqual(parse_site_search("amazon par headphones search karo"),
                         ("amazon", "headphones"))

    def test_not_site_search(self):
        self.assertIsNone(parse_site_search("open youtube"))
        self.assertIsNone(parse_site_search("search marathi songs"))
        self.assertIsNone(parse_site_search("search on youtube"))
        self.assertIsNone(parse_site_search(""))
        self.assertIsNone(parse_site_search("what is the time"))


class UrlTests(unittest.TestCase):
    def test_youtube_url(self):
        self.assertEqual(build_url("youtube", "marathi songs"),
                         "https://www.youtube.com/results?search_query=marathi+songs")

    def test_query_is_encoded(self):
        url = build_url("youtube", "a&b=c")
        self.assertIn("a%26b%3Dc", url)

    def test_hindi_query_encoded(self):
        self.assertIn("%E0%A4%AE", build_url("youtube", "मराठी"))


class RunTests(unittest.TestCase):
    def test_success(self):
        seen = []
        r = run_site_search("youtube", "marathi songs", opener=lambda u: seen.append(u) or True)
        self.assertEqual(r["outcome"], "SUCCESS")
        self.assertIn("youtube.com/results", seen[0])

    def test_unknown_site_and_empty_query(self):
        self.assertEqual(run_site_search("nope", "x")["outcome"], "FAILED")
        self.assertEqual(run_site_search("youtube", "  ")["outcome"], "FAILED")

    def test_browser_failure(self):
        def boom(_): raise RuntimeError("no browser")
        self.assertEqual(run_site_search("youtube", "x", opener=boom)["outcome"], "FAILED")
        self.assertEqual(run_site_search("youtube", "x", opener=lambda u: False)["outcome"], "FAILED")


class CapabilityAndCoreTests(unittest.TestCase):
    def test_capability_match_and_execute(self):
        from eva.capabilities.site_search import SiteSearchCapability
        from eva.common.types import TaskOutcome
        from eva.understanding.request import RequestObject, InputSource, Mode

        opened = []
        cap = SiteSearchCapability(opener=lambda u: opened.append(u) or True)
        req = RequestObject(
            raw_text="search marathi songs on youtube",
            clean_text="search marathi songs on youtube",
            source=InputSource.VOICE,
            mode=Mode.COMMAND_MODE,
        )
        match_args = cap.match(req)
        self.assertEqual(match_args, {"site": "youtube", "query": "marathi songs"})
        res = cap.execute(match_args)
        self.assertEqual(res.outcome, TaskOutcome.SUCCESS)
        self.assertIn("Searching YouTube for marathi songs.", res.message)
        self.assertIn("youtube.com/results", opened[0])

    def test_core_fast_path(self):
        from eva.capabilities.site_search import SiteSearchCapability
        from eva.core.core import EvaCore
        from eva.core.registry import CapabilityRegistry
        from eva.common.types import TaskOutcome
        from eva.understanding.request import RequestObject, InputSource, Mode

        opened = []
        reg = CapabilityRegistry()
        reg.register(SiteSearchCapability(opener=lambda u: opened.append(u) or True))
        core = EvaCore(registry=reg, brain=None, planner=None)

        req = RequestObject(
            raw_text="youtube pe arijit singh ke gaane dhundo",
            clean_text="youtube pe arijit singh ke gaane dhundo",
            source=InputSource.VOICE,
            mode=Mode.COMMAND_MODE,
        )
        res = core.handle(req)
        self.assertEqual(res.outcome, TaskOutcome.SUCCESS)
        self.assertEqual(res.capability, "site_search")
        self.assertIn("Searching YouTube for arijit singh gaane.", res.reply)
        self.assertIn("youtube.com/results", opened[0])


if __name__ == "__main__":
    unittest.main()
