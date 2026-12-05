"""Stage 12a tests. No microphone and no internet needed.

Run from the EVA folder:   python -m unittest tests.test_stage12a_modes -v
"""
import threading
import time
import unittest

from eva.modes import (
    Action, ContinuousListener, Mode, ModeManager, ModeSettings, Verdict, WakeGate,
)


class FakeClock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def advance(self, s):
        self.t += s


def make():
    clock = FakeClock()
    return ModeManager(clock=clock), clock


class WakeGateTests(unittest.TestCase):
    def setUp(self):
        self.g = WakeGate()

    def test_no_wake_word(self):
        self.assertEqual(self.g.analyze("open chrome please").verdict, Verdict.NONE)

    def test_name_only(self):
        for t in ("EVA", "Eva.", "hey EVA", "ok eva?", "ईवा"):
            self.assertEqual(self.g.analyze(t).verdict, Verdict.CALLED, t)

    def test_command_after_name(self):
        r = self.g.analyze("EVA, open Chrome")
        self.assertEqual(r.verdict, Verdict.COMMAND)
        self.assertEqual(r.command_text, "open Chrome")

    def test_filler_then_name(self):
        r = self.g.analyze("hey eva what is the time")
        self.assertEqual((r.verdict, r.command_text), (Verdict.COMMAND, "what is the time"))

    def test_name_at_end(self):
        r = self.g.analyze("open notepad EVA")
        self.assertEqual((r.verdict, r.command_text), (Verdict.COMMAND, "open notepad"))

    def test_statement_about_eva_is_ambiguous(self):
        for t in ("EVA is going well", "I love EVA", "this project is called EVA",
                  "I think eva was great today"):
            self.assertEqual(self.g.analyze(t).verdict, Verdict.AMBIGUOUS, t)

    def test_question_with_is_is_still_a_command(self):
        self.assertEqual(self.g.analyze("EVA is it raining today").verdict, Verdict.COMMAND)

    def test_hindi_spelling(self):
        r = self.g.analyze("ईवा नोटपैड खोलो")
        self.assertEqual((r.verdict, r.command_text), (Verdict.COMMAND, "नोटपैड खोलो"))

    def test_real_words_do_not_wake(self):
        self.assertEqual(self.g.analyze("on christmas eve we ate cake").verdict, Verdict.NONE)


class CommandModeTests(unittest.TestCase):
    def test_ignores_without_wake_word(self):
        m, _ = make()
        d = m.handle_transcript("what a nice day")
        self.assertEqual(d.action, Action.IGNORE)

    def test_runs_command_with_wake_word(self):
        m, _ = make()
        d = m.handle_transcript("EVA open chrome")
        self.assertEqual((d.action, d.text), (Action.RUN, "open chrome"))

    def test_name_only_then_command_without_wake_word(self):
        m, clock = make()
        d = m.handle_transcript("EVA")
        self.assertEqual((d.action, d.prompt_key), (Action.PROMPT, "called"))
        clock.advance(2)
        d = m.handle_transcript("open notepad")
        self.assertEqual((d.action, d.text), (Action.RUN, "open notepad"))
        # the window closes after one use
        self.assertEqual(m.handle_transcript("open calculator").action, Action.IGNORE)

    def test_followup_expires(self):
        m, clock = make()
        m.handle_transcript("EVA")
        m.on_speaking_started()
        m.on_speaking_finished()
        clock.advance(m.settings.echo_guard_seconds + m.settings.followup_seconds + 1)
        self.assertEqual(m.handle_transcript("open notepad").action, Action.IGNORE)

    def test_followup_waits_until_she_finishes_speaking(self):
        m, clock = make()
        m.handle_transcript("EVA")
        m.on_speaking_started()
        clock.advance(4)  # her line takes 4 seconds
        m.on_speaking_finished()
        clock.advance(m.settings.echo_guard_seconds + 3)  # you answer 3 s after she ends
        self.assertEqual(m.handle_transcript("open notepad").action, Action.RUN)

    def test_ambiguous_asks_did_you_call(self):
        m, _ = make()
        d = m.handle_transcript("EVA is going well")
        self.assertEqual((d.action, d.prompt_key), (Action.PROMPT, "did_you_call"))

    def test_ambiguous_yes_then_command(self):
        m, _ = make()
        m.handle_transcript("I love EVA")
        d = m.handle_transcript("yes open chrome")
        self.assertEqual((d.action, d.text), (Action.RUN, "open chrome"))

    def test_ambiguous_yes_only_becomes_called(self):
        m, _ = make()
        m.handle_transcript("I love EVA")
        d = m.handle_transcript("haan")
        self.assertEqual((d.action, d.prompt_key), (Action.PROMPT, "called"))

    def test_ambiguous_no_is_ignored(self):
        m, _ = make()
        m.handle_transcript("I love EVA")
        self.assertEqual(m.handle_transcript("no").action, Action.IGNORE)

    def test_ambiguous_cooldown(self):
        m, clock = make()
        m.handle_transcript("I love EVA")
        m.handle_transcript("no")
        clock.advance(5)
        self.assertEqual(m.handle_transcript("EVA is great").action, Action.IGNORE)
        clock.advance(40)
        self.assertEqual(m.handle_transcript("EVA is great").action, Action.PROMPT)

    def test_ambiguous_ignore_setting(self):
        m = ModeManager(ModeSettings(ambiguous_action="ignore"))
        self.assertEqual(m.handle_transcript("I love EVA").action, Action.IGNORE)

    def test_core_question_followup(self):
        m, _ = make()
        m.expect_followup()
        d = m.handle_transcript("the report file")
        self.assertEqual((d.action, d.text), (Action.RUN, "the report file"))

    def test_too_short_ignored(self):
        m, _ = make()
        self.assertEqual(m.handle_transcript(" ").action, Action.IGNORE)


class ConversationModeTests(unittest.TestCase):
    def enter(self, m):
        d = m.handle_transcript("EVA let's talk")
        self.assertEqual((d.action, d.prompt_key, d.mode_changed), (Action.PROMPT, "enter_conversation", True))
        self.assertIs(m.mode, Mode.CONVERSATION)

    def test_enter_and_talk_without_wake_word(self):
        m, _ = make()
        self.enter(m)
        d = m.handle_transcript("how was your day")
        self.assertEqual((d.action, d.text), (Action.RUN, "how was your day"))

    def test_wake_word_is_removed_in_conversation(self):
        m, _ = make()
        self.enter(m)
        d = m.handle_transcript("EVA what do you think")
        self.assertEqual(d.text, "what do you think")

    def test_talking_about_eva_in_conversation_is_just_text(self):
        m, _ = make()
        self.enter(m)
        d = m.handle_transcript("I think EVA is getting better")
        self.assertEqual((d.action, d.text), (Action.RUN, "I think EVA is getting better"))

    def test_exit_phrase(self):
        m, _ = make()
        self.enter(m)
        d = m.handle_transcript("ok bye")
        self.assertEqual((d.prompt_key, d.mode_changed), ("exit_conversation", True))
        self.assertIs(m.mode, Mode.COMMAND)
        self.assertEqual(m.handle_transcript("hello there").action, Action.IGNORE)

    def test_bye_inside_long_sentence_does_not_exit(self):
        m, _ = make()
        self.enter(m)
        d = m.handle_transcript("how do I say bye to my friend politely in hindi")
        self.assertEqual(d.action, Action.RUN)
        self.assertIs(m.mode, Mode.CONVERSATION)

    def test_noise_words_ignored(self):
        m, _ = make()
        self.enter(m)
        self.assertEqual(m.handle_transcript("hmm").action, Action.IGNORE)

    def test_idle_timeout(self):
        m, clock = make()
        self.enter(m)
        clock.advance(30)
        self.assertEqual(m.tick().action, Action.IGNORE)
        clock.advance(20)
        d = m.tick()
        self.assertEqual((d.prompt_key, d.mode_changed), ("conversation_timeout", True))
        self.assertIs(m.mode, Mode.COMMAND)

    def test_activity_resets_idle_timer(self):
        m, clock = make()
        self.enter(m)
        clock.advance(40)
        m.handle_transcript("tell me a joke")
        clock.advance(40)
        self.assertEqual(m.tick().action, Action.IGNORE)

    def test_no_timeout_while_she_is_speaking(self):
        m, clock = make()
        self.enter(m)
        m.on_speaking_started()
        clock.advance(100)
        self.assertEqual(m.tick().action, Action.IGNORE)

    def test_mode_callback(self):
        seen = []
        m = ModeManager(on_mode_changed=seen.append)
        m.handle_transcript("EVA let's talk")
        m.handle_transcript("bye")
        self.assertEqual(seen, [Mode.CONVERSATION, Mode.COMMAND])

    def test_broken_callback_does_not_crash(self):
        def boom(_):
            raise RuntimeError("ui bug")
        m = ModeManager(on_mode_changed=boom)
        self.assertEqual(m.handle_transcript("EVA let's talk").action, Action.PROMPT)


class SleepMuteEchoTests(unittest.TestCase):
    def test_sleep_and_wake_up(self):
        m, _ = make()
        d = m.handle_transcript("EVA go to sleep please")
        self.assertEqual(d.prompt_key, "sleep")
        self.assertEqual(m.status(), "sleeping")
        self.assertEqual(m.handle_transcript("EVA open chrome").action, Action.IGNORE)
        self.assertEqual(m.handle_transcript("EVA").action, Action.IGNORE)
        d = m.handle_transcript("EVA wake up")
        self.assertEqual(d.prompt_key, "awake")
        self.assertEqual(m.handle_transcript("EVA open chrome").action, Action.RUN)

    def test_sleep_word_inside_other_command_is_not_sleep(self):
        m, _ = make()
        d = m.handle_transcript("EVA sleep schedule tips")
        self.assertEqual(d.action, Action.RUN)

    def test_sleep_from_conversation(self):
        m, _ = make()
        m.handle_transcript("EVA let's talk")
        d = m.handle_transcript("go to sleep")
        self.assertEqual(d.prompt_key, "sleep")
        self.assertIs(m.mode, Mode.COMMAND)
        self.assertTrue(m.sleeping)

    def test_mute(self):
        m, _ = make()
        m.set_muted(True)
        self.assertEqual(m.handle_transcript("EVA open chrome").action, Action.IGNORE)
        self.assertEqual(m.status(), "muted")
        m.set_muted(False)
        self.assertEqual(m.handle_transcript("EVA open chrome").action, Action.RUN)

    def test_echo_guard(self):
        m, clock = make()
        m.on_speaking_started()
        self.assertEqual(m.handle_transcript("EVA open chrome").reason, "echo_guard")
        m.on_speaking_finished()
        clock.advance(0.3)
        self.assertEqual(m.handle_transcript("EVA open chrome").reason, "echo_guard")
        clock.advance(1.0)
        self.assertEqual(m.handle_transcript("EVA open chrome").action, Action.RUN)

    def test_prompt_text_is_configurable_and_can_be_silent(self):
        s = ModeSettings(prompts={"called": ""})
        m = ModeManager(s)
        d = m.handle_transcript("EVA")
        self.assertEqual((d.action, d.prompt), (Action.PROMPT, ""))

    def test_status_values(self):
        m, _ = make()
        self.assertEqual(m.status(), "waiting")
        m.handle_transcript("EVA")
        self.assertEqual(m.status(), "follow_up")
        m.handle_transcript("open notepad")
        m.handle_transcript("EVA let's talk")
        self.assertEqual(m.status(), "conversation")


class ListenerTests(unittest.TestCase):
    def _wait(self, cond, timeout=2.0):
        end = time.time() + timeout
        while time.time() < end:
            if cond():
                return True
            time.sleep(0.01)
        return False

    def test_delivers_transcripts_and_skips_none(self):
        items = iter(["hello", None, "EVA open chrome"])
        got = []

        def listen_once():
            try:
                return next(items)
            except StopIteration:
                time.sleep(0.01)
                return None

        lst = ContinuousListener(listen_once, got.append)
        lst.start()
        self.assertTrue(self._wait(lambda: len(got) == 2))
        lst.stop()
        self.assertEqual(got, ["hello", "EVA open chrome"])

    def test_errors_do_not_kill_the_loop(self):
        calls = {"n": 0}
        got, errors = [], []

        def listen_once():
            calls["n"] += 1
            if calls["n"] <= 2:
                raise ConnectionError("no internet")
            if calls["n"] == 3:
                return "back online"
            time.sleep(0.01)
            return None

        lst = ContinuousListener(listen_once, got.append, errors.append, error_backoff=(0.01,))
        lst.start()
        self.assertTrue(self._wait(lambda: got == ["back online"]))
        lst.stop()
        self.assertEqual(len(errors), 2)

    def test_pause_drops_text_heard_while_paused_and_resume_works(self):
        gate = threading.Event()
        got = []

        def listen_once():
            if not gate.is_set():
                gate.wait(0.05)
                return None
            gate.clear()
            return "heard"

        lst = ContinuousListener(listen_once, got.append)
        lst.start()
        lst.pause()
        gate.set()
        time.sleep(0.3)
        self.assertEqual(got, [])
        self.assertTrue(lst.is_paused)
        lst.resume()
        gate.set()
        self.assertTrue(self._wait(lambda: got == ["heard"]))
        lst.stop()

    def test_callback_error_does_not_kill_loop(self):
        items = iter(["a", "b"])
        got = []

        def listen_once():
            try:
                return next(items)
            except StopIteration:
                time.sleep(0.01)
                return None

        def on_text(t):
            got.append(t)
            if t == "a":
                raise ValueError("bug in handler")

        lst = ContinuousListener(listen_once, on_text)
        lst.start()
        self.assertTrue(self._wait(lambda: got == ["a", "b"]))
        lst.stop()


if __name__ == "__main__":
    unittest.main()
