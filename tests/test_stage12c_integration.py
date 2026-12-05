"""Stage 12c integration tests: proactive speaker, reminder service, battery watcher, and Core commands."""
import os
import tempfile
import unittest
from pathlib import Path

from eva.common.types import Mode, TaskOutcome
from eva.core.core import EvaCore
from eva.personality import PersonalityEngine
from eva.proactive import (
    AttentionState,
    BatteryWatcher,
    Delivery,
    Outcome,
    Priority,
    ProactiveSpeaker,
    ReminderService,
    ReminderStore,
    SpeakRequest,
    messages,
)
from eva.understanding.request import InputSource, RequestObject


def make_request(text: str, mode: Mode = Mode.COMMAND_MODE) -> RequestObject:
    return RequestObject(
        raw_text=text,
        clean_text=text,
        source=InputSource.TEXT,
        mode=mode,
    )


class Stage12cIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)
        self.reminders_path = str(self.tmp_path / "reminders.json")

        self.delivered_spoken = []
        self.delivered_shown = []
        self.state_dict = {
            "eva_speaking": False,
            "core_busy": False,
            "mode": "command",
            "sleeping": False,
            "muted": False,
        }

        self.speaker = ProactiveSpeaker(
            get_state=lambda: AttentionState(**self.state_dict),
            speak=lambda text: self.delivered_spoken.append(text),
            show=lambda text: self.delivered_shown.append(text),
            language_fn=lambda: getattr(self.personality.language.current, "value", "english"),
        )
        self.store = ReminderStore(self.reminders_path)
        self.reminders = ReminderService(self.store, self.speaker)
        self.speaker._on_delivery = self.reminders.handle_delivery

        from eva.memory.memory_store_v2 import MemoryStoreV2
        from eva.memory.typed_memory_assistant import TypedMemoryAssistant
        from eva.memory.habits import HabitTracker

        mem = TypedMemoryAssistant(MemoryStoreV2(path=self.tmp_path / "mem.json", v1_path=self.tmp_path / "v1.json"))
        hab = HabitTracker(path=self.tmp_path / "habits.json")

        self.personality = PersonalityEngine()
        self.core = EvaCore(
            memory=mem,
            habits=hab,
            personality=self.personality,
            reminders=self.reminders,
            proactive=self.speaker,
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_set_reminder_success(self):
        res = self.core.handle(make_request("remind me in 10 minutes to drink water"))
        self.assertEqual(res.outcome, TaskOutcome.SUCCESS)
        self.assertEqual(res.capability, "set_reminder")
        self.assertIn("10 minutes", res.reply)
        self.assertIn("drink water", res.reply)

        items = self.store.list()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].kind, "reminder")
        self.assertEqual(items[0].text, "drink water")

    def test_set_timer_success(self):
        res = self.core.handle(make_request("set a timer for 5 minutes"))
        self.assertEqual(res.outcome, TaskOutcome.SUCCESS)
        self.assertEqual(res.capability, "set_reminder")
        self.assertIn("5 minutes", res.reply)

        items = self.store.list()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].kind, "timer")

    def test_cancel_reminders_and_timers(self):
        self.core.handle(make_request("set a timer for 5 minutes"))
        self.core.handle(make_request("remind me in 10 minutes to stretch"))
        self.assertEqual(len(self.store.list()), 2)

        res = self.core.handle(make_request("cancel all timers"))
        self.assertEqual(res.outcome, TaskOutcome.SUCCESS)
        self.assertEqual(res.capability, "cancel_reminders")
        self.assertIn("1", res.reply)
        self.assertEqual(len(self.store.list()), 1)
        self.assertEqual(self.store.list()[0].kind, "reminder")

        res_all = self.core.handle(make_request("cancel all reminders"))
        self.assertEqual(res_all.outcome, TaskOutcome.SUCCESS)
        self.assertEqual(len(self.store.list()), 0)

    def test_do_not_disturb_on_and_off(self):
        res_on = self.core.handle(make_request("do not disturb for 30 minutes"))
        self.assertEqual(res_on.outcome, TaskOutcome.SUCCESS)
        self.assertEqual(res_on.capability, "do_not_disturb")
        self.assertIn("30 minutes", res_on.reply)
        self.assertTrue(self.speaker.dnd_active())

        res_off = self.core.handle(make_request("do not disturb off"))
        self.assertEqual(res_off.outcome, TaskOutcome.SUCCESS)
        self.assertEqual(res_off.capability, "do_not_disturb")
        self.assertFalse(self.speaker.dnd_active())

    def test_reminder_too_far_fails_gracefully(self):
        # 200 hours exceeds the 7 day maximum limit (168 hours)
        res = self.core.handle(make_request("remind me in 200 hours to renew passport"))
        self.assertEqual(res.outcome, TaskOutcome.FAILED)
        self.assertEqual(res.reason, "reminder_too_far")
        self.assertIn("one week", res.reply)

    def test_multilingual_reminder_and_timer_replies(self):
        # Switch language to Hindi
        self.personality.language.observe("मुझे दस मिनट बाद याद दिलाना")

        res = self.core.handle(make_request("10 minute baad paani peene ko yaad dilana"))
        self.assertEqual(res.outcome, TaskOutcome.SUCCESS)
        # Hindi reply
        self.assertIn("याद दिलाऊँगी", res.reply)

    def test_proactive_delivery_removes_from_store(self):
        item = self.store.add("timer", "", 1.0)
        self.assertEqual(len(self.store.list()), 1)

        # Trigger delivery
        req = SpeakRequest(key="reminder:" + item.id, texts={"english": "Timer done."}, priority=Priority.URGENT)
        self.speaker.submit(req)

        # Fast forward
        self.speaker.tick()
        self.assertIn("Timer done.", self.delivered_spoken)
        # Store should now be empty after delivery callback
        self.assertEqual(len(self.store.list()), 0)

    def test_battery_watcher_integration(self):
        readings = [(15, False)]
        watcher = BatteryWatcher(lambda: readings[0], self.speaker)

        watcher.tick()
        self.assertEqual(len(self.speaker._pending), 1)
        req = self.speaker._pending[0]
        self.assertEqual(req.key, "battery")
        self.assertEqual(req.priority, Priority.NORMAL)

    def test_background_task_notification(self):
        self.core.notify_task_done("job_42", "File analysis is complete.")
        self.assertEqual(len(self.speaker._pending), 1)
        req = self.speaker._pending[0]
        self.assertEqual(req.key, "task:job_42")
        self.assertEqual(req.priority, Priority.NORMAL)
        self.assertIn("File analysis is complete.", req.texts["english"])
