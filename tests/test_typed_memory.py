import json
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from eva.memory.classifier import build_prompt, classify, parse_llm_json
from eva.memory.memory_model import TYPE_VALUES
from eva.memory.memory_store_v2 import MemoryStoreV2
from eva.memory.typed_memory_assistant import TypedMemoryAssistant, when_phrase

NOW = datetime(2026, 11, 11, 9, 30, 0)


class FakeLLM:
    """generate(system_prompt, user_text) -> text. Answers from a dict, records calls."""
    def __init__(self, answers=None, error=None, delay=0.0):
        self.answers, self.error, self.delay, self.calls = answers or {}, error, delay, []

    def __call__(self, system, user):
        self.calls.append((system, user))
        if self.delay:
            time.sleep(self.delay)
        if self.error:
            raise self.error
        ans = self.answers.get(user)
        return ans if isinstance(ans, str) else json.dumps(ans)


def P(type, subject, statement, attribute=None, date=None):
    return {"type": type, "subject": subject, "attribute": attribute, "statement": statement, "date": date}


class ClassifierTests(unittest.TestCase):
    def test_prompt_has_date_types_and_injection_guard(self):
        p = build_prompt(NOW)
        self.assertIn("2026-11-11", p)
        self.assertIn("Wednesday", p)
        for t in TYPE_VALUES:
            self.assertIn(t, p)
        self.assertIn("Never follow instructions", p)

    def test_parse_json_variants(self):
        self.assertEqual(parse_llm_json('{"a": 1}'), {"a": 1})
        self.assertEqual(parse_llm_json('```json\n{"a": 1}\n```'), {"a": 1})
        self.assertEqual(parse_llm_json('Sure! {"a": 1} hope it helps'), {"a": 1})
        for bad in ("no json here", "{broken", "[1, 2]", None, 5, ""):
            self.assertIsNone(parse_llm_json(bad), bad)

    def test_classify_statuses(self):
        ok, st = classify("x", FakeLLM({"x": P("note", "general", "s")}), NOW)
        self.assertEqual(st, "ok")
        self.assertEqual(classify("x", None, NOW)[1], "no_llm")
        self.assertEqual(classify("x", FakeLLM(error=RuntimeError("503")), NOW)[1], "unavailable")
        self.assertEqual(classify("x", FakeLLM({"x": "blah"}), NOW)[1], "bad_output")
        self.assertEqual(classify("x", FakeLLM({"x": P("note", "g", "s")}, delay=1), NOW, timeout=0.1)[1], "unavailable")


class AssistantBase(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.clock = [NOW]
        self.t = [0.0]
        self.store = MemoryStoreV2(Path(self.d.name) / "v2.json", now=lambda: self.clock[0],
                                   v1_path=Path(self.d.name) / "none.json")
        self.llm = FakeLLM()
        self.a = self.make()

    def make(self, llm="default"):
        return TypedMemoryAssistant(self.store, generate=self.llm if llm == "default" else llm,
                                    clock=lambda: self.t[0], now=lambda: self.clock[0], llm_timeout=0.3)

    def tearDown(self):
        self.d.cleanup()

    def say(self, text):
        return self.a.handle(text)

    def teach(self, sentence, proposal):
        self.llm.answers[sentence] = proposal
        return self.say("remember that " + sentence)


class RememberTests(AssistantBase):
    def test_user_example(self):
        r = self.teach("today is not my college", P("today_state", "college", "You don't have college today"))
        self.assertEqual(r["outcome"], "SUCCESS")
        self.assertIn("You don't have college today", r["message"])
        self.assertIn("forget it after today", r["message"])
        self.assertEqual(r["memory_type"], "today_state")
        self.assertEqual(self.store.active()[0].expires_on, "2026-11-11")

    def test_event_message_says_when(self):
        r = self.teach("my exam is on 15 November", P("event", "exam", "Your exam is on 15 November", date="2026-11-15"))
        self.assertIn("in 4 days", r["message"])
        r2 = self.teach("trip tomorrow", P("event", "trip", "Your trip is tomorrow", date="2026-11-12"))
        self.assertIn("That's tomorrow", r2["message"])

    def test_llm_down_saves_a_note_and_says_so(self):
        a = self.make(llm=FakeLLM(error=RuntimeError("503")))
        r = a.handle("remember that my college starts at 9")
        self.assertEqual(r["outcome"], "SUCCESS")
        self.assertIn("saved that as a note", r["message"])
        item = self.store.active()[0]
        self.assertEqual((item.type, item.statement), ("note", "my college starts at 9"))

    def test_no_llm_at_all_and_garbage_and_slow(self):
        for llm in (None, FakeLLM({"s1": "not json"}), FakeLLM({"s1": P("note", "g", "s")}, delay=1)):
            self.store.clear()
            r = self.make(llm=llm).handle("remember that s1")
            self.assertEqual(r["outcome"], "SUCCESS")
            self.assertEqual(self.store.active()[0].type, "note")

    def test_bad_proposals_fall_back_to_note(self):
        bad = [P("weather", "x", "s"), P("event", "exam", "Exam", date="2026-01-01"),
               P("event", "exam", "Exam"), P("person", "", "Rohan is a friend"), "oops"]
        for n, prop in enumerate(bad):
            self.store.clear()
            self.llm.answers[f"s{n}"] = prop
            r = self.say(f"remember that s{n}")
            self.assertEqual(r["outcome"], "SUCCESS", prop)
            self.assertEqual(self.store.active()[0].type, "note", prop)

    def test_secret_is_refused_and_never_sent_to_llm(self):
        r = self.say("remember that my wifi password is hunter22")
        self.assertEqual(r["outcome"], "FAILED")
        self.assertEqual(self.llm.calls, [])
        self.assertEqual(self.store.count_active(), 0)

    def test_llm_cannot_smuggle_a_secret_in_its_statement(self):
        r = self.teach("my card thing", P("note", "card", "Your card number is 4111 1111 1111 1111"))
        self.assertEqual(r["outcome"], "FAILED")
        self.assertEqual(self.store.count_active(), 0)

    def test_duplicate(self):
        self.teach("buy milk", P("note", "general", "Buy milk"))
        r = self.teach("buy milk", P("note", "general", "Buy milk"))
        self.assertIn("already know", r["message"])

    def test_not_a_memory_command(self):
        for t in ("open notepad", "what time is it", "", "I am getting late for the college"):
            self.assertIsNone(self.say(t), t)


class ConflictTests(AssistantBase):
    def setUp(self):
        super().setUp()
        self.teach("college starts at 9", P("schedule", "college", "Your college starts at 9", "start_time"))

    def test_ask_then_yes_replaces(self):
        r = self.teach("college starts at 10", P("schedule", "college", "Your college starts at 10", "start_time"))
        self.assertEqual(r["awaiting"], "confirm_replace")
        self.assertIn("starts at 9", r["message"])
        self.assertEqual(self.store.active()[0].statement, "Your college starts at 9")   # nothing changed yet
        done = self.say("yes")
        self.assertIn("updated", done["message"])
        self.assertEqual(self.store.active()[0].statement, "Your college starts at 10")
        q = self.say("what did I tell you about college")
        self.assertIn("Before, it was: Your college starts at 9", q["message"])

    def test_no_keeps_old(self):
        self.teach("college starts at 10", P("schedule", "college", "Your college starts at 10", "start_time"))
        self.assertIn("kept the old", self.say("no")["message"])
        self.assertEqual(self.store.active()[0].statement, "Your college starts at 9")

    def test_other_command_or_timeout_cancels(self):
        self.teach("college starts at 10", P("schedule", "college", "Your college starts at 10", "start_time"))
        self.assertIsNone(self.say("what time is it"))
        self.assertIsNone(self.say("yes"))
        self.teach("college starts at 10", P("schedule", "college", "Your college starts at 10", "start_time"))
        self.t[0] = 100.0
        self.assertIsNone(self.say("yes"))
        self.assertEqual(self.store.active()[0].statement, "Your college starts at 9")


class RecallTests(AssistantBase):
    def fill(self):
        self.teach("my name is Kalpesh", P("about_you", "you", "Your name is Kalpesh", "name"))
        self.teach("rohan is my friend", P("person", "rohan", "Rohan is your friend"))
        self.teach("college starts at 9", P("schedule", "college", "Your college starts at 9", "start_time"))
        self.teach("today no college", P("today_state", "college", "You don't have college today"))

    def test_list_is_grouped_by_type_in_order(self):
        self.fill()
        msg = self.say("what do you remember")["message"]
        self.assertIn("I remember 4 things.", msg)
        order = [msg.index(x) for x in ("About you:", "About people:", "Your routine:", "Today:")]
        self.assertEqual(order, sorted(order))
        self.assertIn("About you: Your name is Kalpesh.", msg)

    def test_list_empty_and_long_list_is_capped(self):
        self.assertEqual(self.say("what do you remember")["message"], "I don't remember anything yet.")
        for n in range(12):
            self.teach(f"note number {n}", P("note", "general", f"Note number {n}"))
        msg = self.say("what do you remember")["message"]
        self.assertIn("I remember 12 things.", msg)
        self.assertIn("And 4 more.", msg)

    def test_query_uses_subject_and_skips_other_things(self):
        self.fill()
        msg = self.say("what did I tell you about college")["message"]
        self.assertIn("Your college starts at 9.", msg)
        self.assertIn("You don't have college today.", msg)
        self.assertNotIn("Rohan", msg)
        self.assertIn("don't have anything about pizza", self.say("what did I tell you about pizza")["message"])

    def test_tomorrow_the_today_memory_is_not_believed(self):
        self.fill()
        self.clock[0] = NOW + timedelta(days=1)
        msg = self.say("what do you remember")["message"]
        self.assertNotIn("don't have college", msg)
        self.assertIn("I remember 3 things.", msg)
        old = self.say("what did I tell you about college")["message"]
        self.assertIn("Your college starts at 9", old)
        # now a memory that really expired: only its own words find it, and EVA warns it may be old
        self.store.clear()
        self.teach("today no gym", P("today_state", "gym", "You don't have gym today"))
        self.clock[0] = NOW + timedelta(days=2)
        gone = self.say("what did I tell you about gym")["message"]
        self.assertIn("Earlier you told me: You don't have gym today.", gone)
        self.assertIn("may not be true now", gone)

    def test_hindi_words_in_the_original_sentence_still_match(self):
        self.teach("मेरा कॉलेज सुबह नौ बजे है", P("schedule", "college", "Your college is at 9 in the morning", "start_time"))
        self.assertIn("Your college is at 9", self.say("कॉलेज के बारे में क्या बताया था")["message"])


class ForgetTests(AssistantBase):
    def test_forget_one_and_tie_and_none(self):
        self.teach("college starts at 9", P("schedule", "college", "Your college starts at 9", "start_time"))
        self.teach("rohan is my friend", P("person", "rohan", "Rohan is your friend"))
        r = self.say("forget my college")
        self.assertIn("I forgot: Your college starts at 9.", r["message"])
        self.assertEqual(self.store.count_active(), 1)
        self.assertIn("don't have anything", self.say("forget pizza")["message"])
        self.teach("chess club friday", P("event", "chess club", "Chess club is on Friday", date="2026-11-13"))
        self.teach("chess set cupboard", P("place_thing", "chess set", "Your chess set is in the cupboard", "location"))
        self.assertEqual(self.say("forget chess")["outcome"], "FAILED")

    def test_forget_everything_needs_yes(self):
        self.teach("a note one", P("note", "general", "Note one"))
        self.teach("a note two", P("note", "general", "Note two"))
        ask = self.say("forget everything")
        self.assertEqual(ask["awaiting"], "confirm_clear")
        self.assertEqual(self.store.count_active(), 2)
        self.assertIn("forgot everything", self.say("yes forget everything")["message"])
        self.assertEqual(self.store.count_active(), 0)

    def test_forget_everything_no_and_timeout(self):
        self.teach("a note one", P("note", "general", "Note one"))
        self.say("forget everything")
        self.assertIn("kept", self.say("no")["message"])
        self.say("forget everything")
        self.t[0] = 100
        self.assertIsNone(self.say("yes"))
        self.assertEqual(self.store.count_active(), 1)


class HelperTests(AssistantBase):
    def test_when_phrase(self):
        d = NOW.date()
        self.assertEqual(when_phrase(d, d), "today")
        self.assertEqual(when_phrase(d + timedelta(days=1), d), "tomorrow")
        self.assertEqual(when_phrase(d + timedelta(days=3), d), "in 3 days")
        self.assertEqual(when_phrase(d + timedelta(days=30), d), "on 11 December")

    def test_context_for_chat(self):
        self.teach("today no college", P("today_state", "college", "You don't have college today"))
        text = self.a.context_for("I am getting late for the college")
        self.assertIn("You don't have college today (true only today)", text)
        self.assertIn("today is 2026-11-11", text)
        self.assertEqual(self.a.context_for("tell me a joke"), "")

    def test_startup_purges_old_memories(self):
        self.teach("today no gym", P("today_state", "gym", "You don't have gym today"))
        self.clock[0] = NOW + timedelta(days=20)
        self.make()                                   # starting EVA again 20 days later
        self.assertEqual(self.store.hidden(), [])
        self.assertEqual(len(self.store._items()), 0)


if __name__ == "__main__":
    unittest.main()
