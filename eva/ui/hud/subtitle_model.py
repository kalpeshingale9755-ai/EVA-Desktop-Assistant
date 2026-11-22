"""Stage 11b - subtitle line: what EVA is saying, shown word by word. (No Qt in this file.)

    model.start("Opened Notepad.")   when she starts speaking this text
    model.finish()                   when she finishes (or is cut off)
    text, opacity = model.snapshot() asked about every 40 ms by the UI timer

While she speaks, words appear one by one at about speech speed. When she stops, the full line
stays for 2 seconds and then fades out. A new reply replaces the old line at once.
If the "finished" signal is ever lost, the line hides itself, so it can never get stuck on screen.
"""
from __future__ import annotations

import time
from typing import Tuple


class SubtitleModel:
    def __init__(self, words_per_second: float = 3.2, hold_s: float = 2.0, fade_s: float = 0.6,
                 max_chars: int = 140, clock=time.monotonic):
        self.wps, self.hold_s, self.fade_s, self.max_chars = words_per_second, hold_s, fade_s, max_chars
        self._clock = clock
        self._words: list = []
        self._t0 = 0.0
        self._t_end = None

    @property
    def active(self) -> bool:
        return bool(self._words)

    def start(self, text: str) -> None:
        words = (text or "").split()
        self._words = words
        self._t0 = self._clock()
        self._t_end = None

    def finish(self) -> None:
        if self._words and self._t_end is None:
            self._t_end = self._clock()

    def clear(self) -> None:
        self._words, self._t_end = [], None

    def _window(self, text: str) -> str:
        if len(text) <= self.max_chars:
            return text
        tail = text[-self.max_chars:]
        cut = tail.find(" ")
        return "\u2026" + (tail[cut + 1:] if cut != -1 else tail)

    def snapshot(self, now: float = None) -> Tuple[str, float]:
        """-> (text to show, opacity 0..1).  ("", 0.0) when nothing should be visible."""
        if not self._words:
            return "", 0.0
        now = self._clock() if now is None else now
        total = len(self._words)
        if self._t_end is None:
            # lost 'finished' signal: give up after twice the expected speaking time plus 5 seconds
            if now - self._t0 > max(10.0, 2 * total / self.wps + 5.0):
                self._t_end = now                       # treat it as finished now, then hold and fade as usual
            else:
                shown = min(total, int((now - self._t0) * self.wps) + 1)
                return self._window(" ".join(self._words[:shown])), 1.0
        since = now - self._t_end
        if since <= self.hold_s:
            return self._window(" ".join(self._words)), 1.0
        if since < self.hold_s + self.fade_s:
            return self._window(" ".join(self._words)), 1.0 - (since - self.hold_s) / self.fade_s
        self.clear()
        return "", 0.0
