"""EVA main window: JARVIS-style HUD interface with central orb and status panels."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QLabel,
    QMainWindow,
    QWidget,
)

from eva.common.config import Config
from eva.common.logging_setup import get_logger
from eva.common.types import InterfaceState
from eva.ui.hud import HudWindow
from eva.ui.state_manager import StateManager
from eva.ui.theme import STATE_TEXT, WINDOW_STYLE, make_state_icon

log = get_logger("eva.window")


class MainWindow(QMainWindow):
    hidden_to_tray = Signal()
    text_submitted = Signal(str)  # the typed text, sent when you press Enter

    def __init__(self, config: Config, states: StateManager) -> None:
        super().__init__()
        self._states = states
        self._has_tray = False

        self.setWindowTitle(config.app_name)
        width = max(config.window_width, 1280) if config.window_width <= 800 else config.window_width
        height = max(config.window_height, 760) if config.window_height <= 600 else config.window_height
        self.resize(width, height)
        self.setStyleSheet(WINDOW_STYLE)
        self.setWindowIcon(make_state_icon(states.state))

        self.hud = HudWindow(self)
        self.setCentralWidget(self.hud)

        # Wire input submitted signal
        self.hud.submitted.connect(self._on_hud_submitted)

        # Expose widgets / aliases for backwards compatibility
        self.orb = self.hud.orb
        self.voice_bridge = self.hud.voice_bridge
        self.subtitles = getattr(self.hud, "subtitles", None)
        self.text_input = self.hud.input_bar.edit
        self.state_label = QLabel(STATE_TEXT[states.state])

        states.state_changed.connect(self._on_state_changed)
        self._apply_state(states.state)

    def _on_hud_submitted(self, text: str) -> None:
        self.text_submitted.emit(text)

    def set_tray_available(self, available: bool) -> None:
        """If there is a tray, closing the window hides it. If not, closing quits."""
        self._has_tray = available

    def show_understood(self, message: str) -> None:
        self.hud.log_activity(message)

    def _on_state_changed(self, _old, new) -> None:
        self._apply_state(new)

    def _apply_state(self, state: InterfaceState) -> None:
        self.hud.set_state(state)
        self.state_label.setText(STATE_TEXT[state])
        if hasattr(self.orb, "set_state"):
            self.orb.set_state(state)
        self.setWindowIcon(make_state_icon(state))

    def closeEvent(self, event) -> None:
        if self._has_tray:
            event.ignore()
            self.hide()
            self.hidden_to_tray.emit()
        else:
            event.accept()
