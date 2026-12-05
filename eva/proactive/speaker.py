"""ProactiveSpeaker: the gatekeeper for everything EVA says WITHOUT being asked.

Other parts (reminders, battery watcher, background tasks) only submit a request.
This class decides if it can be spoken now, must wait, or is no longer useful.

Call tick() about once per second. It delivers at most one line per call.
"""
from __future__ import annotations

import logging
import threading
import time
from collections import deque
from datetime import datetime
from typing import Callable, Deque, Dict, List, Optional, Tuple

from .messages import lang_key
from .models import AttentionState, Delivery, Outcome, Priority, SpeakRequest
from .settings import ProactiveSettings

log = logging.getLogger("eva.proactive")

MAX_DELIVERY_ATTEMPTS = 3


class ProactiveSpeaker:
    def __init__(
        self,
        get_state: Callable[[], AttentionState],
        speak: Callable[[str], None],
        show: Optional[Callable[[str], None]] = None,
        language_fn: Optional[Callable[[], object]] = None,
        settings: Optional[ProactiveSettings] = None,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], datetime] = datetime.now,
        on_delivery: Optional[Callable[[Delivery], None]] = None,
    ) -> None:
        self._get_state = get_state
        self._speak = speak
        self._show = show
        self._language_fn = language_fn
        self.settings = settings or ProactiveSettings()
        self._clock = clock
        self._wall_clock = wall_clock
        self._on_delivery = on_delivery
        self._lock = threading.RLock()

        self._pending: List[SpeakRequest] = []
        self._last_user_activity: Optional[float] = None
        self._last_eva_speech_end: Optional[float] = None
        self._last_proactive_at: Optional[float] = None
        self._spoken_times: Deque[float] = deque()   # NORMAL/LOW lines, for the hourly limit
        self._dnd_until: Optional[float] = None

    # ------------------------------------------------------------------ #
    # Input from the app
    # ------------------------------------------------------------------ #
    def submit(self, request: SpeakRequest) -> None:
        """Same key replaces the older request (e.g. a new battery reading)."""
        with self._lock:
            request.created_at = self._clock()
            self._pending = [r for r in self._pending if r.key != request.key]
            self._pending.append(request)

    def cancel(self, key: str) -> None:
        with self._lock:
            self._pending = [r for r in self._pending if r.key != key]

    def note_user_activity(self) -> None:
        """Call whenever the user speaks or types (also for sentences not meant for EVA)."""
        with self._lock:
            self._last_user_activity = self._clock()

    def note_eva_speech_finished(self) -> None:
        with self._lock:
            self._last_eva_speech_end = self._clock()

    # ------------------------------------------------------------------ #
    # Do not disturb (session only, not saved)
    # ------------------------------------------------------------------ #
    def set_dnd(self, seconds: Optional[float] = None) -> float:
        with self._lock:
            length = self.settings.dnd_default_seconds if seconds is None else float(seconds)
            self._dnd_until = self._clock() + length
            return length

    def clear_dnd(self) -> None:
        with self._lock:
            self._dnd_until = None

    def dnd_active(self) -> bool:
        with self._lock:
            if self._dnd_until is None:
                return False
            if self._clock() >= self._dnd_until:
                self._dnd_until = None
                return False
            return True

    # ------------------------------------------------------------------ #
    # Main loop
    # ------------------------------------------------------------------ #
    def tick(self) -> Optional[Delivery]:
        with self._lock:
            now = self._clock()
            state = self._state()
            chosen: Optional[SpeakRequest] = None
            outcome: Optional[Outcome] = None
            for req in sorted(self._pending, key=lambda r: (int(r.priority), r.created_at)):
                result, why = self._evaluate(req, state, now)
                if result is Outcome.DROP:
                    self._pending.remove(req)
                    log.info("dropped %s (%s)", req.key, why)
                    continue
                if result in (Outcome.SPEAK, Outcome.SHOW):
                    self._pending.remove(req)
                    chosen, outcome = req, result
                    break
            if chosen is None:
                return None
            text = chosen.text_for(self._language())
        return self._deliver(chosen, outcome, text)

    def pending_keys(self) -> List[str]:
        with self._lock:
            return [r.key for r in self._pending]

    def why_waiting(self) -> Dict[str, str]:
        """For logs and debugging: why is each waiting request not spoken yet?"""
        with self._lock:
            now, state = self._clock(), self._state()
            out: Dict[str, str] = {}
            for req in self._pending:
                result, why = self._evaluate(req, state, now)
                if result is Outcome.HOLD:
                    out[req.key] = why
            return out

    # ------------------------------------------------------------------ #
    # Rules
    # ------------------------------------------------------------------ #
    def _evaluate(self, req: SpeakRequest, st: AttentionState, now: float) -> Tuple[Outcome, str]:
        s = self.settings
        urgent = req.priority is Priority.URGENT

        if not urgent and not s.enabled:
            return Outcome.DROP, "disabled"
        ttl = req.ttl_seconds if req.ttl_seconds is not None else (None if urgent else s.default_ttl_seconds)
        if ttl is not None and now - req.created_at > ttl:
            return Outcome.DROP, "expired"
        if req.still_relevant is not None:
            try:
                relevant = bool(req.still_relevant())
            except Exception:
                relevant = True
            if not relevant:
                return Outcome.DROP, "no_longer_relevant"

        if st.muted or st.sleeping:
            if urgent and self._show is not None:
                return Outcome.SHOW, "muted_or_sleeping"
            return Outcome.HOLD, "muted_or_sleeping"

        bypass = req.bypass_dnd if req.bypass_dnd is not None else urgent
        if self.dnd_active() and not bypass:
            return Outcome.HOLD, "do_not_disturb"
        if not urgent and self._in_quiet_hours():
            return Outcome.HOLD, "quiet_hours"

        if st.eva_speaking or st.core_busy:
            return Outcome.HOLD, "busy"
        gap = s.urgent_quiet_gap_seconds if urgent else s.user_quiet_gap_seconds
        if self._last_user_activity is not None and now - self._last_user_activity < gap:
            return Outcome.HOLD, "user_active"
        if self._last_eva_speech_end is not None and now - self._last_eva_speech_end < s.after_eva_speech_gap_seconds:
            return Outcome.HOLD, "just_spoke"

        if not urgent:
            if self._last_proactive_at is not None and now - self._last_proactive_at < s.min_gap_seconds:
                return Outcome.HOLD, "min_gap"
            while self._spoken_times and now - self._spoken_times[0] > 3600:
                self._spoken_times.popleft()
            if len(self._spoken_times) >= s.max_per_hour:
                return Outcome.HOLD, "hourly_limit"
            if req.priority is Priority.LOW and st.mode != "conversation":
                return Outcome.HOLD, "low_needs_conversation"
        return Outcome.SPEAK, "ok"

    def _in_quiet_hours(self) -> bool:
        window = self.settings.quiet_hours
        if not window:
            return False
        start, end = window
        hour = self._wall_clock().hour
        return (start <= hour < end) if start < end else (hour >= start or hour < end)

    def _state(self) -> AttentionState:
        try:
            return self._get_state()
        except Exception:
            log.exception("get_state failed; staying quiet")
            return AttentionState(core_busy=True)

    def _language(self) -> str:
        if self._language_fn is None:
            return "english"
        try:
            return lang_key(self._language_fn())
        except Exception:
            return "english"

    # ------------------------------------------------------------------ #
    # Delivery
    # ------------------------------------------------------------------ #
    def _deliver(self, req: SpeakRequest, outcome: Outcome, text: str) -> Optional[Delivery]:
        try:
            if outcome is Outcome.SHOW:
                self._show(text)  # type: ignore[misc]  (only chosen when show exists)
            else:
                self._speak(text)
        except Exception:
            log.exception("delivering %s failed", req.key)
            with self._lock:
                req.attempts += 1
                if req.attempts < MAX_DELIVERY_ATTEMPTS:
                    self._pending.append(req)
            return None

        with self._lock:
            now = self._clock()
            if outcome is Outcome.SPEAK:
                self._last_proactive_at = now
                if req.priority is not Priority.URGENT:
                    self._spoken_times.append(now)
        delivery = Delivery(req, outcome, text)
        if self._on_delivery:
            try:
                self._on_delivery(delivery)
            except Exception:
                log.exception("on_delivery callback failed")
        return delivery
