"""EVA 3D Character View (Update 1).

Replaces the orb widget with the 3D robot character in character.html.
Exposes public API:
  - set_state(state): BACKGROUND, WAKING, LISTENING, PROCESSING, EXECUTING, RESPONDING, ERROR
  - set_mode(mode): "command" or "conversation"
  - set_speaking(speaking): True/False (driven by real voice playback)
  - set_voice_level(level): 0.0 .. 1.0 or None
  - raise_hand(): wave / hand raise animation
  - poke(): resets 60s sleep timer
  - set_sleep_after(seconds): custom idle timeout
  - sleep_now(): immediate sleep look
  - woke_by_touch: Qt Signal emitted when character is tapped/clicked while asleep
"""
from __future__ import annotations

import json
import os
from pathlib import Path

# Chromium flags for restricted / low-spec graphics drivers
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--no-sandbox --ignore-gpu-blocklist --enable-webgl-software-rendering")

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView

HTML = Path(__file__).resolve().parent / "character" / "character.html"


class _CharacterPage(QWebEnginePage):
    woke_by_touch = Signal()

    def javaScriptConsoleMessage(self, level, message, line, source) -> None:
        if message == "EVA_EVENT:woke_by_touch":
            self.woke_by_touch.emit()
            return
        try:
            super().javaScriptConsoleMessage(level, message, line, source)
        except Exception:
            pass


class CharacterView(QWebEngineView):
    """EVA's 3D character. Same public methods as the classic orb widget."""
    woke_by_touch = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        page = _CharacterPage(self)
        self.setPage(page)
        page.woke_by_touch.connect(self.woke_by_touch)

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.page().setBackgroundColor(QColor(0, 0, 0, 0))   # transparent page
        s = self.settings()
        s.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
        s.setAttribute(QWebEngineSettings.WebAttribute.WebGLEnabled, True)

        self._ready = False
        self._queue: list[str] = []
        self._state = None
        self._timer = QTimer(self)

        self.loadFinished.connect(self._on_loaded)
        url = QUrl.fromLocalFile(str(HTML))
        url.setQuery("clean")                                 # hides title/buttons
        self.load(url)

    def _on_loaded(self, ok: bool) -> None:
        self._ready = ok
        for js in self._queue:
            self.page().runJavaScript(js)
        self._queue.clear()

    def _run(self, js: str) -> None:
        if self._ready:
            self.page().runJavaScript(js)
        else:
            self._queue.append(js)

    def showEvent(self, event) -> None:
        self._timer.start()
        super().showEvent(event)

    def hideEvent(self, event) -> None:
        self._timer.stop()
        super().hideEvent(event)

    # ---- public API (same method names as the orb) ----
    def set_state(self, state: str | object) -> None:
        """BACKGROUND WAKING LISTENING PROCESSING EXECUTING RESPONDING ERROR."""
        if self._state == state:
            return
        self._state = state
        state_str = getattr(state, "name", str(state)).upper()
        self._run(f"eva.setState({json.dumps(state_str)})")

    def set_mode(self, mode: str | object) -> None:
        """Set 'command' or 'conversation' mode."""
        mode_str = getattr(mode, "value", str(mode)).lower()
        mode_arg = "conversation" if "conv" in mode_str else "command"
        self._run(f"eva.setMode({json.dumps(mode_arg)})")

    def set_speaking(self, speaking: bool) -> None:
        """Tell the character whether EVA is speaking."""
        self._run(f"eva.setSpeaking({'true' if speaking else 'false'})")

    def set_voice_level(self, level: float | None) -> None:
        """0.0 to 1.0 (loudness of voice audio) or None."""
        if level is None:
            self._run("eva.setVoiceLevel(0)")
        else:
            lvl = max(0.0, min(1.0, float(level)))
            self._run(f"eva.setVoiceLevel({lvl:.3f})")

    def raise_hand(self) -> None:
        """Raise hand / wave animation."""
        self._run("eva.raiseHand()")

    def poke(self) -> None:
        """'something happened', resets the 60 s sleep timer."""
        self._run("eva.poke()")

    def set_sleep_after(self, seconds: int) -> None:
        """Configure idle seconds before character sleeps."""
        self._run(f"eva.setSleepAfter({int(seconds)})")

    def sleep_now(self) -> None:
        """e.g. when user says 'go to sleep'."""
        self._run("eva.sleepNow()")
