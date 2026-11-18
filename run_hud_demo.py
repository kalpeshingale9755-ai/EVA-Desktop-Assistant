"""Opens the full EVA HUD with fake data, to check the look on your machine.

Run from the EVA folder:   python run_hud_demo.py

Type in the bar at the bottom:
    state listening      change the state (any EVA state name)
    mode conversation    change the mode
    speak                orb speaking test for 4 seconds (demo only)
    anything else        shows in the transcript and the activity log
"""
import math
import sys
import time

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from eva.ui.hud import HudWindow


def main() -> None:
    app = QApplication(sys.argv)
    hud = HudWindow()
    hud.add_transcript("eva", "Good evening. All systems are online. How may I help?")
    hud.log_activity("EVA core online", "ok")
    hud.set_last_task("open notepad", "SUCCESS")

    speak = {"until": 0.0}
    timer = QTimer()

    def tick() -> None:
        now = time.time()
        if now < speak["until"]:
            hud.set_voice_level(max(0.0, 0.5 + 0.3 * math.sin(now * 9) + 0.15 * math.sin(now * 17)))
        else:
            timer.stop()
            hud.set_voice_level(None)
            hud.set_speaking(False)
            hud.set_state("BACKGROUND")

    timer.timeout.connect(tick)

    def on_submit(text: str) -> None:
        low = text.lower()
        if low.startswith("state "):
            hud.set_state(text[6:].strip())
        elif low.startswith("mode "):
            hud.set_mode("CONVERSATION_MODE" if "conv" in low else "COMMAND_MODE")
        elif low == "speak":
            hud.set_state("RESPONDING")
            hud.set_speaking(True)
            speak["until"] = time.time() + 4
            timer.start(33)
        else:
            hud.add_transcript("user", text)
            hud.log_activity("received: " + text)
            hud.add_transcript("eva", "Demo reply to: " + text)

    hud.submitted.connect(on_submit)
    hud.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
