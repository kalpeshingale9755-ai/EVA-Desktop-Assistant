import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from eva.memory.habit_commands import HabitAssistant
from eva.memory.habits import HabitTracker, what_was_done, bucket_of, daytype_of

MON = datetime(2026, 11, 9, 19, 0, 0)       # Monday evening
APP = lambda name: {"kind": "FOUND", "query": name.lower(), "apps": [{"name": name}]}


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.clock = [MON]
        self.path = Path(self.d.name) / "eva_habits.json"
        self.t = self.new_tracker()

    def new_tracker(self):
        return HabitTracker(self.path, now=lambda: self.clock[0])

    def tearDown(self):
        self.d.cleanup()

    def use(self, cap, params, when=None, outcome="SUCCESS"):
        if when:
            self.clock[0] = when
        return self.t.observe(cap, params, outcome)

    def use_daily(self, cap, params, days, start=MON, hour=19):
        """Use something once a day for `days` days (Mon, Tue, ...)."""
        for n in range(days):
            self.use(cap, params, (start + timedelta(days=n)).replace(hour=hour))


class WhatWasDoneTests(unittest.TestCase):
    def test_apps_and_sites(self):
        self.assertEqual(what_was_done("open_app", APP("Spotify")), ("app", "Spotify"))
        self.assertEqual(what_was_done("open_app", {"query": "notepad"}), ("app", "Notepad"))
        self.assertEqual(what_was_done("site_search", {"site": "youtube", "query": "x"}), ("site", "YouTube"))
        self.assertEqual(what_was_done("open_url", {"url": "github.com"}), ("site", "GitHub"))
        self.assertEqual(what_was_done("open_url", {"url": "https://www.youtube.com/watch?v=abc"}), ("site", "YouTube"))
        self.assertEqual(what_was_done("open_url", {"url": "https://example.org/page"}), ("site", "example.org"))

    def test_not_learnable(self):
        self.assertIsNone(what_was_done("web_search", {"query": "my private search"}))
        self.assertIsNone(what_was_done("open_file", {"items": [{"display": "Resume.pdf"}]}))
        self.assertIsNone(what_was_done("site_search", {"site": "unknown-site"}))
        self.assertIsNone(what_was_done("open_url", {"url": "localhost"}))
        self.assertIsNone(what_was_done("open_app", {}))

    def test_time_helpers(self):
        self.assertEqual([bucket_of(MON.replace(hour=h)) for h in (6, 13, 19, 23, 2)],
                         ["morning", "afternoon", "evening", "night", "night"])
        self.assertEqual((daytype_of(MON), daytype_of(MON + timedelta(days=5))), ("weekday", "weekend"))


class TrackerTests(Base):
    def test_counts_only_successful_learnable_actions(self):
        self.assertTrue(self.use("open_app", APP("Spotify")))
        self.assertFalse(self.use("open_app", APP("Spotify"), outcome="FAILED"))
        self.assertFalse(self.use("tell_time", {}))
        self.assertFalse(self.use("web_search", {"query": "x"}))
        self.assertEqual(self.t.counters()["app:spotify"]["count"], 1)

    def test_same_thing_within_minutes_counts_once(self):
        self.use("open_app", APP("Spotify"))
        self.assertFalse(self.use("open_app", APP("Spotify"), MON + timedelta(minutes=5)))
        self.assertTrue(self.use("open_app", APP("Spotify"), MON + timedelta(minutes=11)))
        self.assertEqual(self.t.counters()["app:spotify"]["count"], 2)

    def test_open_url_and_site_search_are_one_habit(self):
        self.use("open_url", {"url": "youtube.com"})
        self.use("site_search", {"site": "youtube", "query": "songs"}, MON + timedelta(hours=1))
        self.assertEqual(self.t.counters()["site:youtube"]["count"], 2)

    def test_search_words_and_file_names_are_never_written(self):
        self.use("site_search", {"site": "youtube", "query": "my very secret search words"})
        self.use("open_file", {"items": [{"display": "tax return secret.pdf"}]})
        text = self.path.read_text(encoding="utf-8")
        self.assertNotIn("secret", text)
        self.assertNotIn("search words", text)

    def test_private_sites_are_not_learned(self):
        for url in ("mybank.com", "https://login.example.com", "paytm.com", "phonepe.com"):
            self.assertFalse(self.use("open_url", {"url": url}), url)
        self.assertEqual(self.t.counters(), {})

    def test_learning_off_counts_nothing(self):
        self.assertTrue(self.t.set_enabled(False))
        self.assertFalse(self.use("open_app", APP("Spotify")))
        self.assertEqual(self.t.counters(), {})
        self.assertFalse(self.new_tracker().enabled)               # remembered after restart
        self.t.set_enabled(True)
        self.assertTrue(self.use("open_app", APP("Spotify")))

    def test_habit_needs_five_uses_on_three_days(self):
        self.use_daily("open_app", APP("Spotify"), 4)
        self.assertEqual(self.t.habits(), [])                       # 4 uses
        for n in range(3):                                          # 5th, 6th, 7th use, later the same day
            self.use("open_app", APP("Spotify"), MON.replace(hour=19) + timedelta(days=3, hours=n + 1))
        self.assertEqual([h.name for h in self.t.habits()], ["Spotify"])

    def test_many_uses_on_two_days_is_not_a_habit(self):
        for n in range(6):
            self.use("open_app", APP("Spotify"), MON.replace(hour=8) + timedelta(hours=n))
        for n in range(6):
            self.use("open_app", APP("Spotify"), MON.replace(hour=8) + timedelta(days=1, hours=n))
        self.assertEqual(self.t.habits(), [])

    def test_habit_fades_after_30_days(self):
        self.use_daily("open_app", APP("Spotify"), 6)
        self.assertEqual(len(self.t.habits()), 1)
        self.clock[0] = MON + timedelta(days=5 + 31)
        self.assertEqual(self.t.habits(), [])
        self.assertIn("app:spotify", self.t.counters())            # still counted, just not a habit

    def test_old_counters_are_pruned(self):
        self.use("open_app", APP("Old App"))
        self.use("open_app", APP("New App"), MON + timedelta(days=100))
        self.assertEqual(list(self.t.counters()), ["app:new app"])

    def test_time_and_day_labels(self):
        self.use_daily("open_app", APP("Spotify"), 5, hour=19)              # Mon-Fri evenings
        self.assertEqual(self.t.habits()[0].sentence(), "You often open Spotify in the evening on weekdays")
        sat = MON + timedelta(days=5)
        for n in range(5):                                                   # VS Code: weekend, mixed times
            self.use("open_app", APP("VS Code"), (sat + timedelta(days=n * 7)).replace(hour=[7, 14, 19, 22, 9][n]))
        vs = [h for h in self.t.habits() if h.name == "VS Code"][0]
        self.assertEqual(vs.time_label(), "")
        self.assertEqual(vs.day_label(), "on weekends")
        self.assertEqual(vs.sentence(), "You often open VS Code on weekends")

    def test_site_sentence_says_visit(self):
        self.use_daily("open_url", {"url": "github.com"}, 5)
        self.assertTrue(self.t.habits()[0].sentence().startswith("You often visit GitHub"))

    def test_forget_wipes_data_and_needs_much_more_to_return(self):
        self.use_daily("open_app", APP("Spotify"), 6)
        self.assertTrue(self.t.forget("app:spotify"))
        c = self.t.counters()["app:spotify"]
        self.assertEqual((c["count"], c["days"], c["quiet"]), (0, [], True))
        self.use_daily("open_app", APP("Spotify"), 6, start=MON + timedelta(days=10))
        self.assertEqual(self.t.habits(), [])                       # 6 uses is no longer enough
        self.use_daily("open_app", APP("Spotify"), 6, start=MON + timedelta(days=20))
        self.assertEqual([h.name for h in self.t.habits()], ["Spotify"])   # 12 uses, 12 days: back
        self.assertFalse(self.t.forget("app:nothing"))

    def test_clear_everything(self):
        self.use("open_app", APP("Spotify"))
        self.use("open_app", APP("Chrome"))
        self.assertEqual(self.t.clear(), 2)
        self.assertEqual(self.t.counters(), {})

    def test_damaged_file_never_crashes(self):
        self.path.write_text("{oops", encoding="utf-8")
        self.assertEqual(self.t.habits(), [])
        self.assertTrue(any(".bad-" in p.name for p in self.path.parent.iterdir()))
        self.assertTrue(self.use("open_app", APP("Spotify")))

    def test_persists_between_runs(self):
        self.use_daily("open_app", APP("Spotify"), 6)
        self.assertEqual([h.name for h in self.new_tracker().habits()], ["Spotify"])


class CommandTests(Base):
    def setUp(self):
        super().setUp()
        self.c = [0.0]
        self.a = self.make()

    def make(self):
        return HabitAssistant(self.t, clock=lambda: self.c[0])

    def say(self, text):
        return self.a.handle(text)

    def learn(self):
        self.use_daily("open_app", APP("Spotify"), 6, hour=19)
        self.use_daily("open_app", APP("Chrome"), 6, hour=9)
        self.use_daily("open_url", {"url": "github.com"}, 5, hour=19)
        self.clock[0] = MON + timedelta(days=6)

    def test_not_a_habit_command(self):
        for t in ("open notepad", "what do you remember", "forget my college", "forget that",
                  "what time is it", "", "remember that I like tea"):
            self.assertIsNone(self.say(t), t)

    def test_list_when_nothing_learned(self):
        msg = self.say("what have you learned about me")["message"]
        self.assertIn("haven't learned any habits yet", msg)
        self.assertIn("different days", msg)

    def test_list_habits(self):
        self.learn()
        r = self.say("what have you learned about me?")
        self.assertEqual(r["outcome"], "SUCCESS")
        self.assertIn("You often open Spotify in the evening on weekdays, seen 6 times.", r["message"])
        self.assertIn("You often open Chrome in the morning", r["message"])
        self.assertIn("GitHub", r["message"])
        self.assertIn("seen", self.say("what are my habits")["message"])

    def test_list_phrases_the_way_speech_recognition_writes_them(self):
        self.use_daily("open_app", APP("Spotify"), 6)
        self.clock[0] = MON + timedelta(days=6)
        for phrase in ("what have you learnt about me", "what have you learned about me so far",
                       "What did you learn about me?", "have you learned anything about me",
                       "what have you noticed about me", "tell me what you've learnt about me",
                       "show me my habits", "what do you learn about me", "eva what have you learnt"):
            r = self.say(phrase)
            self.assertIsNotNone(r, phrase)
            self.assertIn("Spotify", r["message"], phrase)
        self.assertIn("forgot", self.say("forget what you learnt about Spotify")["message"])

    def test_similar_sentences_are_not_taken(self):
        for phrase in ("what have you learned from the news", "learn python for me",
                       "what is machine learning", "how do I learn guitar"):
            self.assertIsNone(self.say(phrase), phrase)

    def test_list_mentions_when_learning_is_off(self):
        self.learn()
        self.say("stop learning")
        self.assertIn("Learning is turned off", self.say("what have you learned")["message"])

    def test_usually_open_with_time_filters(self):
        self.learn()
        evening = self.say("what do I usually open in the evening")["message"]
        self.assertIn("Spotify", evening)
        self.assertIn("GitHub", evening)
        self.assertNotIn("Chrome", evening)
        self.assertTrue(evening.startswith("In the evening, you usually open or visit"))
        self.assertIn("Chrome", self.say("what do i usually open in the morning")["message"])
        self.assertIn("haven't noticed a habit at night", self.say("what do I usually open at night")["message"])
        wk = self.say("what apps do I usually open on weekdays")["message"]
        self.assertIn("Spotify", wk)
        allx = self.say("what do I usually open")["message"]
        self.assertTrue(allx.startswith("You usually open or visit"))

    def test_forget_by_name(self):
        self.learn()
        r = self.say("forget the habit of opening Spotify")
        self.assertEqual(r["outcome"], "SUCCESS")
        self.assertIn("forgot what I learned about Spotify", r["message"])
        self.assertNotIn("Spotify", [h.name for h in self.t.habits()])
        self.assertIn("haven't learned anything about Zoom", self.say("forget what you learned about Zoom")["message"])
        self.assertIn("forgot", self.say("forget that I usually open chrome")["message"])

    def test_forget_by_name_ambiguous(self):
        self.use("open_app", APP("Chrome"))
        self.use("open_app", APP("Chrome Canary"))
        r = self.say("forget the habit of opening chrome")
        self.assertEqual(r["outcome"], "FAILED")
        self.assertEqual(len(self.t.counters()), 2)

    def test_forget_that_works_only_right_after_she_spoke(self):
        self.use_daily("open_app", APP("Spotify"), 6)
        self.clock[0] = MON + timedelta(days=6)
        self.assertIsNone(self.say("forget that"))                           # no context: not ours
        self.say("what have you learned about me")
        self.assertIn("forgot", self.say("forget that")["message"])
        self.assertEqual(self.t.habits(), [])

    def test_forget_that_with_several_habits_asks_which(self):
        self.learn()
        self.say("what have you learned about me")
        r = self.say("forget that")
        self.assertEqual(r["outcome"], "FAILED")
        self.assertIn("Which habit", r["message"])
        self.assertEqual(len(self.t.habits()), 3)

    def test_forget_that_expires(self):
        self.use_daily("open_app", APP("Spotify"), 6)
        self.clock[0] = MON + timedelta(days=6)
        self.say("what have you learned about me")
        self.c[0] = 120.0
        self.assertIsNone(self.say("forget that"))
        self.assertEqual(len(self.t.habits()), 1)

    def test_forget_everything_needs_yes(self):
        self.learn()
        ask = self.say("forget everything you learned")
        self.assertEqual(ask["awaiting"], "confirm_clear_habits")
        self.assertEqual(len(self.t.counters()), 3)                          # nothing deleted yet
        self.assertIn("forgot everything", self.say("yes forget everything")["message"])
        self.assertEqual(self.t.counters(), {})

    def test_forget_everything_no_timeout_or_other_command(self):
        self.learn()
        self.say("clear my habits")
        self.assertIn("kept", self.say("no")["message"])
        self.say("clear my habits")
        self.c[0] = 100.0
        self.assertIsNone(self.say("yes"))
        self.c[0] = 0.0
        self.say("clear my habits")
        self.assertIsNone(self.say("what time is it"))
        self.assertIsNone(self.say("yes"))
        self.assertEqual(len(self.t.counters()), 3)

    def test_forget_everything_when_empty(self):
        self.assertIn("nothing to forget", self.say("forget all my habits")["message"])

    def test_stop_start_status_and_persistence(self):
        self.assertIn("Yes, I'm learning", self.say("are you learning")["message"])
        self.assertIn("stopped learning", self.say("stop learning")["message"])
        self.assertIn("turned off", self.say("are you learning my habits")["message"])
        self.assertFalse(self.use("open_app", APP("Spotify")))
        fresh = HabitAssistant(self.new_tracker(), clock=lambda: 0.0)
        self.assertIn("turned off", fresh.handle("is learning on")["message"])   # survives a restart
        self.assertIn("keep learning", self.say("start learning")["message"])
        self.assertTrue(self.use("open_app", APP("Spotify")))


if __name__ == "__main__":
    unittest.main()
