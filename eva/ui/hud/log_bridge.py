"""Sends EVA's normal Python logging records into the HUD activity panel (thread safe)."""
from __future__ import annotations

import logging

from PySide6.QtCore import QObject, Signal


class _Emitter(QObject):
    message = Signal(str, str)


class HudLogHandler(logging.Handler):
    """    logging.getLogger().addHandler(HudLogHandler(hud))   # or on EVA's own logger"""

    def __init__(self, hud) -> None:
        super().__init__(level=logging.INFO)
        self._emitter = _Emitter()
        self._emitter.message.connect(hud.log_activity)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            level = "error" if record.levelno >= logging.ERROR else "warn" if record.levelno >= logging.WARNING else "info"
            self._emitter.message.emit(record.getMessage(), level)
        except Exception:
            self.handleError(record)
