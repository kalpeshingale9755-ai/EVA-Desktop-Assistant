"""Stage 12b integration tests: personality wiring, context injection, reply shaping, and follow-up."""
import json
import unittest
from pathlib import Path
import tempfile

from eva.brain import Brain, BrainSettings, BrainStatus, default_specs
from eva.brain.gateway import BaseGateway, with_history
from eva.common.types import Mode, TaskOutcome
from eva.core.core import EvaCore, CoreResult
from eva.memory.habits import HabitTracker
from eva.memory.memory_store_v2 import MemoryStoreV2
from eva.memory.session_history import SessionHistory
from eva.memory.typed_memory_assistant import TypedMemoryAssistant
from eva.modes import ModeManager
from eva.personality import (
    PersonalityEngine,
    PersonalitySettings,
    TurnPlan,
    reply_expects_answer,
    shape_reply,
)
from eva.planner import Planner, web_specs
from eva.understanding.request import InputSource, RequestObject


class FakeGateway(BaseGateway):
    def __init__(self, reply=None, error=None):
        self.reply = reply or {"kind": "chat", "steps": [], "confidence": 1.0, "reply": "Hello."}
        self.error = error
        self.calls = []

    def generate(self, system_prompt, messages):
        self.calls.append((system_prompt, messages))
        if self.error:
            raise self.error
        return self.reply if isinstance(self.reply, str) else json.dumps(self.reply)


class Stage12bIntegrationTests(unittest.TestCase):
    def test_personality_engine_providers_wired_to_stores(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            history = SessionHistory()
            history.record("what is Paris?", "Paris is the capital of France.", "CONVERSATION_MODE")

            mem_store = MemoryStoreV2(path=tmp_path / "mem.json", v1_path=tmp_path / "v1.json")
            from eva.memory.memory_model import MemoryItem
            mem_store.add(MemoryItem(type="fact", subject="coffee", statement="User loves black coffee", raw="I love black coffee"))

            hab_tracker = HabitTracker(path=tmp_path / "habits.json")
            # Fake a habit in tracker
            hab_data = {
                "version": 1,
                "counters": {
                    "open_app:notepad": {
                        "kind": "app",
                        "name": "Notepad",
                        "count": 10,
                        "days": ["2026-05-01", "2026-05-02", "2026-05-03"],
                        "buckets": {"morning": 10},
                        "daytype": {"weekday": 10},
                        "last_seen": "2026-05-03",
                    }
                }
            }
            hab_tracker._write(hab_data)

            engine = PersonalityEngine(
                session_turns=lambda limit: [(m["role"], m["content"]) for m in history.messages()],
                recall=lambda q, limit: [item.statement for _, item in mem_store.find(q, limit=limit)],
                habits=lambda limit: [h.sentence() for h in hab_tracker.habits()[:limit]],
            )

            # Test conversation chat plan
            plan = engine.prepare("tell me about coffee", "conversation")
            self.assertEqual(plan.mode, "conversation")
            self.assertIn("Recent conversation:", plan.context_text)
            self.assertIn("User loves black coffee", plan.context_text)
            self.assertTrue(len(plan.persona_block) > 0)

    def test_with_history_gateway_injection(self):
        engine = PersonalityEngine(
            session_turns=lambda limit: [("User", "earlier question"), ("EVA", "earlier answer")],
            recall=lambda q, limit: ["Fact A", "Fact B"],
            habits=lambda limit: ["Habit 1"],
        )
        plan = engine.prepare("hello there", "conversation")

        system_base = "You are EVA. Return JSON."
        prompt, messages = with_history(system_base, "hello there", plan=plan)

        # 1. persona_block appended to END of system prompt
        self.assertTrue(prompt.startswith(system_base))
        self.assertIn(plan.persona_block, prompt)
        self.assertIn("LATEST", prompt)  # with_note added

        # 2. context_text prepended to user message
        self.assertEqual(len(messages), 1)
        role, content = messages[0]
        self.assertEqual(role, "user")
        self.assertTrue(content.startswith(plan.context_text))
        self.assertTrue(content.endswith("hello there"))

    def test_core_with_personality_reply_shaping(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            gateway = FakeGateway(reply={
                "kind": "chat",
                "reply": "Sentence one. Sentence two. Sentence three. Sentence four. Sentence five.",
                "steps": [],
                "confidence": 1.0,
            })
            planner = Planner(settings=BrainSettings(api_key="k"), gateway=gateway)
            mem_store = MemoryStoreV2(path=tmp_path / "mem.json", v1_path=tmp_path / "v1.json")
            mem = TypedMemoryAssistant(mem_store)
            hab = HabitTracker(path=tmp_path / "habits.json")
            engine = PersonalityEngine()
            core = EvaCore(planner=planner, memory=mem, habits=hab, personality=engine)

            req = RequestObject(
                raw_text="what time is it?",
                clean_text="what time is it?",
                source=InputSource.TEXT,
                mode=Mode.COMMAND_MODE,
            )
            res = core.handle(req)

            # In command mode, personality shapes reply to max 1-2 sentences
            self.assertIsNotNone(res.plan)
            self.assertIsNotNone(res.spoken)
            self.assertIsNotNone(res.display)
            self.assertNotEqual(res.spoken, res.display)
            self.assertEqual(res.spoken, "Sentence one. Sentence two.")
            self.assertEqual(res.display, "Sentence one. Sentence two. Sentence three. Sentence four. Sentence five.")
            self.assertEqual(res.remaining, "Sentence three. Sentence four. Sentence five.")

    def test_reply_expects_answer_followup_trigger(self):
        self.assertTrue(reply_expects_answer("Which file would you like to open?"))
        self.assertTrue(reply_expects_answer("क्या आप जारी रखना चाहते हैं?"))
        self.assertFalse(reply_expects_answer("Opened Notepad."))
        self.assertFalse(reply_expects_answer(""))

        # ModeManager follow-up simulation
        modes = ModeManager()
        self.assertEqual(modes.status(), "waiting")

        plan_mode = "command"
        reply = "Do you want me to search YouTube or Google?"
        if plan_mode == "command" and reply_expects_answer(reply):
            modes.expect_followup()

        self.assertEqual(modes.status(), "follow_up")

    def test_provider_warning_logged_gracefully(self):
        def bad_recall(q, limit):
            raise RuntimeError("Database corrupted")

        engine = PersonalityEngine(recall=bad_recall)
        plan = engine.prepare("who am I?", "conversation")
        self.assertTrue(len(plan.warnings) > 0)
        self.assertIn("memory recall unavailable", plan.warnings[0])
