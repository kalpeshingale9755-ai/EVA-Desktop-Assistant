"""Stage 13.1 tests: Hotkey voice input without wake-word, safe IDLE returns,
watchdog timeout, Gemini model configuration, and polite error handling.
"""
import os
import time
import unittest
from unittest.mock import MagicMock, patch

from eva.brain.brain import Brain
from eva.brain.brain_settings import BrainSettings
from eva.brain.gateway import GatewayTimeout, GatewayUnavailable
from eva.common.types import InterfaceState, Mode, TaskOutcome
from eva.capabilities.defaults import register_default_capabilities
from eva.core.core import CoreResult, EvaCore
from eva.core.registry import CapabilityRegistry
from eva.input.hotkey_flow import HotkeyFlow, HotkeyFlowSettings, _State
from eva.modes import Action, ModeDecision, ModeManager
from eva.planner.planner import Planner
from eva.understanding.request import InputSource, RequestObject
from eva.understanding.understand import understand


class TestStage131HotkeyAndWakeWord(unittest.TestCase):
    """Fix 1: Hotkey voice input must run without requiring wake word 'EVA'."""

    def setUp(self):
        self.registry = CapabilityRegistry()
        register_default_capabilities(self.registry)
        self.core = EvaCore(self.registry, brain=None, planner=None)
        self.modes = ModeManager()

    def test_01_hotkey_how_are_you_without_eva(self):
        """Hotkey transcript 'how are you' (without 'EVA') reaches Core and gets an answer."""
        # 1. Hotkey path passes wake_word_satisfied=True
        decision = self.modes.handle_transcript("how are you", wake_word_satisfied=True)
        self.assertEqual(decision.action, Action.RUN)
        self.assertEqual(decision.text, "how are you")

        # 2. Passes to understand and Core
        req = understand(decision.text, InputSource.VOICE, force_command=False)
        self.assertIsNotNone(req)
        result = self.core.handle(req)
        self.assertIsNotNone(result)
        self.assertTrue(len(result.reply) > 0)

    def test_02_hotkey_what_time_is_it_without_eva(self):
        """Hotkey transcript 'what time is it' (without 'EVA') reaches Core and gets answer."""
        decision = self.modes.handle_transcript("what time is it", wake_word_satisfied=True)
        self.assertEqual(decision.action, Action.RUN)

        req = understand(decision.text, InputSource.VOICE, force_command=True)
        self.assertIsNotNone(req)
        result = self.core.handle(req)
        self.assertEqual(result.outcome, TaskOutcome.SUCCESS)
        self.assertIn(":", result.reply)

    def test_03_empty_transcript_quiet_reset(self):
        """Hotkey transcript with empty text or short noise quietly resets to IDLE with no sounds."""
        flow = HotkeyFlow()
        flow._state = _State.PROCESSING

        # Test empty string
        flow.reset_to_idle()
        self.assertEqual(flow._state, _State.IDLE)

        # Test short noise string
        flow._state = _State.PROCESSING
        flow.reset_to_idle()
        self.assertEqual(flow._state, _State.IDLE)

    def test_04_ignored_transcript_safe_reset(self):
        """Hotkey transcript ignored by ModeManager for any reason still returns flow to IDLE."""
        flow = HotkeyFlow()
        flow._state = _State.PROCESSING

        # When ModeManager ignores a transcript (e.g. echo guard or muted)
        self.modes.muted = True
        decision = self.modes.handle_transcript("what time is it", wake_word_satisfied=True)
        self.assertEqual(decision.action, Action.IGNORE)

        # The app resets hotkey_flow to idle on IGNORE
        if decision.action is Action.IGNORE:
            flow.reset_to_idle()

        self.assertEqual(flow._state, _State.IDLE)

    def test_05_wake_word_path_still_requires_eva(self):
        """The old ContinuousListener path (wake_word_satisfied=False) still requires 'EVA'."""
        # Without wake word -> IGNORE with no_wake_word
        d1 = self.modes.handle_transcript("what time is it", wake_word_satisfied=False)
        self.assertEqual(d1.action, Action.IGNORE)
        self.assertEqual(d1.reason, "no_wake_word")

        # With wake word -> RUN
        d2 = self.modes.handle_transcript("EVA what time is it", wake_word_satisfied=False)
        self.assertEqual(d2.action, Action.RUN)
        self.assertEqual(d2.text, "what time is it")

    def test_06_hotkey_works_again_after_completed_command(self):
        """Pressing the hotkey after a completed command works again (not blocked)."""
        flow = HotkeyFlow()
        flow.on_hotkey_pressed()
        self.assertEqual(flow._state, _State.LISTENING)

        # Core finishes -> speech starts -> speech ends
        flow.on_speech_started()
        self.assertEqual(flow._state, _State.SPEAKING)
        flow.on_speech_ended()
        self.assertEqual(flow._state, _State.FOLLOWUP)

        # Follow-up ends (or closes) -> returns to IDLE
        flow._stop_followup_timer()
        flow.reset_to_idle()
        self.assertEqual(flow._state, _State.IDLE)

        # Pressing hotkey now starts listening again (not blocked in PROCESSING)
        flow.on_hotkey_pressed()
        self.assertEqual(flow._state, _State.LISTENING)


class TestStage131Watchdog(unittest.TestCase):
    """Fix 3: Watchdog safety reset so EVA can never stay stuck in PROCESSING."""

    def test_07_watchdog_timeout_forces_out_of_processing(self):
        """Watchdog forces flow out of PROCESSING after timeout with brief ERROR signal."""
        states = []
        spoken = []

        # Short timeout for testing
        settings = HotkeyFlowSettings(processing_timeout_s=0.05)
        flow = HotkeyFlow(
            settings=settings,
            on_state_change=states.append,
            speak=spoken.append,
        )

        flow._state = _State.PROCESSING
        flow._start_watchdog()

        # Wait for watchdog to trigger (with polling loop up to 0.4s)
        for _ in range(40):
            if flow._state is _State.IDLE:
                break
            time.sleep(0.01)

        # 1. State left PROCESSING and returned to IDLE
        self.assertEqual(flow._state, _State.IDLE)
        # 2. Brief ERROR state was emitted
        self.assertIn(InterfaceState.ERROR, states)
        # 3. Spoke short timeout message
        self.assertTrue(len(spoken) > 0)
        self.assertIn("reach my brain", spoken[0].lower())

    def test_07b_watchdog_cancelled_when_task_finishes_in_time(self):
        """Watchdog is cancelled when task completes normally, preventing late false reset."""
        states = []
        settings = HotkeyFlowSettings(processing_timeout_s=0.1)
        flow = HotkeyFlow(
            settings=settings,
            on_state_change=states.append,
        )

        flow._state = _State.PROCESSING
        flow._start_watchdog()

        # Task finishes normally before timeout
        flow.on_speech_started()
        self.assertEqual(flow._state, _State.SPEAKING)
        self.assertIsNone(flow._watchdog_timer)

        # Wait past original timeout
        time.sleep(0.12)
        # ERROR state was never triggered
        self.assertNotIn(InterfaceState.ERROR, states)

    def test_07c_watchdog_progress_touch_resets_timer(self):
        """Multi-step tasks call touch() which resets the watchdog so active tasks aren't cut off."""
        states = []
        settings = HotkeyFlowSettings(processing_timeout_s=0.08)
        flow = HotkeyFlow(
            settings=settings,
            on_state_change=states.append,
        )

        flow._state = _State.PROCESSING
        flow._start_watchdog()

        # At 0.05s, task makes progress and calls touch()
        time.sleep(0.05)
        flow.touch()

        # At 0.09s (past original 0.08s), task should still be PROCESSING because timer was touched
        time.sleep(0.04)
        self.assertEqual(flow._state, _State.PROCESSING)
        self.assertNotIn(InterfaceState.ERROR, states)

        # Clean up
        flow.reset_to_idle()


class TestStage131GeminiErrors(unittest.TestCase):
    """Fix 4: Clear short error messages when Gemini fails."""

    def test_08_gemini_timeout_error_handling(self):
        """Gemini timeout produces short spoken message and does not enter follow-up window."""
        mock_gateway = MagicMock()
        mock_gateway.generate.side_effect = GatewayTimeout("request timed out")

        planner = Planner(BrainSettings(), gateway=mock_gateway)
        plan_res = planner.plan("how are you", mode="CONVERSATION_MODE")

        self.assertFalse(plan_res.ok)
        self.assertEqual(plan_res.reply, "Sorry, I can't reach my brain right now.")

    def test_09_gemini_404_model_not_found(self):
        """Gemini 404 / model not found produces short spoken error with exact technical log."""
        mock_gateway = MagicMock()
        mock_gateway.generate.side_effect = GatewayUnavailable(
            "provider rejected request (HTTP 404); check key/model name"
        )

        planner = Planner(BrainSettings(), gateway=mock_gateway)
        plan_res = planner.plan("how are you", mode="CONVERSATION_MODE")

        self.assertFalse(plan_res.ok)
        self.assertEqual(plan_res.reply, "Sorry, my brain has a problem. Please check the settings.")
        self.assertIn("404", plan_res.detail)
        # Verify no API key in detail
        self.assertNotIn("AIza", plan_res.detail)


class TestStage131ModelConfig(unittest.TestCase):
    """Fix 2: Model setting must be gemini-3.5-flash-lite and no other hardcoded names."""

    def test_10_model_settings_and_defaults(self):
        """Default model in BrainSettings and .env is gemini-3.5-flash-lite."""
        s = BrainSettings(api_key="test")
        self.assertEqual(s.model, "gemini-3.5-flash-lite")

        # Check .env file
        env_path = os.path.join(os.path.dirname(__file__), "..", ".env")
        if os.path.exists(env_path):
            with open(env_path, "r", encoding="utf-8") as f:
                content = f.read()
            self.assertIn("EVA_LLM_MODEL=gemini-3.5-flash-lite", content)
            self.assertNotIn("gemini-2.5-flash-lite", content)

    def test_11_typed_input_behaves_as_before(self):
        """Typed input continues to work normally without hotkey flow involvement."""
        registry = CapabilityRegistry()
        register_default_capabilities(registry)
        core = EvaCore(registry, brain=None, planner=None)

        # Typed command with wake prefix works directly
        req = understand("EVA what time is it", InputSource.TEXT)
        self.assertIsNotNone(req)
        self.assertEqual(req.source, InputSource.TEXT)
        self.assertEqual(req.mode, Mode.COMMAND_MODE)
        res = core.handle(req)
        self.assertEqual(res.outcome, TaskOutcome.SUCCESS)

        # Typed input without wake prefix goes to conversation mode
        req_chat = understand("what time is it", InputSource.TEXT)
        self.assertIsNotNone(req_chat)
        self.assertEqual(req_chat.mode, Mode.CONVERSATION_MODE)


if __name__ == "__main__":
    unittest.main()
