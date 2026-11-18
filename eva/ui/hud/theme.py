"""Colours and fonts for the EVA HUD. Palette matches the EVA orb (cyan on deep teal)."""
from __future__ import annotations

from PySide6.QtGui import QColor, QFont

ACCENT = QColor("#3ff6f6")
ACCENT_MID = QColor("#00dfe8")
TEXT = QColor("#c8ffff")
TEXT_DIM = QColor("#6fb8ba")
AMBER = QColor("#ffc85a")
GREEN = QColor("#5cf2a0")
RED = QColor("#ff5a5a")
PANEL_BG = QColor(4, 26, 29, 150)

OUTCOME_COLORS = {
    "SUCCESS": GREEN,
    "FAILED": RED,
    "TIMEOUT": AMBER,
    "PARTIAL": AMBER,
    "UNKNOWN": TEXT_DIM,
}


def alpha(color: QColor, a: int) -> QColor:
    c = QColor(color)
    c.setAlpha(a)
    return c


def hexcolor(color: QColor) -> str:
    return color.name()


def mono(size: float, spacing: float = 0.0, bold: bool = False) -> QFont:
    f = QFont("Consolas")
    f.setStyleHint(QFont.StyleHint.Monospace)
    f.setPointSizeF(size)
    f.setBold(bold)
    if spacing:
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, spacing)
    return f
