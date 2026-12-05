"""All tunable values for Stage 12c. Change numbers here, not in the logic."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple


@dataclass(frozen=True)
class ProactiveSettings:
    # Master switch for NORMAL/LOW items (battery, task news).
    # Reminders and timers you asked for are URGENT and always work.
    enabled: bool = True

    # --- how often she may speak by herself (NORMAL/LOW only) -------------
    max_per_hour: int = 3
    min_gap_seconds: float = 30.0        # pause between two self-started lines

    # --- when she must stay quiet (seconds) -------------------------------
    user_quiet_gap_seconds: float = 4.0     # after you last spoke or typed
    urgent_quiet_gap_seconds: float = 2.0   # same, for reminders/timers
    after_eva_speech_gap_seconds: float = 1.5

    # Quiet hours as (start_hour, end_hour) in 24h time, e.g. (23, 7). None = off.
    # Only reminders/timers are spoken during quiet hours.
    quiet_hours: Optional[Tuple[int, int]] = None

    # A NORMAL item that could not be spoken for this long is dropped (stale news is annoying)
    default_ttl_seconds: float = 600.0

    # --- do not disturb -----------------------------------------------------
    dnd_default_seconds: float = 3600.0  # "don't disturb me" with no time = 1 hour

    # --- reminders -----------------------------------------------------------
    reminder_late_seconds: float = 120.0       # later than this = "earlier reminder"
    reminder_max_items: int = 50
    reminder_max_delay_seconds: float = 7 * 24 * 3600.0

    # --- battery watcher -----------------------------------------------------
    battery_watch_enabled: bool = True
    battery_poll_seconds: float = 60.0
    battery_low_percent: int = 20
    battery_critical_percent: int = 10
    battery_rearm_percent: int = 30      # after charging above this, she may warn again
