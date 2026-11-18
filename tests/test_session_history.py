import threading
import unittest

from eva.memory.session_history import (
    SessionHistory, with_note, HISTORY_NOTE, MAX_FIELD_CHARS,
)


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.c = Clock()
        self.h = SessionHistory(clock=self.c)

    def test_follow_up_example_messages(self):
        self.h.record("what is the capital of France", "The capital of France is Paris.", "CONVERSATION_MODE", "SUCCESS", "chat")
        self.assertEqual(self.h.messages(), [
            {"role": "user", "content": "what is the capital of France"},
            {"role": "assistant", "content": "The capital of France is Paris."},
        ])
        self.assertEqual(self.h.as_text(), "User: what is the capital of France\nEVA: The capital of France is Paris.")

    def test_oldest_first_and_turn_cap(self):
        for n in range(15):
            self.h.record(f"q{n}", f"a{n}")
        msgs = self.h.messages()
        self.assertEqual(len(msgs), 20)                     # 10 turns
        self.assertEqual(msgs[0]["content"], "q5")
        self.assertEqual(msgs[-1]["content"], "a14")
        self.assertEqual(self.h.last_stats[0], 10)

    def test_character_cap_keeps_newest_turns(self):
        h = SessionHistory(max_chars=100, clock=self.c)
        for n in range(6):
            h.record(f"question {n} " + "x" * 20, "answer " + "y" * 20)   # about 55 chars per turn
        msgs = h.messages()
        self.assertEqual(len(msgs), 2)                                      # only one turn fits in 100
        self.assertTrue(msgs[0]["content"].startswith("question 5"))

    def test_newest_turn_always_kept_even_if_long(self):
        h = SessionHistory(max_chars=50, clock=self.c)
        h.record("a" * 500, "b" * 500)
        msgs = h.messages()
        self.assertEqual(len(msgs), 2)
        self.assertLessEqual(len(msgs[0]["content"]), MAX_FIELD_CHARS)

    def test_private_turns_are_never_kept(self):
        self.assertFalse(self.h.record("my wifi password is hunter22", "Okay"))
        self.assertFalse(self.h.record("what is my number", "Your card number is 4111 1111 1111 1111"))
        self.assertFalse(self.h.record("my atm pin is 4444", "I won't save that"))
        self.assertEqual(len(self.h), 0)

    def test_misheard_and_empty_turns_are_not_kept(self):
        self.assertFalse(self.h.record("open notepad", "I'm not sure I heard that right.", reason="low_confidence"))
        self.assertFalse(self.h.record("x", "oops", reason="internal_error"))
        self.assertFalse(self.h.record("", "reply"))
        self.assertFalse(self.h.record("hello", "   "))
        self.assertEqual(self.h.messages(), [])

    def test_sleep_clears_everything(self):
        self.h.record("hello", "Hi there")
        self.h.end_session()
        self.assertEqual(self.h.messages(), [])
        self.h.record("again", "yes")
        self.h.start_session()
        self.assertEqual(len(self.h), 0)

    def test_idle_timeout_starts_a_new_session(self):
        self.h.record("hello", "Hi there")
        self.c.t = 14 * 60
        self.assertEqual(len(self.h.messages()), 2)
        self.c.t = 14 * 60 + 16 * 60                         # 16 idle minutes later
        self.assertEqual(self.h.messages(), [])
        self.h.record("new talk", "sure")
        self.assertEqual(len(self.h), 1)

    def test_long_text_is_cut(self):
        self.h.record("q", "word " * 200)
        self.assertLessEqual(len(self.h.messages()[1]["content"]), MAX_FIELD_CHARS)
        self.assertTrue(self.h.messages()[1]["content"].endswith("\u2026"))

    def test_with_note_added_once(self):
        once = with_note("You are EVA.")
        self.assertIn(HISTORY_NOTE, once)
        self.assertEqual(with_note(once), once)
        self.assertEqual(with_note(""), HISTORY_NOTE)
        self.assertIn("LATEST", HISTORY_NOTE)

    def test_threads_do_not_break_it(self):
        def work(k):
            for n in range(50):
                self.h.record(f"q{k}-{n}", f"a{k}-{n}")
                self.h.messages()
        ts = [threading.Thread(target=work, args=(k,)) for k in range(4)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertLessEqual(len(self.h), 10)
        self.assertEqual(len(self.h.messages()) % 2, 0)

    def test_roles_alternate(self):
        for n in range(4):
            self.h.record(f"q{n}", f"a{n}")
        roles = [m["role"] for m in self.h.messages()]
        self.assertEqual(roles, ["user", "assistant"] * 4)


if __name__ == "__main__":
    unittest.main()
