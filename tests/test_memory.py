import json
import tempfile
import unittest
from pathlib import Path

from eva.memory.long_term import MemoryStore, looks_sensitive, tokens
from eva.memory.memory_commands import MemoryAssistant
from eva.memory.short_term import ShortTermContext, extract_subject


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.path = Path(self.d.name) / "data" / "eva_memory.json"
        self.s = MemoryStore(self.path)

    def tearDown(self):
        self.d.cleanup()

    def test_add_is_verified_and_persists(self):
        r = self.s.add("my college starts at 9")
        self.assertEqual(r["status"], "saved")
        self.assertTrue(self.path.is_file())                       # folder created too
        self.assertEqual(MemoryStore(self.path).list_all()[0]["text"], "my college starts at 9")

    def test_duplicate_empty_and_full(self):
        self.s.add("a fact here")
        self.assertEqual(self.s.add("A FACT HERE")["status"], "duplicate")
        self.assertEqual(self.s.add("  .. ")["status"], "empty")
        import eva.memory.long_term as lt
        old, lt.MAX_FACTS = lt.MAX_FACTS, 1
        try:
            self.assertEqual(self.s.add("another fact")["status"], "full")
        finally:
            lt.MAX_FACTS = old

    def test_sensitive_is_refused_and_not_saved(self):
        for bad in ("my wifi password is abc123", "my card number is 4111 1111 1111 1111",
                    "atm pin is 4321", "otp is 556677", "मेरा पासवर्ड है xyz"):
            self.assertEqual(self.s.add(bad)["status"], "refused", bad)
        self.assertEqual(self.s.count(), 0)
        self.assertFalse(looks_sensitive("my pin code is 462001"))   # postal code is fine
        self.assertFalse(looks_sensitive("my phone number is 9876543210"))

    def test_damaged_file_is_moved_aside(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text("{not json", encoding="utf-8")
        self.assertEqual(self.s.list_all(), [])
        self.assertTrue(any(".bad-" in p.name for p in self.path.parent.iterdir()))
        self.assertEqual(self.s.add("works again")["status"], "saved")

    def test_find_remove_clear(self):
        self.s.add("my college starts at 9")
        self.s.add("my sister likes chess")
        found = self.s.find("college timing")
        self.assertEqual(found[0][1]["text"], "my college starts at 9")
        self.assertEqual(self.s.find("pizza"), [])
        self.assertTrue(self.s.remove(found[0][1]["id"]))
        self.assertEqual(self.s.count(), 1)
        self.assertEqual(self.s.clear(), 1)
        self.assertEqual(self.s.count(), 0)

    def test_tokens_ignore_filler(self):
        self.assertEqual(tokens("what did I tell you about the colleges"), {"college"})


class AssistantTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.t = [0.0]
        self.a = MemoryAssistant(MemoryStore(Path(self.d.name) / "m.json"), clock=lambda: self.t[0])

    def tearDown(self):
        self.d.cleanup()

    def say(self, text):
        return self.a.handle(text)

    def test_not_a_memory_command(self):
        for t in ("open notepad", "what time is it", "search marathi songs on youtube", ""):
            self.assertIsNone(self.say(t), t)

    def test_remember_and_recall(self):
        r = self.say("EVA, remember that my college starts at 9")
        self.assertEqual(r["outcome"], "SUCCESS")
        self.assertIn("remember", r["message"])
        q = self.say("what did I tell you about my college")
        self.assertIn("my college starts at 9", q["message"])
        self.assertIn("my college starts at 9", self.say("what do you remember")["message"])
        self.assertIn("my college", self.say("do you remember my college?")["message"])

    def test_hinglish_and_hindi(self):
        self.assertEqual(self.say("yaad rakho ki meri exam 5 tarikh ko hai")["outcome"], "SUCCESS")
        self.assertEqual(self.say("mera dost Rohan hai yaad rakhna")["outcome"], "SUCCESS")
        self.assertEqual(self.say("याद रखो कि मेरी क्लास सुबह नौ बजे है")["outcome"], "SUCCESS")
        self.assertIn("exam", self.say("exam ke baare mein kya bataya tha")["message"])
        self.assertIn("क्लास", self.say("क्लास के बारे में क्या बताया था")["message"])
        self.assertIn("3", self.say("tumhe kya yaad hai")["message"])

    def test_nothing_known_is_honest_success(self):
        self.assertEqual(self.say("what do you remember")["message"], "I don't remember anything yet.")
        r = self.say("what did I tell you about pizza")
        self.assertEqual(r["outcome"], "SUCCESS")
        self.assertIn("don't have anything", r["message"])

    def test_refuses_password(self):
        r = self.say("remember that my email password is hunter2")
        self.assertEqual(r["outcome"], "FAILED")
        self.assertTrue(r["clear_answer"])
        self.assertEqual(self.a.store.count(), 0)

    def test_forget_one_thing(self):
        self.say("remember that my college starts at 9")
        self.say("remember that my sister likes chess")
        self.assertIn("forgot", self.say("forget my college")["message"])
        self.assertEqual(self.a.store.count(), 1)
        self.assertIn("don't have", self.say("forget pizza")["message"])

    def test_forget_unclear_asks_for_more(self):
        self.say("remember that chess club meets on friday")
        self.say("remember that chess set is in the cupboard")
        r = self.say("forget chess")
        self.assertEqual(r["outcome"], "FAILED")
        self.assertEqual(self.a.store.count(), 2)

    def test_forget_everything_needs_confirmation(self):
        self.say("remember that fact one is here")
        self.say("remember that fact two is there")
        ask = self.say("forget everything")
        self.assertEqual(ask.get("awaiting"), "confirm_clear")
        self.assertEqual(self.a.store.count(), 2)              # nothing deleted yet
        done = self.say("yes forget everything")
        self.assertIn("forgot everything", done["message"])
        self.assertEqual(self.a.store.count(), 0)

    def test_confirmation_expires_or_is_cancelled(self):
        self.say("remember that fact one is here")
        self.say("forget everything")
        self.t[0] = 100.0                                       # too late
        self.assertIsNone(self.say("yes"))
        self.assertEqual(self.a.store.count(), 1)
        self.say("forget everything")
        self.assertIn("kept", self.say("no")["message"])
        self.assertIsNone(self.say("yes"))                      # old question is gone
        self.assertEqual(self.a.store.count(), 1)

    def test_other_command_cancels_pending_clear(self):
        self.say("remember that fact one is here")
        self.say("forget everything")
        self.assertIsNone(self.say("what time is it"))
        self.assertIsNone(self.say("yes"))
        self.assertEqual(self.a.store.count(), 1)

    def test_context_for_prompt(self):
        self.say("remember that my college starts at 9")
        self.assertIn("my college starts at 9", self.a.context_for("when should I leave for college"))
        self.assertEqual(self.a.context_for("tell me a joke"), "")


class ShortTermTests(unittest.TestCase):
    def setUp(self):
        self.t = [0.0]
        self.c = ShortTermContext(clock=lambda: self.t[0])

    def test_again_repeats_last_successful_command(self):
        self.c.record("open spotify", "open_app", {"query": "spotify"}, "SUCCESS")
        self.assertEqual(self.c.rewrite("do that again"), "open spotify")
        self.assertEqual(self.c.rewrite("EVA dobara karo"), "open spotify")
        self.assertEqual(self.c.rewrite("फिर से"), "open spotify")

    def test_close_it(self):
        self.c.record("open notepad", "open_app",
                      {"kind": "FOUND", "query": "notepad", "apps": [{"name": "Notepad"}]}, "SUCCESS")
        self.assertEqual(self.c.rewrite("close it"), "close notepad")
        self.assertEqual(self.c.rewrite("isse band karo"), "close notepad")

    def test_close_it_only_after_open_app(self):
        self.c.record("search python", "web_search", {"query": "python"}, "SUCCESS")
        self.assertIsNone(self.c.rewrite("close it"))

    def test_failed_and_unsafe_are_not_repeated(self):
        self.c.record("open spotify", "open_app", {"query": "spotify"}, "FAILED")
        self.assertIsNone(self.c.rewrite("again"))
        self.c.record("close notepad", "close_app", {"query": "notepad"}, "SUCCESS")
        self.assertIsNone(self.c.rewrite("again"))              # close_app is never repeated

    def test_stale_and_nothing_yet(self):
        self.assertIsNone(self.c.rewrite("again"))
        self.c.record("what time is it", "tell_time", {}, "SUCCESS")
        self.t[0] = 601
        self.assertIsNone(self.c.rewrite("again"))

    def test_normal_commands_are_untouched(self):
        self.c.record("open spotify", "open_app", {"query": "spotify"}, "SUCCESS")
        for t in ("open notepad", "again and again but louder", "close notepad"):
            self.assertIsNone(self.c.rewrite(t), t)

    def test_extract_subject(self):
        self.assertEqual(extract_subject("open_file", {"items": [{"display": "Resume.pdf"}]}), "Resume.pdf")
        self.assertIsNone(extract_subject("tell_time", {}))


if __name__ == "__main__":
    unittest.main()
