"""HUD panels: System, Status, Last task, Transcript, Activity terminal, Input bar."""
from __future__ import annotations

import html
from datetime import datetime

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from . import theme as T

try:
    import psutil
except ImportError:  # the System panel then shows "--"
    psutil = None

_SCROLL_QSS = (
    "QScrollBar:vertical{background:transparent;width:6px;margin:0;}"
    "QScrollBar::handle:vertical{background:rgba(63,246,246,90);border-radius:3px;min-height:20px;}"
    "QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0;}"
    "QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical{background:transparent;}"
)


def _label(text: str, color, size: float = 10, spacing: float = 0.0, bold: bool = False) -> QLabel:
    lab = QLabel(text)
    lab.setFont(T.mono(size, spacing, bold))
    lab.setStyleSheet("color:%s;background:transparent;" % T.hexcolor(color))
    return lab


def _draw_brackets(p: QPainter, r: QRectF, length: float = 12, corners=("tl", "br")) -> None:
    p.setPen(QPen(T.alpha(T.ACCENT, 235), 2))
    p.setBrush(Qt.BrushStyle.NoBrush)
    spots = {
        "tl": (r.left(), r.top(), 1, 1),
        "tr": (r.right(), r.top(), -1, 1),
        "bl": (r.left(), r.bottom(), 1, -1),
        "br": (r.right(), r.bottom(), -1, -1),
    }
    for key in corners:
        x, y, dx, dy = spots[key]
        p.drawLine(QPointF(x, y), QPointF(x + dx * length, y))
        p.drawLine(QPointF(x, y), QPointF(x, y + dy * length))


class HudPanel(QFrame):
    """A framed panel with a title. Put content into self.body (a QVBoxLayout)."""

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._title = title
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(16, 44, 16, 14)
        self.body.setSpacing(8)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(T.alpha(T.ACCENT, 70), 1))
        p.setBrush(T.PANEL_BG)
        p.drawRoundedRect(r, 6, 6)
        p.setFont(T.mono(9, 3))
        p.setPen(T.ACCENT)
        p.drawText(QRectF(16, 10, r.width() - 32, 22), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._title)
        p.setPen(QPen(T.alpha(T.ACCENT, 60), 1))
        p.drawLine(QPointF(16, 34), QPointF(r.width() - 16, 34))
        _draw_brackets(p, r)


class HudBar(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._value = 0.0
        self.setFixedHeight(8)

    def set_value(self, v: float) -> None:
        self._value = max(0.0, min(100.0, float(v)))
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect())
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(T.alpha(T.ACCENT, 28))
        p.drawRoundedRect(r, 4, 4)
        color = T.RED if self._value >= 92 else T.AMBER if self._value >= 80 else T.ACCENT_MID
        w = r.width() * self._value / 100.0
        if w > 0:
            p.setBrush(color)
            p.drawRoundedRect(QRectF(r.left(), r.top(), w, r.height()), 4, 4)


class SystemPanel(HudPanel):
    def __init__(self) -> None:
        super().__init__("SYSTEM")
        self._bars: dict[str, HudBar] = {}
        self._vals: dict[str, QLabel] = {}
        for key in ("CPU", "MEM", "PWR"):
            row = QHBoxLayout()
            row.setSpacing(10)
            name = _label(key, T.TEXT_DIM, 9, 2)
            name.setFixedWidth(38)
            bar = HudBar()
            val = _label("--", T.TEXT, 9)
            val.setFixedWidth(42)
            val.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            row.addWidget(name)
            row.addWidget(bar, 1)
            row.addWidget(val)
            self.body.addLayout(row)
            self._bars[key] = bar
            self._vals[key] = val
        self.body.addStretch(1)
        self.clock = _label("--:--:--", T.ACCENT, 22, 2)
        self.date = _label("", T.TEXT_DIM, 8, 2)
        self.body.addWidget(self.clock)
        self.body.addWidget(self.date)

        if psutil:
            psutil.cpu_percent(None)
        self._tick_clock()
        self._tick_stats()
        t1 = QTimer(self)
        t1.timeout.connect(self._tick_clock)
        t1.start(1000)
        t2 = QTimer(self)
        t2.timeout.connect(self._tick_stats)
        t2.start(2000)

    def _tick_clock(self) -> None:
        now = datetime.now()
        self.clock.setText(now.strftime("%H:%M:%S"))
        self.date.setText(now.strftime("%a %d %b %Y").upper())

    def _set(self, key: str, value: float | None, text: str | None = None) -> None:
        if value is None:
            self._bars[key].set_value(0)
            self._vals[key].setText("--")
            return
        self._bars[key].set_value(value)
        self._vals[key].setText(text if text is not None else "%d%%" % round(value))

    def _tick_stats(self) -> None:
        if not psutil:
            return
        self._set("CPU", psutil.cpu_percent(None))
        self._set("MEM", psutil.virtual_memory().percent)
        bat = psutil.sensors_battery()
        if bat is None:
            self._set("PWR", 100, "AC")
        else:
            self._set("PWR", bat.percent)


class KeyValuePanel(HudPanel):
    def __init__(self, title: str, keys: list[str]) -> None:
        super().__init__(title)
        self._vals: dict[str, QLabel] = {}
        for key in keys:
            row = QHBoxLayout()
            row.setSpacing(10)
            name = _label(key, T.TEXT_DIM, 9, 2)
            name.setFixedWidth(70)
            name.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
            val = _label("--", T.TEXT, 10)
            val.setWordWrap(True)
            val.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
            row.addWidget(name)
            row.addWidget(val, 1)
            self.body.addLayout(row)
            self._vals[key] = val
        self.body.addStretch(1)

    def set_value(self, key: str, text: str, color=None) -> None:
        lab = self._vals[key]
        lab.setText(text)
        lab.setStyleSheet("color:%s;background:transparent;" % T.hexcolor(color or T.TEXT))


class StatusPanel(KeyValuePanel):
    def __init__(self) -> None:
        super().__init__("STATUS", ["STATE", "MODE"])


class LastTaskPanel(KeyValuePanel):
    def __init__(self) -> None:
        super().__init__("LAST TASK", ["TASK", "RESULT", "AT"])


def _make_browser() -> QTextBrowser:
    tb = QTextBrowser()
    tb.setFrameShape(QFrame.Shape.NoFrame)
    tb.setFont(T.mono(10))
    tb.setOpenLinks(False)
    tb.document().setMaximumBlockCount(500)
    tb.setStyleSheet("QTextBrowser{background:transparent;color:%s;}" % T.hexcolor(T.TEXT) + _SCROLL_QSS)
    return tb


class TranscriptPanel(HudPanel):
    def __init__(self) -> None:
        super().__init__("TRANSCRIPT")
        self.view = _make_browser()
        self.body.addWidget(self.view)

    def add(self, role: str, text: str) -> None:
        """role is 'eva' or 'user'."""
        eva = role.lower() == "eva"
        mark, mc, tc = ("&raquo;", T.ACCENT, T.TEXT) if eva else ("&rsaquo;", T.AMBER, T.TEXT_DIM)
        safe = html.escape(text).replace("\n", "<br>")
        self.view.append(
            '<span style="color:%s">%s</span>&nbsp;<span style="color:%s">%s</span>'
            % (T.hexcolor(mc), mark, T.hexcolor(tc), safe)
        )
        bar = self.view.verticalScrollBar()
        bar.setValue(bar.maximum())


class ActivityPanel(QFrame):
    """Terminal-style live log."""

    _LEVEL_COLORS = {"info": T.ACCENT, "ok": T.GREEN, "warn": T.AMBER, "error": T.RED}

    def __init__(self) -> None:
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 40, 14, 12)
        lay.setSpacing(6)
        self.view = _make_browser()
        lay.addWidget(self.view, 1)
        self._cursor_on = True
        self.prompt = _label("$ \u2588", T.ACCENT, 10)
        lay.addWidget(self.prompt)
        t = QTimer(self)
        t.timeout.connect(self._blink)
        t.start(550)

    def _blink(self) -> None:
        self._cursor_on = not self._cursor_on
        self.prompt.setText("$ \u2588" if self._cursor_on else "$  ")

    def log(self, text: str, level: str = "info") -> None:
        color = self._LEVEL_COLORS.get(level, T.ACCENT)
        ts = datetime.now().strftime("%H:%M:%S")
        self.view.append(
            '<span style="color:%s">&#9656;</span>&nbsp;<span style="color:%s">%s</span>&nbsp;<span style="color:%s">%s</span>'
            % (T.hexcolor(T.AMBER), T.hexcolor(T.TEXT_DIM), ts, T.hexcolor(color if level != "info" else T.TEXT), html.escape(text))
        )
        bar = self.view.verticalScrollBar()
        bar.setValue(bar.maximum())

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(T.alpha(T.ACCENT, 70), 1))
        p.setBrush(T.PANEL_BG)
        p.drawRoundedRect(r, 6, 6)
        p.setPen(QPen(T.alpha(T.ACCENT, 60), 1))
        p.drawLine(QPointF(0, 30), QPointF(r.width(), 30))
        p.setPen(Qt.PenStyle.NoPen)
        for i, c in enumerate(("#ff5f57", "#febc2e", "#28c840")):
            p.setBrush(QColor(c))
            p.drawEllipse(QPointF(18 + i * 16, 15), 4.5, 4.5)
        p.setFont(T.mono(9))
        p.setPen(T.TEXT_DIM)
        p.drawText(QRectF(70, 0, r.width() - 140, 30), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "eva://activity")
        p.setPen(T.AMBER)
        p.drawText(QRectF(0, 0, r.width() - 14, 30), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "\u25cf live")
        _draw_brackets(p, r, corners=("tr", "bl"))


class InputBar(QFrame):
    submitted = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setFixedHeight(46)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(18, 0, 18, 0)
        lay.setSpacing(12)
        lay.addWidget(_label("\u203a", T.ACCENT, 13, 0, True))
        self.edit = QLineEdit()
        self.edit.setFont(T.mono(11))
        self.edit.setFrame(False)
        self.edit.setStyleSheet(
            "QLineEdit{background:transparent;border:none;color:%s;selection-background-color:#0a6a70;}" % T.hexcolor(T.TEXT)
        )
        self.edit.setPlaceholderText("Type, or press Ctrl+Alt+E to talk\u2026  (Enter to send)")
        self.edit.returnPressed.connect(self._send)
        lay.addWidget(self.edit, 1)

    def _send(self) -> None:
        text = self.edit.text().strip()
        if text:
            self.edit.clear()
            self.submitted.emit(text)

    def set_hint(self, text: str) -> None:
        self.edit.setPlaceholderText(text)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(T.alpha(T.ACCENT, 90 if self.edit.hasFocus() else 70), 1))
        p.setBrush(T.PANEL_BG)
        p.drawRoundedRect(r, 14, 14)
