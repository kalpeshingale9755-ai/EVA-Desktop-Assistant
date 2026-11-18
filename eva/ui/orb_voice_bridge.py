"""Stage 8 - Qt glue between EVA's voice and the HUD orb.

Use ONE bridge, created where the orb widget is created:

    bridge = OrbVoiceBridge(orb)          # orb must have set_voice_level(float) and set_speaking(bool)

Then, where EVA plays speech (any thread is fine):

    timeline = build_timeline(audio_bytes_or_path)   # None for voices with no audio
    bridge.speaking_started(timeline)
    try:
        play_the_audio()                  # existing code, unchanged
    finally:
        bridge.speaking_finished()
"""
from __future__ import annotations

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from eva.ui.voice_level import SpeakingLevelDriver

TICK_MS = 33  # about 30 updates per second


class OrbVoiceBridge(QObject):
    _started = Signal(object)
    _stopped = Signal()

    def __init__(self, orb, parent=None):
        super().__init__(parent)
        self._driver = SpeakingLevelDriver(on_level=orb.set_voice_level,
                                           on_speaking=orb.set_speaking)
        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._driver.tick)
        # signals carry the call from the speech thread to the UI thread safely
        self._started.connect(self._on_started)
        self._stopped.connect(self._on_stopped)

    # ---- call these from anywhere
    def speaking_started(self, timeline=None):
        self._started.emit(timeline)

    def speaking_finished(self):
        self._stopped.emit()

    # ---- run on the UI thread
    @Slot(object)
    def _on_started(self, timeline):
        self._driver.start(timeline)
        if not self._timer.isActive():
            self._timer.start()

    @Slot()
    def _on_stopped(self):
        self._driver.stop()
        self._timer.stop()
