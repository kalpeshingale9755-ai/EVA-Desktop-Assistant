"""ContinuousListener: the always-on loop that REPLACES the hotkey.

It only repeats one job: call listen_once(), and give any text to on_transcript().
`listen_once` is a plain function you provide (wrap the speech-to-text code EVA
already has, the one the hotkey used to call). It must:
    - block for a short time (about 1 to 12 seconds),
    - return the text, or None if nothing was heard / not understood,
    - raise an exception for real problems (no internet, mic missing).

on_transcript() runs on the listener thread. In the Qt app, forward it to the
main thread with a Signal before touching any widget.
"""
from __future__ import annotations

import logging
import threading
from typing import Callable, Optional, Sequence

log = logging.getLogger("eva.modes")


class ContinuousListener:
    def __init__(
        self,
        listen_once: Callable[[], Optional[str]],
        on_transcript: Callable[[str], None],
        on_error: Optional[Callable[[Exception], None]] = None,
        error_backoff: Sequence[float] = (0.5, 1.0, 2.0, 5.0),
    ) -> None:
        self._listen_once = listen_once
        self._on_transcript = on_transcript
        self._on_error = on_error
        self._backoff = tuple(error_backoff) or (1.0,)

        self._stop = threading.Event()
        self._running = threading.Event()   # set = allowed to listen
        self._thread: Optional[threading.Thread] = None
        self._errors_in_a_row = 0

    # -- control --------------------------------------------------------- #
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._running.set()
        self._thread = threading.Thread(target=self._loop, name="eva-listener", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 3.0) -> None:
        self._stop.set()
        self._running.set()  # wake the loop if it is paused
        if self._thread:
            self._thread.join(timeout)

    def pause(self) -> None:
        """Stop listening (e.g. while EVA speaks, or when muted)."""
        self._running.clear()

    def resume(self) -> None:
        self._running.set()

    @property
    def is_paused(self) -> bool:
        return not self._running.is_set()

    # -- loop ------------------------------------------------------------ #
    def _loop(self) -> None:
        while not self._stop.is_set():
            if not self._running.wait(timeout=0.2):
                continue
            try:
                text = self._listen_once()
                self._errors_in_a_row = 0
            except Exception as exc:  # network down, mic missing, ...
                self._errors_in_a_row += 1
                log.warning("listen_once failed (%d in a row): %s", self._errors_in_a_row, exc)
                if self._on_error:
                    try:
                        self._on_error(exc)
                    except Exception:
                        log.exception("on_error callback failed")
                delay = self._backoff[min(self._errors_in_a_row - 1, len(self._backoff) - 1)]
                self._stop.wait(delay)
                continue

            if not text:
                continue
            if not self._running.is_set():
                # Paused while we were listening: that audio may be EVA's own voice.
                log.debug("dropped transcript heard while paused: %r", text)
                continue
            try:
                self._on_transcript(text)
            except Exception:
                log.exception("on_transcript callback failed")
