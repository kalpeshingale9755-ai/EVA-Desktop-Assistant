"""EVA HUD window: JARVIS-style interface with the EVA orb in the centre.

Layout: header on top, left column (System, Status, Last task), orb in the middle,
right column (Transcript, Activity), input bar at the bottom.

This widget only SHOWS things. EVA Core decides everything; call the methods
below from Core / the state manager / the logger.
"""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QRadialGradient
from PySide6.QtWidgets import (
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from eva.common.config import Config, load_config
from eva.common.logging_setup import get_logger
from eva.ui.orb import OrbWidget
from eva.ui.orb_voice_bridge import OrbVoiceBridge

log = get_logger("eva.hud")

from . import theme as T
from .panels import ActivityPanel, InputBar, LastTaskPanel, StatusPanel, SystemPanel, TranscriptPanel

# True: the orb page is transparent so the HUD background shows through.
# If the orb area shows a solid box on your machine, set this to False.
ORB_TRANSPARENT = True

HEADER_TITLE = "E . V . A ."
HEADER_SUBTITLE = "PERSONAL AI ASSISTANT"

STATE_LABELS = {
    "BACKGROUND": "ONLINE",
    "WAKING": "WAKING",
    "LISTENING": "LISTENING",
    "PROCESSING": "PROCESSING",
    "EXECUTING": "EXECUTING",
    "RESPONDING": "RESPONDING",
    "ERROR": "ERROR",
}


class HudWindow(QWidget):
    submitted = Signal(str)  # text typed in the input bar

    def __init__(self, parent: QWidget | None = None, config: Config | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("EVA")
        self.setMinimumSize(1000, 640)
        self.resize(1280, 760)
        self.config = config or load_config()

        self.system = SystemPanel()
        self.status = StatusPanel()
        self.last_task = LastTaskPanel()
        self.transcript = TranscriptPanel()
        self.activity = ActivityPanel()
        self.input_bar = InputBar()

        use_character = bool(getattr(self.config, "use_3d_character", True))
        if use_character:
            try:
                from eva.ui.character_view import CharacterView
                self.orb = CharacterView(self)
            except Exception as exc:
                log.warning("Could not load CharacterView, falling back to OrbWidget: %s", exc)
                self.orb = OrbWidget(self, transparent=ORB_TRANSPARENT)
        else:
            self.orb = OrbWidget(self, transparent=ORB_TRANSPARENT)

        self.orb.setMinimumSize(300, 300)
        self.voice_bridge = OrbVoiceBridge(self.orb, self)

        self.state_label = QLabel("ONLINE")
        self.state_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.state_label.setFont(T.mono(12, 8))
        glow = QGraphicsDropShadowEffect(self.state_label)
        glow.setColor(T.ACCENT_MID)
        glow.setBlurRadius(16)
        glow.setOffset(0, 0)
        self.state_label.setGraphicsEffect(glow)

        left = QVBoxLayout()
        left.setSpacing(14)
        left.addWidget(self.system, 3)
        left.addWidget(self.status, 2)
        left.addWidget(self.last_task, 3)

        center = QVBoxLayout()
        center.setSpacing(4)
        center.addWidget(self.orb, 1)
        center.addWidget(self.state_label)

        right = QVBoxLayout()
        right.setSpacing(14)
        right.addWidget(self.transcript, 3)
        right.addWidget(self.activity, 2)

        body = QHBoxLayout()
        body.setSpacing(18)
        body.addLayout(left, 22)
        body.addLayout(center, 50)
        body.addLayout(right, 28)

        root = QVBoxLayout(self)
        root.setContentsMargins(30, 78, 30, 24)
        root.setSpacing(14)
        root.addLayout(body, 1)
        root.addWidget(self.input_bar)

        self.input_bar.submitted.connect(self.submitted)
        self.set_state("BACKGROUND")
        self.set_mode("COMMAND_MODE")

    # ------------------------------------------------------------------ API
    def set_state(self, state) -> None:
        """BACKGROUND / WAKING / LISTENING / PROCESSING / EXECUTING / RESPONDING / ERROR (name or enum)."""
        key = str(getattr(state, "name", state)).upper()
        if hasattr(self, "_current_state") and self._current_state == key:
            return
        self._current_state = key
        text = STATE_LABELS.get(key, key)
        color = T.RED if key == "ERROR" else T.ACCENT
        self.state_label.setText(text)
        self.state_label.setStyleSheet("color:%s;background:transparent;" % T.hexcolor(color))
        self.status.set_value("STATE", text, color)
        if hasattr(self.orb, "set_state"):
            self.orb.set_state(key)

    def set_mode(self, mode) -> None:
        """COMMAND_MODE or CONVERSATION_MODE (name or enum)."""
        key = str(getattr(mode, "name", mode)).upper()
        self.status.set_value("MODE", key.replace("_", " "))
        if hasattr(self.orb, "set_mode"):
            self.orb.set_mode("conversation" if "CONV" in key else "command")

    def add_transcript(self, role: str, text: str) -> None:
        """role: 'user' for what you said, 'eva' for what EVA answered."""
        self.transcript.add(role, text)

    def log_activity(self, text: str, level: str = "info") -> None:
        """level: info / ok / warn / error."""
        self.activity.log(text, level)

    def set_last_task(self, task: str, outcome: str) -> None:
        """outcome: SUCCESS / FAILED / TIMEOUT / PARTIAL / UNKNOWN."""
        from datetime import datetime

        key = str(getattr(outcome, "name", outcome)).upper()
        self.last_task.set_value("TASK", task)
        self.last_task.set_value("RESULT", key, T.OUTCOME_COLORS.get(key, T.TEXT))
        self.last_task.set_value("AT", datetime.now().strftime("%H:%M:%S"), T.TEXT_DIM)

    def set_input_hint(self, text: str) -> None:
        self.input_bar.set_hint(text)

    def set_speaking(self, speaking: bool) -> None:
        self.orb.set_speaking(speaking)

    def set_voice_level(self, level: float | None) -> None:
        self.orb.set_voice_level(level)

    def poke(self) -> None:
        """Resets character sleep timer."""
        if hasattr(self.orb, "poke"):
            self.orb.poke()

    def sleep_now(self) -> None:
        """Puts character to sleep immediately."""
        if hasattr(self.orb, "sleep_now"):
            self.orb.sleep_now()

    def raise_hand(self) -> None:
        if hasattr(self.orb, "raise_hand"):
            self.orb.raise_hand()

    # ------------------------------------------------------------- painting
    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        cx, cy = w * 0.5, h * 0.48
        radius = math.hypot(max(cx, w - cx), max(cy, h - cy))
        g = QRadialGradient(QPointF(cx, cy), radius)
        g.setColorAt(0.0, QColor("#0e3b3d"))
        g.setColorAt(0.45, QColor("#061c1e"))
        g.setColorAt(1.0, QColor("#020a0b"))
        p.fillRect(self.rect(), g)

        p.setPen(QPen(T.alpha(T.ACCENT, 9), 1))
        for x in range(0, w, 48):
            p.drawLine(x, 0, x, h)
        for y in range(0, h, 48):
            p.drawLine(0, y, w, y)
        p.setPen(QPen(T.alpha(T.ACCENT, 34), 1))
        p.drawLine(0, int(h * 0.2), w, int(h * 0.2))

        p.setPen(QPen(T.alpha(T.ACCENT, 70), 1))
        for i in range(0, 22):
            x = w * 0.5 - 330 - i * 14
            p.drawLine(QPointF(x, 12), QPointF(x, 12 + (6 if i % 4 == 0 else 3)))
            x2 = w * 0.5 + 330 + i * 14
            p.drawLine(QPointF(x2, 12), QPointF(x2, 12 + (6 if i % 4 == 0 else 3)))

        p.setFont(T.mono(20, 10))
        p.setPen(T.ACCENT)
        p.drawText(QRectF(0, 18, w, 34), Qt.AlignmentFlag.AlignCenter, HEADER_TITLE)
        p.setFont(T.mono(8, 4))
        p.setPen(T.TEXT_DIM)
        p.drawText(QRectF(0, 52, w, 16), Qt.AlignmentFlag.AlignCenter, HEADER_SUBTITLE)

        arm = 38
        inset = 12
        p.setPen(QPen(T.alpha(T.ACCENT, 220), 2))
        for x, y, dx, dy in (
            (inset, inset, 1, 1),
            (w - inset, inset, -1, 1),
            (inset, h - inset, 1, -1),
            (w - inset, h - inset, -1, -1),
        ):
            p.drawLine(QPointF(x, y), QPointF(x + dx * arm, y))
            p.drawLine(QPointF(x, y), QPointF(x, y + dy * arm))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(T.AMBER)
        for x, y in ((inset + 8, inset + 8), (w - inset - 8, inset + 8), (inset + 8, h - inset - 8), (w - inset - 8, h - inset - 8)):
            p.drawEllipse(QPointF(x, y), 2.5, 2.5)
