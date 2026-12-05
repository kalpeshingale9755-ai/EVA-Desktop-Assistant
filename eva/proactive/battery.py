"""BatteryWatcher: one real, simple thing EVA may say by herself.

Warns once when the battery is low and not charging, and once more when it is critical.
It warns again only after you charged the laptop above the re-arm level.
Everything is local; no LLM. Spoken only when ProactiveSpeaker allows it.
"""
from __future__ import annotations

import logging
import time
from typing import Callable, Optional, Tuple

from . import messages
from .models import Priority, SpeakRequest
from .settings import ProactiveSettings

log = logging.getLogger("eva.proactive")

BatteryReading = Optional[Tuple[int, bool]]   # (percent, plugged_in) or None if unknown / no battery


def default_battery_reader() -> BatteryReading:
    """Reads the battery with psutil if it is installed. Prefer reusing EVA's own battery capability."""
    try:
        import psutil  # type: ignore
        info = psutil.sensors_battery()
        if info is None:
            return None
        return int(info.percent), bool(info.power_plugged)
    except Exception:
        return None


class BatteryWatcher:
    KEY = "battery"

    def __init__(self, read_battery: Callable[[], BatteryReading], speaker,
                 settings: Optional[ProactiveSettings] = None,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._read = read_battery
        self._speaker = speaker
        self.settings = settings or ProactiveSettings()
        self._clock = clock
        self._last_poll: Optional[float] = None
        self._armed_low = True
        self._armed_critical = True

    def tick(self) -> None:
        s = self.settings
        if not s.battery_watch_enabled:
            return
        now = self._clock()
        if self._last_poll is not None and now - self._last_poll < s.battery_poll_seconds:
            return
        self._last_poll = now
        try:
            reading = self._read()
        except Exception:
            log.exception("battery read failed")
            return
        if reading is None:
            return
        percent, plugged = reading

        if plugged or percent >= s.battery_rearm_percent:
            self._armed_low = True
            self._armed_critical = True
            if plugged:
                self._speaker.cancel(self.KEY)
            return

        if percent <= s.battery_critical_percent and self._armed_critical:
            self._armed_critical = False
            self._armed_low = False
            self._submit(percent, Priority.URGENT, s.battery_critical_percent, messages.battery_critical)
        elif percent <= s.battery_low_percent and self._armed_low:
            self._armed_low = False
            self._submit(percent, Priority.NORMAL, s.battery_low_percent, messages.battery_low)

    def _submit(self, percent: int, priority: Priority, limit: int, builder) -> None:
        def still_relevant() -> bool:
            reading = self._read()
            return reading is not None and not reading[1] and reading[0] <= limit

        self._speaker.submit(SpeakRequest(
            key=self.KEY,
            texts=messages.all_langs(lambda lang: builder(percent, lang)),
            priority=priority,
            still_relevant=still_relevant,
        ))
