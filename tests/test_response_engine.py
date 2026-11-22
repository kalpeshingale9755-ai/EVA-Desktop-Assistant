import threading
import time
import unittest

from eva.response.cleaner import clean_for_speech, humanize, strip_technical
import eva.response.cleaner as cleaner
from eva.response.engine import ResponseEngine
from eva.response.shortener import MORE_PROMPT, shorten_text, split_sentences


class CleanerTests(unittest.TestCase):
    def setUp(self):
        self._orig_sites = cleaner.SITE_BY_DOMAIN
        cleaner.SITE_BY_DOMAIN = {}

    def tearDown(self):
        cleaner.SITE_BY_DOMAIN = self._orig_sites

    def test_user_screenshot_error_is_not_read_out(self):
        msg = "I couldn't take the screenshot: [WinError 3] The system cannot find the path specified: 'Q:\\\\'"
        self.assertEqual(humanize(msg, "FAILED"), "I couldn't take the screenshot.")

    def test_other_technical_messages(self):
        self.assertEqual(humanize("I couldn't do that. boom", "FAILED"), "I couldn't do that. boom")   # friendly text stays
        self.assertEqual(humanize("provider busy (HTTP 503)", "FAILED"), "Sorry, that didn't work.")
        self.assertEqual(humanize("Traceback (most recent call last): File \"x.py\"", "FAILED"), "Sorry, that didn't work.")
        self.assertEqual(humanize("Opened Notepad. Error: HTTP 503", "SUCCESS"), "Opened Notepad.")
        self.assertEqual(humanize("Could not open the file: PermissionError: Permission denied", "FAILED"),
                         "Could not open the file.")
        self.assertEqual(humanize("KeyError: 'name'", "FAILED"), "Sorry, that didn't work.")
        self.assertEqual(humanize("Request timed out", "TIMEOUT"), "Request timed out")

    def test_friendly_text_is_untouched(self):
        for t in ("Opened Notepad.", "It's 11:29 PM.", "Do you want me to forget all 3 things? Say yes, forget everything.",
                  "मराठी गाने खोज रही हूँ।"):
            self.assertEqual(humanize(t), t)
        self.assertEqual(humanize("   "), "")

    def test_urls_and_paths(self):
        self.assertEqual(clean_for_speech("Opening https://www.youtube.com/results?search_query=a+b now"),
                         "Opening youtube.com now")
        self.assertEqual(clean_for_speech("Go to www.github.com/foo/bar please"), "Go to github.com please")
        self.assertEqual(clean_for_speech(r"Opened C:\Users\dell\Documents\trip plan.pptx"), "Opened trip plan.pptx")
        self.assertEqual(clean_for_speech(r"Saved in C:\Users\dell\EVA\screenshots"), "Saved in screenshots")
        self.assertNotIn("http", clean_for_speech("see https://example.org/a/b?c=d"))
        self.assertNotIn("\\", clean_for_speech(r"folder D:\one\two\three"))

    def test_known_sites_get_their_proper_name(self):
        import eva.response.cleaner as cleaner
        old = cleaner.SITE_BY_DOMAIN
        cleaner.SITE_BY_DOMAIN = {"youtube.com": "YouTube"}
        try:
            self.assertEqual(clean_for_speech("Opening https://www.youtube.com/results?q=a now"), "Opening YouTube now")
        finally:
            cleaner.SITE_BY_DOMAIN = old

    def test_markdown_symbols_emojis(self):
        text = "# Title\n**Bold** point\n- first item\n- second item\n1. numbered\n\U0001F600 done `code`"
        out = clean_for_speech(text)
        for bad in ("#", "**", "`", "\U0001F600", "- "):
            self.assertNotIn(bad, out)
        self.assertIn("first item", out)
        self.assertIn("second item", out)

    def test_numbers_and_symbols(self):
        self.assertEqual(clean_for_speech("Battery is at 80% and charging"), "Battery is at 80 percent and charging")
        self.assertEqual(clean_for_speech("It is 32\u00b0C outside"), "It is 32 degrees Celsius outside")
        self.assertEqual(clean_for_speech("Tom & Jerry"), "Tom and Jerry")
        self.assertEqual(clean_for_speech("A -> B"), "A to B")

    def test_whitespace_and_dots(self):
        self.assertEqual(clean_for_speech("  hello   world \n\n next  "), "hello world. next")
        self.assertEqual(clean_for_speech("Done. ."), "Done.")

    def test_strip_technical_keeps_good_sentences(self):
        self.assertEqual(strip_technical("First fine. Then WinError 5 happened. Last fine."), "First fine. Last fine.")


class ShortenerTests(unittest.TestCase):
    def test_short_text_is_unchanged(self):
        self.assertEqual(shorten_text("One. Two. Three."), ("One. Two. Three.", ""))

    def test_long_text_is_cut_to_three_sentences(self):
        text = "S1 is here. S2 is here. S3 is here. S4 is here. S5 is here."
        spoken, rest = shorten_text(text)
        self.assertEqual(spoken, "S1 is here. S2 is here. S3 is here.")
        self.assertEqual(rest, "S4 is here. S5 is here.")

    def test_character_limit(self):
        s = "word " * 20 + "end."
        text = " ".join([s] * 5)
        spoken, rest = shorten_text(text, max_sentences=5, max_chars=250)
        self.assertLessEqual(len(spoken), 250)
        self.assertTrue(rest)
        self.assertEqual(split_sentences(spoken + " " + rest), split_sentences(text))

    def test_one_huge_sentence(self):
        text = "x " * 400 + "end."
        spoken, rest = shorten_text(text, max_chars=100)
        self.assertLessEqual(len(spoken), 104)
        self.assertTrue(spoken.endswith("..."))
        self.assertTrue(rest)

    def test_hindi_danda_splits_sentences(self):
        self.assertEqual(len(split_sentences("पहला वाक्य। दूसरा वाक्य। तीसरा वाक्य।")), 3)

    def test_nothing_is_lost(self):
        text = " ".join(f"This is sentence number {n}." for n in range(12))
        spoken, rest = shorten_text(text)
        self.assertEqual((spoken + " " + rest).split(), text.split())


class FakeVoice:
    """The existing speak function. Records calls; can be made slow or made to fail."""
    def __init__(self, hold=False):
        self.spoken, self.active, self.max_active = [], 0, 0
        self.hold = threading.Event() if hold else None
        self._current_hold = self.hold
        self.started = threading.Event()
        self.stopped = 0
        self.fail = False
        self._lock = threading.Lock()

    def speak(self, text):
        with self._lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        self.started.set()
        try:
            if self.fail:
                raise RuntimeError("tts broke")
            if self.hold is not None:
                self._current_hold = self.hold
                self.hold.wait(5)
            elif self._current_hold is not None:
                self._current_hold.wait(0)
            self.spoken.append(text)
        finally:
            with self._lock:
                self.active -= 1

    def stop(self):
        self.stopped += 1
        if self.hold is not None:
            self.hold.set()
        if self._current_hold is not None:
            self._current_hold.set()


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.v = FakeVoice()
        self.e = ResponseEngine(self.v.speak, stop=self.v.stop, wait_timeout=3)

    def tearDown(self):
        self.e.close()

    def test_speaks_the_cleaned_text(self):
        r = self.e.say("Opened C:\\Users\\dell\\Resume.pdf", source="action")
        self.assertEqual(self.v.spoken, ["Opened Resume.pdf"])
        self.assertTrue(r.spoken)

    def test_technical_details_never_reach_the_voice(self):
        self.e.say("I couldn't take the screenshot: [WinError 3] The system cannot find the path", outcome="FAILED",
                   details="[WinError 3] Q:\\")
        self.assertEqual(self.v.spoken, ["I couldn't take the screenshot."])

    def test_empty_reply_says_nothing(self):
        r = self.e.say("   ")
        self.assertEqual((r.skipped, self.v.spoken), ("empty", []))

    def test_long_chat_answer_is_shortened_and_continues(self):
        text = " ".join(f"This is sentence number {n}." for n in range(1, 9))
        r = self.e.say(text, source="chat")
        self.assertTrue(r.shortened)
        self.assertTrue(self.v.spoken[0].endswith(MORE_PROMPT))
        self.assertIn("sentence number 3.", self.v.spoken[0])
        self.assertNotIn("sentence number 4.", self.v.spoken[0])
        res = self.e.handle_control("yes please")
        self.assertTrue(res["silent"])
        self.assertIn("sentence number 4.", self.v.spoken[1])
        self.assertIn("sentence number 6.", self.v.spoken[1])
        self.assertTrue(self.v.spoken[1].endswith(MORE_PROMPT))       # still more left
        self.e.handle_control("no thanks")
        self.assertIsNone(self.e.handle_control("yes"))               # nothing pending any more

    def test_actions_and_lists_are_not_shortened(self):
        text = " ".join(f"Item number {n}." for n in range(1, 9))
        self.e.say(text, source="action")
        self.assertEqual(self.v.spoken[0], text)

    def test_short_chat_answer_is_not_touched(self):
        self.e.say("The capital of France is Paris.", source="chat")
        self.assertEqual(self.v.spoken, ["The capital of France is Paris."])
        self.assertIsNone(self.e.handle_control("yes"))

    def test_a_new_reply_cancels_the_pending_continue(self):
        self.e.say(" ".join(f"Sentence {n} is here." for n in range(1, 9)), source="chat")
        self.e.say("Opened Notepad.", source="action")
        self.assertIsNone(self.e.handle_control("yes"))

    def test_two_threads_never_speak_at_the_same_time(self):
        v = FakeVoice()
        v.speak_orig = v.speak
        def slow(text):
            v.speak_orig(text)
            time.sleep(0.02)
        e = ResponseEngine(slow, wait_timeout=5)
        ts = [threading.Thread(target=lambda n=n: e.say(f"Reply number {n}.")) for n in range(6)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(v.max_active, 1)
        self.assertEqual(len(v.spoken), 6)
        e.close()

    def test_identical_reply_twice_is_skipped(self):
        self.e.say("Opened Spotify.")
        r = self.e.say("Opened Spotify.")
        self.assertEqual((r.skipped, self.v.spoken), ("duplicate", ["Opened Spotify."]))
        self.e.say("Opened Spotify.", interrupt=True)               # an explicit interrupt is never skipped
        self.assertEqual(len(self.v.spoken), 2)

    def test_speak_failure_does_not_crash(self):
        self.v.fail = True
        r = self.e.say("Hello there")
        self.assertFalse(r.spoken)
        self.v.fail = False
        self.assertTrue(self.e.say("Still alive").spoken)

    def test_speak_returning_false_counts_as_not_spoken(self):
        e = ResponseEngine(lambda t: False, wait_timeout=2)
        self.assertFalse(e.say("Hi there").spoken)
        e.close()

    def test_on_text_gets_the_spoken_text_and_errors_are_ignored(self):
        seen = []
        e = ResponseEngine(self.v.speak, on_text=lambda t, s: seen.append((t, s)), wait_timeout=2)
        e.say("Hello **world**", source="chat")
        self.assertEqual(seen, [("Hello world", "chat")])
        def bad(t, s): raise RuntimeError("ui gone")
        e2 = ResponseEngine(self.v.speak, on_text=bad, wait_timeout=2)
        self.assertTrue(e2.say("Still speaks").spoken)
        e.close(); e2.close()

    def test_wait_false_returns_at_once(self):
        v = FakeVoice(hold=True)
        e = ResponseEngine(v.speak, stop=v.stop, wait_timeout=5)
        start = time.time()
        r = e.say("A long reply is coming", wait=False)
        self.assertLess(time.time() - start, 0.5)
        self.assertFalse(r.spoken)
        v.started.wait(2)
        self.assertTrue(e.is_speaking)
        e.close()


class StopTests(unittest.TestCase):
    def test_stop_cuts_speech_and_clears_the_queue(self):
        v = FakeVoice(hold=True)
        e = ResponseEngine(v.speak, stop=v.stop, wait_timeout=5)
        out = {}
        t = threading.Thread(target=lambda: out.setdefault("r", e.say("First long reply")))
        t.start()
        v.started.wait(2)
        e.say("Second reply waits", wait=False)
        e.say("Third reply waits", wait=False)
        res = e.handle_control("Eva, stop!")
        t.join(3)
        self.assertEqual(res, {"outcome": "SUCCESS", "message": "", "capability": "response", "silent": True})
        self.assertFalse(t.is_alive())                       # the waiting say() was released
        time.sleep(0.1)
        self.assertEqual(v.stopped, 1)
        self.assertEqual(v.spoken, ["First long reply"])     # the two waiting replies were dropped
        e.close()

    def test_stop_word_is_ignored_when_she_is_silent(self):
        v = FakeVoice()
        e = ResponseEngine(v.speak, stop=v.stop, wait_timeout=2)
        self.assertIsNone(e.handle_control("stop"))          # not speaking: someone else may use "stop"
        e.say("Hello")
        self.assertIsNotNone(e.handle_control("stop"))       # right after she spoke: still counts
        e.close()

    def test_stop_without_a_stop_function_still_clears_the_queue(self):
        v = FakeVoice(hold=True)
        e = ResponseEngine(v.speak, wait_timeout=5)
        threading.Thread(target=lambda: e.say("Long reply")).start()
        v.started.wait(2)
        e.say("Queued one", wait=False)
        e.stop()
        v.hold.set()
        time.sleep(0.2)
        self.assertEqual(v.spoken, ["Long reply"])
        e.close()

    def test_interrupt_replaces_what_is_being_said(self):
        v = FakeVoice(hold=True)
        e = ResponseEngine(v.speak, stop=v.stop, wait_timeout=5)
        threading.Thread(target=lambda: e.say("Long chat reply", source="chat")).start()
        v.started.wait(2)
        v.hold = None                                       # the next speech is quick
        e.say("Need your answer now", interrupt=True)
        self.assertIn("Need your answer now", v.spoken)
        e.close()

    def test_other_words_are_not_controls(self):
        v = FakeVoice()
        e = ResponseEngine(v.speak, stop=v.stop, wait_timeout=2)
        e.say("Hello")
        for t in ("open notepad", "what time is it", "stop the music please now", ""):
            self.assertIsNone(e.handle_control(t), t)
        e.close()


if __name__ == "__main__":
    unittest.main()
