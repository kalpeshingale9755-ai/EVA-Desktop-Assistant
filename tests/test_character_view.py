import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from PySide6.QtWidgets import QApplication

from eva.common.config import Config
from eva.common.types import InterfaceState, Mode
from eva.ui.character_view import CharacterView, HTML

# Ensure QApplication exists for widget testing
_app = QApplication.instance() or QApplication([])


class CharacterAssetTests(unittest.TestCase):
    def test_character_files_exist(self):
        self.assertTrue(HTML.exists(), f"Missing {HTML}")
        three_js = HTML.parent / "three.min.js"
        self.assertTrue(three_js.exists(), f"Missing {three_js}")
        self.assertGreater(three_js.stat().st_size, 100000, "three.min.js is unexpectedly small")

    def test_character_html_contains_eva_api(self):
        content = HTML.read_text(encoding="utf-8")
        self.assertIn("window.eva", content)
        self.assertIn("setState", content)
        self.assertIn("setMode", content)
        self.assertIn("setSpeaking", content)
        self.assertIn("setVoiceLevel", content)
        self.assertIn("raiseHand", content)
        self.assertIn("poke", content)
        self.assertIn("setSleepAfter", content)
        self.assertIn("sleepNow", content)
        self.assertIn("EVA_EVENT:woke_by_touch", content)
        self.assertIn("three.min.js", content)


class CharacterViewLogicTests(unittest.TestCase):
    def setUp(self):
        self.view = CharacterView()
        self.calls = []
        self.view._run = self.calls.append

    def test_set_state(self):
        self.view.set_state("LISTENING")
        self.assertIn('eva.setState("LISTENING")', self.calls[-1])

        self.view.set_state(InterfaceState.WAKING)
        self.assertIn('eva.setState("WAKING")', self.calls[-1])
        self.assertEqual(self.view._state, InterfaceState.WAKING)

        self.view.set_state(InterfaceState.ERROR)
        self.assertIn('eva.setState("ERROR")', self.calls[-1])

    def test_set_state_responding_does_not_call_set_speaking(self):
        self.view.set_state("RESPONDING")
        self.assertIn('eva.setState("RESPONDING")', self.calls[-1])
        # Ensure setSpeaking is not in the generated JS call
        self.assertNotIn("setSpeaking", self.calls[-1])

    def test_set_state_duplicate_ignored(self):
        self.view.set_state("BACKGROUND")
        count = len(self.calls)
        self.view.set_state("BACKGROUND")
        self.assertEqual(len(self.calls), count, "Duplicate set_state should not resend JS")

    def test_set_mode(self):
        self.view.set_mode("command")
        self.assertIn('eva.setMode("command")', self.calls[-1])

        self.view.set_mode("conversation")
        self.assertIn('eva.setMode("conversation")', self.calls[-1])

        self.view.set_mode(Mode.CONVERSATION_MODE)
        self.assertIn('eva.setMode("conversation")', self.calls[-1])

        self.view.set_mode(Mode.COMMAND_MODE)
        self.assertIn('eva.setMode("command")', self.calls[-1])

    def test_set_speaking(self):
        self.view.set_speaking(True)
        self.assertEqual(self.calls[-1], "eva.setSpeaking(true)")

        self.view.set_speaking(False)
        self.assertEqual(self.calls[-1], "eva.setSpeaking(false)")

    def test_set_voice_level(self):
        self.view.set_voice_level(0.75)
        self.assertEqual(self.calls[-1], "eva.setVoiceLevel(0.750)")

        self.view.set_voice_level(None)
        self.assertEqual(self.calls[-1], "eva.setVoiceLevel(0)")

        self.view.set_voice_level(1.5)  # clamped to 1.0
        self.assertEqual(self.calls[-1], "eva.setVoiceLevel(1.000)")

    def test_raise_hand(self):
        self.view.raise_hand()
        self.assertEqual(self.calls[-1], "eva.raiseHand()")

    def test_poke(self):
        self.view.poke()
        self.assertEqual(self.calls[-1], "eva.poke()")

    def test_set_sleep_after(self):
        self.view.set_sleep_after(60)
        self.assertEqual(self.calls[-1], "eva.setSleepAfter(60)")

    def test_sleep_now(self):
        self.view.sleep_now()
        self.assertEqual(self.calls[-1], "eva.sleepNow()")

    def test_woke_by_touch_signal_on_console_message(self):
        from PySide6.QtWebEngineCore import QWebEnginePage

        touched = []
        self.view.woke_by_touch.connect(lambda: touched.append(True))
        # Simulate console message from WebEngine
        page = self.view.page()
        lvl = QWebEnginePage.JavaScriptConsoleMessageLevel.InfoMessageLevel
        page.javaScriptConsoleMessage(lvl, "EVA_EVENT:woke_by_touch", 1, "test")
        self.assertEqual(len(touched), 1)

        # Unrelated message does not fire signal
        page.javaScriptConsoleMessage(lvl, "some other message", 1, "test")
        self.assertEqual(len(touched), 1)


class HudCharacterSwitchTests(unittest.TestCase):
    def test_hud_uses_character_by_default(self):
        from eva.ui.hud.hud_window import HudWindow
        hud = HudWindow(config=Config(use_3d_character=True))
        self.assertIsInstance(hud.orb, CharacterView)

    def test_hud_uses_orb_when_character_disabled(self):
        from eva.ui.hud.hud_window import HudWindow
        from eva.ui.orb.orb_widget import OrbWidget
        hud = HudWindow(config=Config(use_3d_character=False))
        self.assertIsInstance(hud.orb, OrbWidget)


if __name__ == "__main__":
    unittest.main()
