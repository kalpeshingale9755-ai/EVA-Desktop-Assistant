"""EVA orb widget.

Shows the approved EVA orb design (assets/eva_orb.html) inside a Qt widget.
The design is not redrawn in Python, so it stays exactly as designed.

Idle animation runs by itself. The speaking animation is driven from EVA's
real voice using the methods below:

    orb.set_speaking(True/False)      EVA started / stopped talking
    orb.set_voice_level(0.0 .. 1.0)   loudness of EVA's voice, send it often
                                      (about 30 times per second is enough)
    orb.set_voice_level(None)         go back to the built-in test simulation

transparent=True is for use inside the HUD: the page background becomes
transparent (so the HUD background shows through) and the page's own "EVA"
name label is hidden, because the HUD shows its own title and state label.
The orb drawing itself is never touched.
"""
from __future__ import annotations

import os
from pathlib import Path

# Ensure Chromium sandbox flag is present on Windows / restricted environments
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--no-sandbox")

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QColor
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QVBoxLayout, QWidget

ORB_HTML = Path(__file__).resolve().parent / "assets" / "eva_orb.html"

_EMBED_JS = (
    "(function(){"
    "document.documentElement.style.background='transparent';"
    "document.body.style.background='transparent';"
    "var n=document.querySelector('.name');if(n)n.style.display='none';"
    "})();"
)


class OrbWidget(QWidget):
    def __init__(self, parent: QWidget | None = None, transparent: bool = False) -> None:
        super().__init__(parent)
        self._ready = False
        self._queue: list[str] = []
        self._transparent = transparent
        self._state = None
        self._timer = QTimer(self)

        self._view = QWebEngineView(self)
        self._view.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        if transparent:
            self._view.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
            self._view.setStyleSheet("background: transparent;")
            self._view.page().setBackgroundColor(QColor(0, 0, 0, 0))
        self._view.loadFinished.connect(self._on_loaded)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._view)

        self._view.setUrl(QUrl.fromLocalFile(str(ORB_HTML)))

    def set_speaking(self, speaking: bool) -> None:
        self._run(f"window.setEVASpeaking({'true' if speaking else 'false'});")

    def set_voice_level(self, level: float | None) -> None:
        if level is None:
            self._run("window.setEVAVoice();")
            return
        level = max(0.0, min(1.0, float(level)))
        self._run(f"window.setEVAVoice({level:.3f});")

    def set_state(self, state: object = None) -> None:
        self._state = state

    def showEvent(self, event) -> None:
        self._timer.start()
        super().showEvent(event)

    def hideEvent(self, event) -> None:
        self._timer.stop()
        super().hideEvent(event)

    def _on_loaded(self, ok: bool) -> None:
        self._ready = ok
        if ok:
            if self._transparent:
                self._view.page().runJavaScript(_EMBED_JS)
            for js in self._queue:
                self._view.page().runJavaScript(js)
        self._queue.clear()

    def _run(self, js: str) -> None:
        if self._ready:
            self._view.page().runJavaScript(js)
        else:
            self._queue.append(js)
