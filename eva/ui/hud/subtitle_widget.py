"""Stage 11b - Qt side of the subtitle line (thin glue; the logic is in subtitle_model.py).

    bar = SubtitleBar()                      # put it in the HUD layout, above the input bar / below the orb
    bridge = SubtitleBridge(bar)
    # speech thread (any thread):
    bridge.speaking_started(text)            # from ResponseEngine(on_text=...)
    bridge.speaking_finished()               # when the speech has finished (end of the blocking speak wrapper)
"""
from __future__ import annotations

from PySide6.QtCore import QObject, QTimer, Qt, Signal, Slot
from PySide6.QtWidgets import QGraphicsOpacityEffect, QLabel

from eva.ui.hud.subtitle_model import SubtitleModel

TICK_MS = 40


class SubtitleBar(QLabel):
    def __init__(self, parent=None, color: str = "#3ff6f6", font_family: str = "Consolas", point_size: int = 13):
        super().__init__("", parent)
        self.setAlignment(Qt.AlignCenter)
        self.setWordWrap(True)
        self.setStyleSheet(f"color: {color}; font-family: '{font_family}'; font-size: {point_size}pt; "
                           f"background: transparent; padding: 4px 24px;")
        self.setMinimumHeight(int(point_size * 3.2))
        self._fx = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self._fx)
        self._fx.setOpacity(0.0)

    def set_snapshot(self, text: str, opacity: float) -> None:
        if self.text() != text:
            self.setText(text)
        self._fx.setOpacity(max(0.0, min(1.0, opacity)))


class SubtitleBridge(QObject):
    _started = Signal(str)
    _finished = Signal()

    def __init__(self, bar: SubtitleBar, model: SubtitleModel = None, parent=None):
        super().__init__(parent)
        self._bar = bar
        self._model = model or SubtitleModel()
        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._tick)
        self._started.connect(self._on_started)       # signals carry the call to the UI thread safely
        self._finished.connect(self._on_finished)

    # call from any thread
    def speaking_started(self, text: str, source: str = "") -> None:
        self._started.emit(text)

    def speaking_finished(self) -> None:
        self._finished.emit()

    @Slot(str)
    def _on_started(self, text: str) -> None:
        self._model.start(text)
        if not self._timer.isActive():
            self._timer.start()
        self._tick()

    @Slot()
    def _on_finished(self) -> None:
        self._model.finish()

    def _tick(self) -> None:
        text, opacity = self._model.snapshot()
        self._bar.set_snapshot(text, opacity)
        if not self._model.active:
            self._timer.stop()
