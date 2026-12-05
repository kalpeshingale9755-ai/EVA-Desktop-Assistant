"""Stage 13 integration tests: Hotkey voice flow, silent follow-up, and offline STT fallback."""
import os
import time
import unittest
from unittest.mock import MagicMock, patch

from eva.common.types import InterfaceState, Mode, TaskOutcome
from eva.capabilities.defaults import register_default_capabilities
from eva.core.core import EvaCore
from eva.core.registry import CapabilityRegistry
from eva.input.hotkey_flow import HotkeyFlow, HotkeyFlowSettings
from eva.input.offline_stt import VoskEngine, is_network_error
from eva.input.speech_to_text import SttError, Transcript
from eva.modes import Action, ModeManager
from eva.understanding.request import InputSource, RequestObject
from eva.understanding.understand import understand


class Stage13IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.registry = CapabilityRegistry()
        register_default_capabilities(self.registry)
        self.core = EvaCore(self.registry, brain=None, planner=None)
        self.modes = ModeManager()

    def test_hotkey_flow_to_core_pipeline(self):
        """Simulate hotkey press -> speech recognized -> EvaCore handles -> result ready."""
        delivered_transcripts = []
        state_history = []

        flow = HotkeyFlow(
            settings=HotkeyFlowSettings(followup_seconds=0.1),
            on_transcript=delivered_transcripts.append,
            on_state_change=state_history.append,
            stop_speaker=lambda: None,
        )

        # Simulate hotkey press
        flow.on_hotkey_pressed()
        self.assertIn(InterfaceState.LISTENING, state_history)

        # Simulate heard command
        transcript = "EVA what time is it"
        d = self.modes.handle_transcript(transcript)
        self.assertEqual(d.action, Action.RUN)

        req = understand(d.text, InputSource.VOICE, force_command=True)
        self.assertIsNotNone(req)
        result = self.core.handle(req)

        self.assertEqual(result.outcome, TaskOutcome.SUCCESS)
        self.assertIn(":", result.reply)

        # Simulate EVA speaking the reply
        flow.on_speech_started()
        self.assertIn(InterfaceState.RESPONDING, state_history)

        # Speech finishes -> follow-up window starts (LISTENING pose, silent)
        flow.on_speech_ended()
        self.assertEqual(flow._state.value, "FOLLOWUP")

    def test_offline_fallback_pipeline(self):
        """When online STT fails due to network, offline fallback is used and passed to core."""
        delivered_transcripts = []

        flow = HotkeyFlow(
            settings=HotkeyFlowSettings(followup_seconds=0.1),
            on_transcript=delivered_transcripts.append,
        )

        import numpy as np
        fake_audio = np.zeros(16000, dtype="float32")

        with patch("eva.input.hotkey_flow.GoogleEngine") as MockGoogle, \
             patch.object(flow._offline, "transcribe",
                          return_value=Transcript("what time is it", 0.8)) as mock_vosk:

            MockGoogle.return_value.transcribe.side_effect = SttError(
                "Google speech could not be reached: WinError 10060 connection timed out"
            )

            res = flow._transcribe_with_fallback(fake_audio)
            self.assertEqual(res.text, "what time is it")
            self.assertTrue(flow.is_offline)
            mock_vosk.assert_called_once()

        # Handle in Core with offline=True
        req = understand(res.text, InputSource.VOICE, force_command=True, offline=flow.is_offline)
        self.assertTrue(req.offline)
        result = self.core.handle(req)
        self.assertEqual(result.outcome, TaskOutcome.SUCCESS)

    def test_offline_web_command_rejected_politely(self):
        """Web search or internet command in offline mode returns short 'no internet' reply."""
        flow = HotkeyFlow()
        flow.is_offline = True

        req = understand("search for marathi songs", InputSource.VOICE, force_command=True, offline=flow.is_offline)
        self.assertTrue(req.offline)

        result = self.core.handle(req)
        self.assertEqual(result.outcome, TaskOutcome.FAILED)
        self.assertEqual(result.reason, "no_internet")
        self.assertIn("no internet", result.reply.lower())

    def test_silent_followup_no_spoken_prompt(self):
        """Follow-up window does NOT produce 'anything else boss' prompt."""
        # Ensure no prompt action with spoken follow-up words
        d = self.modes.handle_transcript("")
        self.assertNotEqual(d.action, Action.PROMPT)

    def test_hotkey_barge_in_stops_speech(self):
        """Pressing hotkey while EVA is speaking stops speaker and switches to listening."""
        stopped = []
        flow = HotkeyFlow(stop_speaker=lambda: stopped.append(True))
        flow._state = flow._state.__class__.SPEAKING

        with patch("eva.input.hotkey_flow.record_until_silence"):
            flow.on_hotkey_pressed()

        self.assertTrue(stopped)
        self.assertEqual(flow._state.value, "LISTENING")


if __name__ == "__main__":
    unittest.main()
