"""Stage 12c tests. No microphone, no internet, no real clock waiting.

Run from the EVA folder:   python -m unittest tests.test_stage12c_proactive -v
"""
import json
import os
import tempfile
import unittest
from datetime import datetime

from eva.proactive import (
    AttentionState, BatteryWatcher, Delivery, Outcome, Priority, ProactiveSettings, ProactiveSpeaker,
    ReminderService, ReminderStore, SpeakRequest, messages, parse_cancel_reminders, parse_dnd,
    parse_duration_seconds, parse_reminder,
)

NOW = datetime(2026, 11, 25, 15, 0, 0)


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, s):
        self.t += s


def req(key="k", text="hello", priority=Priority.NORMAL, **kw):
    return SpeakRequest(key=key, texts={"english": text, "hinglish": text + " (hinglish)", "hindi": text + " (hindi)"},
                        priority=priority, **kw)


class Harness:
    """A speaker wired to fake speak/show functions and a fake state."""

    def __init__(self, settings=None, language="english", with_show=True, wall=None):
        self.clock = Clock()
        self.state = AttentionState()
        self.spoken, self.shown, self.deliveries = [], [], []
        self.lang = language
        kwargs = {}
        if wall:
            kwargs["wall_clock"] = wall
        self.speaker = ProactiveSpeaker(
            get_state=lambda: self.state,
            speak=self.spoken.append,
            show=self.shown.append if with_show else None,
            language_fn=lambda: self.lang,
            settings=settings or ProactiveSettings(),
            clock=self.clock,
            on_delivery=self.deliveries.append,
            **kwargs,
        )

    def quiet(self, seconds=60):
        """Let enough time pass that nothing blocks the next line."""
        self.clock.advance(seconds)


class SpeakerRuleTests(unittest.TestCase):
    def test_speaks_when_everything_is_quiet(self):
        h = Harness()
        h.speaker.submit(req(text="Battery low"))
        h.quiet()
        d = h.speaker.tick()
        self.assertEqual((d.how, d.text), (Outcome.SPEAK, "Battery low"))
        self.assertEqual(h.spoken, ["Battery low"])

    def test_waits_while_user_is_talking(self):
        h = Harness()
        h.speaker.submit(req())
        h.speaker.note_user_activity()
        self.assertIsNone(h.speaker.tick())
        self.assertEqual(h.speaker.why_waiting(), {"k": "user_active"})
        h.clock.advance(5)
        self.assertIsNotNone(h.speaker.tick())

    def test_waits_while_eva_speaks_or_core_is_busy(self):
        h = Harness()
        h.speaker.submit(req())
        h.state = AttentionState(eva_speaking=True)
        self.assertEqual(h.speaker.why_waiting()["k"], "busy")
        h.state = AttentionState(core_busy=True)
        self.assertIsNone(h.speaker.tick())
        h.state = AttentionState()
        self.assertIsNotNone(h.speaker.tick())

    def test_short_pause_after_her_own_speech(self):
        h = Harness()
        h.speaker.submit(req())
        h.speaker.note_eva_speech_finished()
        self.assertIsNone(h.speaker.tick())
        h.clock.advance(2)
        self.assertIsNotNone(h.speaker.tick())

    def test_min_gap_between_normal_lines(self):
        h = Harness()
        h.speaker.submit(req("a"))
        h.speaker.tick()
        h.speaker.submit(req("b"))
        h.clock.advance(5)
        self.assertEqual(h.speaker.why_waiting(), {"b": "min_gap"})
        h.clock.advance(30)
        self.assertEqual(h.speaker.tick().request.key, "b")

    def test_hourly_limit_for_normal_but_not_urgent(self):
        h = Harness(ProactiveSettings(max_per_hour=2, min_gap_seconds=1))
        for key in ("a", "b"):
            h.speaker.submit(req(key))
            h.clock.advance(5)
            self.assertIsNotNone(h.speaker.tick())
        h.speaker.submit(req("c"))
        h.clock.advance(5)
        self.assertEqual(h.speaker.why_waiting(), {"c": "hourly_limit"})
        h.speaker.submit(req("r", priority=Priority.URGENT))
        self.assertEqual(h.speaker.tick().request.key, "r")   # reminders ignore the limit
        h.clock.advance(3600)
        h.speaker.submit(req("c"))   # fresh request, old one would have expired
        self.assertEqual(h.speaker.tick().request.key, "c")

    def test_urgent_goes_before_normal(self):
        h = Harness()
        h.speaker.submit(req("normal"))
        h.speaker.submit(req("urgent", priority=Priority.URGENT))
        h.quiet()
        self.assertEqual(h.speaker.tick().request.key, "urgent")

    def test_same_key_replaces_older_request(self):
        h = Harness()
        h.speaker.submit(req("battery", text="old"))
        h.speaker.submit(req("battery", text="new"))
        self.assertEqual(h.speaker.pending_keys(), ["battery"])
        h.quiet()
        self.assertEqual(h.speaker.tick().text, "new")

    def test_normal_item_expires(self):
        h = Harness(ProactiveSettings(default_ttl_seconds=100))
        h.speaker.submit(req())
        h.speaker.note_user_activity()
        h.clock.advance(101)
        self.assertIsNone(h.speaker.tick())
        self.assertEqual(h.speaker.pending_keys(), [])

    def test_urgent_never_expires(self):
        h = Harness()
        h.state = AttentionState(core_busy=True)
        h.speaker.submit(req(priority=Priority.URGENT))
        h.clock.advance(100000)
        self.assertIsNone(h.speaker.tick())
        self.assertEqual(h.speaker.pending_keys(), ["k"])

    def test_still_relevant_check_drops_stale_news(self):
        h = Harness()
        flag = {"ok": True}
        h.speaker.submit(req(still_relevant=lambda: flag["ok"]))
        flag["ok"] = False
        h.quiet()
        self.assertIsNone(h.speaker.tick())
        self.assertEqual(h.speaker.pending_keys(), [])

    def test_broken_relevance_check_does_not_block(self):
        h = Harness()
        def boom():
            raise RuntimeError("x")
        h.speaker.submit(req(still_relevant=boom))
        h.quiet()
        self.assertIsNotNone(h.speaker.tick())

    def test_low_priority_only_in_conversation_mode(self):
        h = Harness()
        h.speaker.submit(req(priority=Priority.LOW))
        h.quiet()
        self.assertEqual(h.speaker.why_waiting(), {"k": "low_needs_conversation"})
        h.state = AttentionState(mode="conversation")
        self.assertIsNotNone(h.speaker.tick())

    def test_disabled_drops_normal_but_not_urgent(self):
        h = Harness(ProactiveSettings(enabled=False))
        h.speaker.submit(req("n"))
        h.speaker.submit(req("u", priority=Priority.URGENT))
        h.quiet()
        self.assertEqual(h.speaker.tick().request.key, "u")
        self.assertIsNone(h.speaker.tick())            # the normal one is dropped on the next look
        self.assertEqual(h.speaker.pending_keys(), [])

    def test_language_is_chosen_at_delivery_time(self):
        h = Harness(language="hinglish")
        h.speaker.submit(req(text="Yo"))
        h.quiet()
        self.assertEqual(h.speaker.tick().text, "Yo (hinglish)")

    def test_unknown_language_falls_back_to_english(self):
        h = Harness(language="klingon")
        h.speaker.submit(req(text="Yo"))
        h.quiet()
        self.assertEqual(h.speaker.tick().text, "Yo")

    def test_broken_state_provider_keeps_her_quiet(self):
        h = Harness()
        h.speaker._get_state = lambda: (_ for _ in ()).throw(RuntimeError("boom"))
        h.speaker.submit(req())
        h.quiet()
        self.assertIsNone(h.speaker.tick())


class DndMuteQuietTests(unittest.TestCase):
    def test_dnd_holds_normal_but_urgent_passes(self):
        h = Harness()
        h.speaker.set_dnd(600)
        h.speaker.submit(req("n"))
        h.speaker.submit(req("u", priority=Priority.URGENT))
        h.quiet(5)
        self.assertEqual(h.speaker.tick().request.key, "u")
        self.assertEqual(h.speaker.why_waiting(), {"n": "do_not_disturb"})

    def test_dnd_ends_by_itself_and_held_item_is_then_spoken(self):
        h = Harness()
        h.speaker.set_dnd(60)
        h.speaker.submit(req("n"))
        h.clock.advance(30)
        self.assertIsNone(h.speaker.tick())
        h.clock.advance(40)
        self.assertFalse(h.speaker.dnd_active())
        self.assertEqual(h.speaker.tick().request.key, "n")

    def test_clear_dnd_and_default_length(self):
        h = Harness()
        self.assertEqual(h.speaker.set_dnd(None), 3600.0)
        h.speaker.clear_dnd()
        self.assertFalse(h.speaker.dnd_active())

    def test_muted_shows_urgent_and_holds_normal(self):
        h = Harness()
        h.state = AttentionState(muted=True)
        h.speaker.submit(req("n"))
        h.speaker.submit(req("u", text="Reminder", priority=Priority.URGENT))
        h.quiet()
        d = h.speaker.tick()
        self.assertEqual((d.how, d.text), (Outcome.SHOW, "Reminder"))
        self.assertEqual(h.spoken, [])
        self.assertEqual(h.shown, ["Reminder"])
        self.assertEqual(h.speaker.why_waiting(), {"n": "muted_or_sleeping"})

    def test_sleeping_acts_like_muted_and_normal_waits_until_awake(self):
        h = Harness()
        h.state = AttentionState(sleeping=True)
        h.speaker.submit(req("n"))
        h.quiet()
        self.assertIsNone(h.speaker.tick())
        h.state = AttentionState()
        self.assertEqual(h.speaker.tick().request.key, "n")

    def test_muted_without_show_function_holds_urgent(self):
        h = Harness(with_show=False)
        h.state = AttentionState(muted=True)
        h.speaker.submit(req(priority=Priority.URGENT))
        h.quiet()
        self.assertIsNone(h.speaker.tick())
        self.assertEqual(h.speaker.pending_keys(), ["k"])

    def test_quiet_hours_overnight_window(self):
        hour = {"h": 23}
        h = Harness(ProactiveSettings(quiet_hours=(22, 7)), wall=lambda: datetime(2026, 11, 25, hour["h"], 0))
        h.speaker.submit(req("n"))
        h.speaker.submit(req("u", priority=Priority.URGENT))
        h.quiet()
        self.assertEqual(h.speaker.tick().request.key, "u")
        self.assertEqual(h.speaker.why_waiting(), {"n": "quiet_hours"})
        hour["h"] = 8
        h.clock.advance(31)   # the normal minimum pause after the reminder
        self.assertEqual(h.speaker.tick().request.key, "n")

    def test_quiet_hours_same_day_window(self):
        h = Harness(ProactiveSettings(quiet_hours=(13, 15)), wall=lambda: datetime(2026, 11, 25, 14, 0))
        h.speaker.submit(req("n"))
        h.quiet()
        self.assertEqual(h.speaker.why_waiting(), {"n": "quiet_hours"})
        h2 = Harness(ProactiveSettings(quiet_hours=(13, 15)), wall=lambda: datetime(2026, 11, 25, 15, 0))
        h2.speaker.submit(req("n"))
        h2.quiet()
        self.assertIsNotNone(h2.speaker.tick())


class DeliveryFailureTests(unittest.TestCase):
    def test_failed_speak_is_retried_then_given_up(self):
        h = Harness()
        calls = []
        def bad(text):
            calls.append(text)
            raise RuntimeError("tts down")
        h.speaker._speak = bad
        h.speaker.submit(req(priority=Priority.URGENT))
        h.quiet()
        for _ in range(5):
            h.speaker.tick()
            h.clock.advance(5)
        self.assertEqual(len(calls), 3)
        self.assertEqual(h.speaker.pending_keys(), [])

    def test_failed_speak_does_not_use_up_the_hourly_limit(self):
        h = Harness(ProactiveSettings(max_per_hour=1, min_gap_seconds=1))
        h.speaker._speak = lambda t: (_ for _ in ()).throw(RuntimeError("x"))
        h.speaker.submit(req("a"))
        h.quiet()
        h.speaker.tick()
        h.speaker._speak = h.spoken.append
        h.clock.advance(5)
        self.assertIsNotNone(h.speaker.tick())

    def test_broken_delivery_callback_is_harmless(self):
        h = Harness()
        h.speaker._on_delivery = lambda d: (_ for _ in ()).throw(RuntimeError("ui"))
        h.speaker.submit(req())
        h.quiet()
        self.assertIsNotNone(h.speaker.tick())


class ParserTests(unittest.TestCase):
    def p(self, text):
        return parse_reminder(text, NOW)

    def test_reminder_in_minutes(self):
        r = self.p("remind me in 10 minutes to drink water")
        self.assertEqual((r.kind, r.text, r.delay_seconds, r.absolute), ("reminder", "drink water", 600.0, False))

    def test_message_before_time(self):
        r = self.p("remind me to call mom in two hours")
        self.assertEqual((r.text, r.delay_seconds), ("call mom", 7200.0))

    def test_combined_duration(self):
        r = self.p("remind me in 1 hour and 30 minutes to stretch")
        self.assertEqual((r.text, r.delay_seconds), ("stretch", 5400.0))

    def test_number_words_and_half(self):
        self.assertEqual(self.p("remind me in forty five minutes to eat").delay_seconds, 2700.0)
        self.assertEqual(self.p("remind me in half an hour").delay_seconds, 1800.0)
        self.assertEqual(self.p("remind me in an hour to read").delay_seconds, 3600.0)

    def test_timer(self):
        r = self.p("set a timer for 5 minutes")
        self.assertEqual((r.kind, r.text, r.delay_seconds), ("timer", "", 300.0))
        self.assertEqual(self.p("5 minute ka timer lagao").delay_seconds, 300.0)

    def test_hinglish(self):
        r = self.p("10 minute baad paani peene ko yaad dilana")
        self.assertEqual((r.kind, r.text, r.delay_seconds), ("reminder", "paani peene", 600.0))
        r = self.p("mujhe 10 minute baad yaad dilana ki paani peena hai")
        self.assertEqual((r.text, r.delay_seconds), ("paani peena hai", 600.0))

    def test_hindi_devanagari(self):
        r = self.p("मुझे १० मिनट बाद पानी पीने की याद दिलाना")
        self.assertEqual(r.delay_seconds, 600.0)
        self.assertIn("पानी", r.text)

    def test_absolute_time_today(self):
        r = self.p("remind me at 6 pm to call mom")
        self.assertEqual((r.absolute, r.clock_label, r.text, r.delay_seconds), (True, "6:00 PM", "call mom", 10800.0))

    def test_absolute_time_without_am_pm_takes_the_next_one(self):
        self.assertEqual(self.p("remind me at 4 to eat").clock_label, "4:00 PM")
        self.assertEqual(self.p("remind me at 2 to eat").clock_label, "2:00 AM")   # 14:00 is past, next is 2 AM

    def test_absolute_time_tomorrow_when_passed(self):
        r = self.p("remind me at 9:30 am to study")
        self.assertEqual(r.clock_label, "9:30 AM")
        self.assertAlmostEqual(r.delay_seconds, 18.5 * 3600)

    def test_24h_time_and_baje(self):
        self.assertEqual(self.p("remind me at 18:30 to eat").clock_label, "6:30 PM")
        self.assertEqual(self.p("shaam 7 baje yaad dilana padhai").clock_label, "7:00 PM")

    def test_not_a_reminder(self):
        for text in ("open chrome", "what time is it", "remind me to study", "remind me", "set volume to 40"):
            self.assertIsNone(self.p(text), text)

    def test_due_epoch_matches_delay(self):
        r = self.p("remind me in 10 minutes to x")
        self.assertAlmostEqual(r.due_epoch, NOW.timestamp() + 600)

    def test_duration_helper(self):
        self.assertEqual(parse_duration_seconds("for 30 minutes"), 1800.0)
        self.assertIsNone(parse_duration_seconds("hello"))

    def test_dnd(self):
        self.assertEqual(parse_dnd("don't disturb me for 30 minutes").seconds, 1800.0)
        self.assertEqual(parse_dnd("do not disturb").action, "on")
        self.assertIsNone(parse_dnd("do not disturb").seconds)
        self.assertEqual(parse_dnd("turn off do not disturb").action, "off")
        self.assertEqual(parse_dnd("dnd band karo").action, "off")
        self.assertEqual(parse_dnd("mujhe disturb mat karo 20 minute").seconds, 1200.0)
        self.assertIsNone(parse_dnd("open chrome"))

    def test_cancel(self):
        self.assertEqual(parse_cancel_reminders("cancel my timer"), "timer")
        self.assertEqual(parse_cancel_reminders("clear all reminders"), "reminder")
        self.assertEqual(parse_cancel_reminders("cancel timers and reminders"), "all")
        self.assertIsNone(parse_cancel_reminders("cancel my order"))
        self.assertIsNone(parse_cancel_reminders("remind me to clear the desk in 5 minutes"))


class MessageTests(unittest.TestCase):
    def test_duration_labels(self):
        self.assertEqual(messages.duration_label(600, "english"), "10 minutes")
        self.assertEqual(messages.duration_label(60, "english"), "1 minute")
        self.assertEqual(messages.duration_label(5400, "english"), "1 hour 30 minutes")
        self.assertEqual(messages.duration_label(45, "english"), "45 seconds")
        self.assertEqual(messages.duration_label(7200, "hinglish"), "2 ghante")
        self.assertEqual(messages.duration_label(600, "hindi"), "10 मिनट")

    def test_every_message_exists_in_every_language(self):
        for lang in messages.LANGS:
            lines = [
                messages.battery_low(15, lang), messages.battery_critical(8, lang),
                messages.reminder_due("x", False, lang), messages.reminder_due("x", True, lang),
                messages.reminder_due("", False, lang), messages.timer_done(300, lang),
                messages.reminder_set("x", messages.when_phrase(False, 600, "", lang), lang),
                messages.reminder_set("", messages.when_phrase(True, 0, "6:00 PM", lang), lang),
                messages.timer_set(300, lang), messages.reminder_too_far(lang), messages.reminder_failed(lang),
                messages.reminders_cancelled(0, lang), messages.reminders_cancelled(2, lang),
                messages.dnd_on(1800, lang), messages.dnd_off(lang),
                messages.task_done("ok", lang), messages.task_failed("ok", lang),
            ]
            for line in lines:
                self.assertTrue(line.strip(), lang)

    def test_reminder_text_with_braces_is_safe(self):
        self.assertIn("{x}", messages.reminder_due("{x}", False, "english"))

    def test_when_phrase(self):
        self.assertEqual(messages.when_phrase(False, 600, "", "english"), "in 10 minutes")
        self.assertEqual(messages.when_phrase(True, 0, "6:00 PM", "hinglish"), "6:00 PM par")

    def test_language_enum_like_values(self):
        class L:
            value = "hinglish"
        self.assertEqual(messages.lang_key(L()), "hinglish")
        self.assertEqual(messages.lang_key(None), "english")


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "sub", "reminders.json")
        self.t = {"now": 5000.0}

    def tearDown(self):
        self.dir.cleanup()

    def store(self, **kw):
        return ReminderStore(self.path, wall=lambda: self.t["now"], **kw)

    def test_add_list_due(self):
        s = self.store()
        a = s.add("reminder", "drink water", 600)
        self.assertEqual(s.due(), [])
        self.t["now"] += 601
        self.assertEqual([i.id for i in s.due()], [a.id])

    def test_survives_restart(self):
        s = self.store()
        s.add("reminder", "call mom", 600)
        s2 = self.store()
        self.assertEqual([i.text for i in s2.list()], ["call mom"])

    def test_damaged_file_is_set_aside(self):
        os.makedirs(os.path.dirname(self.path))
        with open(self.path, "w") as fh:
            fh.write("{ not json")
        s = self.store()
        self.assertEqual(s.list(), [])
        self.assertTrue(os.path.exists(self.path + ".bad"))
        s.add("reminder", "x", 60)   # still works afterwards
        self.assertEqual(len(self.store().list()), 1)

    def test_limits(self):
        s = self.store(settings=ProactiveSettings(reminder_max_items=2, reminder_max_delay_seconds=1000))
        with self.assertRaises(ValueError):
            s.add("reminder", "far", 5000)
        with self.assertRaises(ValueError):
            s.add("reminder", "zero", 0)
        s.add("reminder", "a", 10)
        s.add("reminder", "b", 10)
        with self.assertRaises(ValueError):
            s.add("reminder", "c", 10)

    def test_cancel_by_kind(self):
        s = self.store()
        s.add("reminder", "a", 10)
        s.add("timer", "", 10)
        self.assertEqual(s.cancel("timer"), 1)
        self.assertEqual([i.kind for i in s.list()], ["reminder"])
        self.assertEqual(s.cancel(), 1)
        self.assertEqual(self.store().list(), [])

    def test_save_failure_does_not_keep_a_ghost_reminder(self):
        s = self.store()
        s._save = lambda: False
        with self.assertRaises(OSError):
            s.add("reminder", "x", 10)
        self.assertEqual(s.list(), [])

    def test_file_is_valid_json(self):
        s = self.store()
        s.add("reminder", "हिंदी text", 10)
        with open(self.path, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["items"][0]["text"], "हिंदी text")


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "reminders.json")
        self.t = {"now": 5000.0}
        self.h = Harness()
        self.store = ReminderStore(self.path, wall=lambda: self.t["now"])
        self.service = ReminderService(self.store, self.h.speaker, wall=lambda: self.t["now"])
        self.h.speaker._on_delivery = self.service.handle_delivery

    def tearDown(self):
        self.dir.cleanup()

    def test_full_flow_reminder_is_spoken_then_removed(self):
        parsed = parse_reminder("remind me in 10 minutes to drink water", datetime.fromtimestamp(self.t["now"]))
        self.service.add_from_parsed(parsed)
        self.assertEqual(self.service.tick(), 0)             # not due yet
        self.t["now"] += 601
        self.assertEqual(self.service.tick(), 1)
        self.h.quiet()
        self.assertEqual(self.h.speaker.tick().text, "Reminder: drink water.")
        self.assertEqual(self.store.list(), [])
        self.assertEqual(self.service.tick(), 0)

    def test_not_removed_until_really_delivered(self):
        self.service.add_from_parsed(parse_reminder("remind me in 1 minute to stand up", datetime.fromtimestamp(self.t["now"])))
        self.t["now"] += 61
        self.service.tick()
        self.h.state = AttentionState(core_busy=True)      # EVA is busy: cannot speak
        self.h.quiet()
        self.assertIsNone(self.h.speaker.tick())
        self.assertEqual(len(self.store.list()), 1)        # still saved
        self.service.tick()                                # does not submit twice
        self.assertEqual(self.h.speaker.pending_keys().count("reminder:" + self.store.list()[0].id), 1)
        self.h.state = AttentionState()
        self.assertIsNotNone(self.h.speaker.tick())
        self.assertEqual(self.store.list(), [])

    def test_reminder_survives_restart_and_is_marked_earlier(self):
        self.service.add_from_parsed(parse_reminder("remind me in 1 minute to take medicine", datetime.fromtimestamp(self.t["now"])))
        self.t["now"] += 3600                                # EVA was closed for an hour
        h2 = Harness()
        store2 = ReminderStore(self.path, wall=lambda: self.t["now"])
        service2 = ReminderService(store2, h2.speaker, wall=lambda: self.t["now"])
        h2.speaker._on_delivery = service2.handle_delivery
        self.assertEqual(service2.tick(), 1)
        h2.quiet()
        self.assertEqual(h2.speaker.tick().text, "Earlier reminder: take medicine.")

    def test_timer_message_and_language(self):
        self.h.lang = "hinglish"
        self.service.add_from_parsed(parse_reminder("set a timer for 5 minutes", datetime.fromtimestamp(self.t["now"])))
        self.t["now"] += 301
        self.service.tick()
        self.h.quiet()
        self.assertEqual(self.h.speaker.tick().text, "Aapka 5 minute ka timer khatam ho gaya.")

    def test_reminder_during_dnd_still_speaks(self):
        self.h.speaker.set_dnd(3600)
        self.service.add_from_parsed(parse_reminder("remind me in 1 minute to stretch", datetime.fromtimestamp(self.t["now"])))
        self.t["now"] += 61
        self.service.tick()
        self.h.quiet(5)
        self.assertIsNotNone(self.h.speaker.tick())

    def test_reminder_while_muted_is_shown_and_removed(self):
        self.h.state = AttentionState(muted=True)
        self.service.add_from_parsed(parse_reminder("remind me in 1 minute to stretch", datetime.fromtimestamp(self.t["now"])))
        self.t["now"] += 61
        self.service.tick()
        self.h.quiet(5)
        self.assertEqual(self.h.speaker.tick().how, Outcome.SHOW)
        self.assertEqual(self.store.list(), [])

    def test_cancel_removes_pending_speech_too(self):
        self.service.add_from_parsed(parse_reminder("remind me in 1 minute to stretch", datetime.fromtimestamp(self.t["now"])))
        self.t["now"] += 61
        self.service.tick()
        self.assertEqual(self.service.cancel(), 1)
        self.assertEqual(self.h.speaker.pending_keys(), [])
        self.assertEqual(self.store.list(), [])


class BatteryTests(unittest.TestCase):
    def setUp(self):
        self.h = Harness()
        self.reading = (80, False)
        self.watcher = BatteryWatcher(lambda: self.reading, self.h.speaker, clock=self.h.clock)

    def poll(self, reading):
        self.reading = reading
        self.h.clock.advance(61)
        self.watcher.tick()

    def test_no_warning_when_battery_is_fine(self):
        self.poll((80, False))
        self.assertEqual(self.h.speaker.pending_keys(), [])

    def test_low_warning_once(self):
        self.poll((19, False))
        self.assertEqual(self.h.speaker.pending_keys(), ["battery"])
        self.h.speaker.cancel("battery")
        self.poll((18, False))
        self.assertEqual(self.h.speaker.pending_keys(), [])     # not again

    def test_low_warning_is_spoken_in_the_right_words(self):
        self.poll((19, False))
        self.h.quiet()
        self.assertEqual(self.h.speaker.tick().text, "Battery is at 19 percent. Please plug in the charger.")

    def test_critical_is_urgent_and_replaces_low(self):
        self.poll((19, False))
        self.poll((9, False))
        pending = self.h.speaker._pending
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0].priority, Priority.URGENT)

    def test_plugging_in_cancels_the_warning(self):
        self.poll((19, False))
        self.poll((19, True))
        self.assertEqual(self.h.speaker.pending_keys(), [])

    def test_stale_warning_is_dropped_if_charged_meanwhile(self):
        self.poll((19, False))
        self.reading = (19, True)          # plugged in, watcher has not polled yet
        self.h.quiet()
        self.assertIsNone(self.h.speaker.tick())
        self.assertEqual(self.h.speaker.pending_keys(), [])

    def test_rearms_after_charging(self):
        self.poll((19, False))
        self.h.speaker.cancel("battery")
        self.poll((50, False))
        self.poll((19, False))
        self.assertEqual(self.h.speaker.pending_keys(), ["battery"])

    def test_polling_is_rate_limited(self):
        calls = []
        w = BatteryWatcher(lambda: calls.append(1) or (80, False), self.h.speaker, clock=self.h.clock)
        w.tick()
        w.tick()
        self.assertEqual(len(calls), 1)

    def test_unknown_reading_and_errors_are_ignored(self):
        self.poll(None)
        def boom():
            raise RuntimeError("x")
        w = BatteryWatcher(boom, self.h.speaker, clock=self.h.clock)
        w.tick()
        self.assertEqual(self.h.speaker.pending_keys(), [])

    def test_switch_off(self):
        w = BatteryWatcher(lambda: (5, False), self.h.speaker, ProactiveSettings(battery_watch_enabled=False), self.h.clock)
        w.tick()
        self.assertEqual(self.h.speaker.pending_keys(), [])


if __name__ == "__main__":
    unittest.main()
