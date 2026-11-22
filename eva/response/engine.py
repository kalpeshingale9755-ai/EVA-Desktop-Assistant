"""Stage 11a - the Response Engine: ONE place where everything EVA says goes through.

    engine = ResponseEngine(speak=existing_speak_function, stop=existing_stop_function_or_None)
    engine.say("Opened Notepad.", outcome="SUCCESS", source="action", reason="ok")

For every reply the engine:
  1. logs the FULL original text and any technical details (the log keeps everything),
  2. cuts technical details off the spoken text (no error codes, URLs, paths, markdown),
  3. shortens long CHAT answers to a few sentences and offers "Want me to continue?",
  4. puts it in ONE speaking queue, so two replies can never talk at the same time,
  5. skips an identical reply repeated within 1.5 seconds (double replies),
  6. never crashes if speaking fails.

`speak(text)` is EVA's existing voice function, with its existing fallback voice and orb handling.
It should return when the speech has finished. `stop()` should make a running `speak` return early.
"""
from __future__ import annotations

import logging
import queue
import re
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional

from eva.response.cleaner import clean_for_speech, humanize
from eva.response.shortener import MORE_PROMPT, shorten_text

log = logging.getLogger("eva.response")

DEDUPE_S = 1.5
STOP_RECENT_S = 5.0       # "stop" still counts for 5 seconds after she finished speaking
MORE_WINDOW_S = 60.0

_STOP = {"stop", "stop it", "stop talking", "be quiet", "quiet", "enough", "that's enough",
         "thats enough", "silence", "shush", "hush"}
_MORE = {"more", "continue", "go on", "tell me more", "keep going", "carry on", "yes", "yes please",
         "yeah", "sure", "ok continue", "okay continue", "please continue"}
_NO_MORE = {"no", "no thanks", "no thank you", "nope", "not now"}
_FILLER = {"eva", "please", "pls"}
_PUNCT = re.compile(r"[\.,!?;:\"\u0964()\[\]{}]")


@dataclass
class SpokenResult:
    text: str = ""            # what was (or will be) said out loud
    full: str = ""            # the whole cleaned answer (longer than `text` when it was shortened)
    spoken: bool = False      # False when skipped, or when speaking failed
    shortened: bool = False
    skipped: str = ""         # "", "empty", "duplicate"


class _Item:
    def __init__(self, text: str, source: str, gen: int):
        self.text, self.source, self.gen = text, source, gen
        self.done = threading.Event()
        self.spoken = False


def _norm(text: str) -> str:
    words = _PUNCT.sub(" ", (text or "").lower()).split()
    return " ".join(w for w in words if w not in _FILLER)


class ResponseEngine:
    def __init__(self, speak: Callable[[str], object], stop: Optional[Callable[[], object]] = None,
                 on_text: Optional[Callable[[str, str], object]] = None, clock=time.monotonic,
                 max_sentences: int = 3, max_chars: int = 350, wait_timeout: float = 60.0):
        self._speak, self._stop_fn, self._on_text, self._clock = speak, stop, on_text, clock
        self.max_sentences, self.max_chars, self.wait_timeout = max_sentences, max_chars, wait_timeout
        self._q = queue.Queue()
        self._lock = threading.Lock()
        self._gen = 0
        self._speaking = False
        self._last_end = -1e9
        self._last_text, self._last_text_at = "", -1e9
        self._more, self._more_at = "", 0.0
        self.last_spoken = ""
        self._worker = threading.Thread(target=self._run, name="eva-response", daemon=True)
        self._worker.start()

    # ---------------------------------------------------------------- the speaking queue
    def _run(self):
        while True:
            item = self._q.get()
            if item is None:
                return
            if item.gen != self._gen:            # a stop() came after this was queued
                item.done.set()
                continue
            self._speaking = True
            try:
                self.last_spoken = item.text
                if self._on_text:
                    try:
                        self._on_text(item.text, item.source)
                    except Exception:
                        log.exception("on_text callback failed (ignored)")
                item.spoken = self._speak(item.text) is not False
            except Exception:
                log.exception("Speaking failed")
                item.spoken = False
            finally:
                self._speaking = False
                self._last_end = self._clock()
                item.done.set()

    @property
    def is_speaking(self) -> bool:
        return self._speaking or not self._q.empty()

    def stop(self) -> None:
        """Cut her off now and forget everything waiting to be said."""
        with self._lock:
            self._gen += 1
        while True:
            try:
                item = self._q.get_nowait()
            except queue.Empty:
                break
            if item is not None:
                item.done.set()
        if self._stop_fn:
            try:
                self._stop_fn()
            except Exception:
                log.exception("Stop function failed (ignored)")

    def close(self) -> None:
        self.stop()
        self._q.put(None)

    # ---------------------------------------------------------------- saying things
    def say(self, text: str, outcome: str = "SUCCESS", source: str = "action", reason: str = "",
            details: str = "", shorten: Optional[bool] = None, wait: bool = True,
            interrupt: bool = False) -> SpokenResult:
        """source: "chat" (Brain answers; shortened when long), "action" (results, lists, memory), "system".
        wait=True returns when the speech is finished (like a normal blocking speak)."""
        raw = (text or "").strip()
        log.info("Reply [%s/%s/%s]: %s%s", source, outcome, reason or "-", raw,
                 f" | details: {details}" if details else "")
        if not raw:
            return SpokenResult(skipped="empty")
        full = clean_for_speech(humanize(raw, outcome))
        if not full:
            return SpokenResult(skipped="empty")

        spoken_text, remainder = full, ""
        if (source == "chat") if shorten is None else shorten:
            spoken_text, remainder = shorten_text(full, self.max_sentences, self.max_chars)
        if remainder:
            spoken_text = f"{spoken_text} {MORE_PROMPT}"

        now = self._clock()
        if not interrupt and spoken_text == self._last_text and now - self._last_text_at < DEDUPE_S:
            log.warning("Same reply twice within %.1fs: skipped the second one", DEDUPE_S)
            return SpokenResult(text=spoken_text, full=full, skipped="duplicate")
        self._last_text, self._last_text_at = spoken_text, now
        self._more, self._more_at = remainder, now

        if interrupt:
            self.stop()
        item = _Item(spoken_text, source, self._gen)
        self._q.put(item)
        if wait:
            item.done.wait(self.wait_timeout)
        return SpokenResult(text=spoken_text, full=full, spoken=item.spoken,
                            shortened=bool(remainder))

    # ---------------------------------------------------------------- voice controls
    def handle_control(self, text: str) -> Optional[dict]:
        """"stop" while she is talking, and "continue" / "no" after "Want me to continue?".
        Call this FIRST in Core. Returns a SILENT result (nothing more to say) or None."""
        low = _norm(text)
        if not low:
            return None
        if low in _STOP and (self.is_speaking or self._clock() - self._last_end <= STOP_RECENT_S):
            self.stop()
            self._more = ""
            return self._silent()
        if self._more and self._clock() - self._more_at <= MORE_WINDOW_S:
            if low in _MORE:
                chunk, self._more = self._more, ""
                self.say(chunk, source="chat", interrupt=True)
                return self._silent()
            if low in _NO_MORE or low in _STOP:
                self._more = ""
                return self._silent()
        return None

    @staticmethod
    def _silent() -> dict:
        return {"outcome": "SUCCESS", "message": "", "capability": "response", "silent": True}
