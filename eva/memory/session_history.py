"""Stage 9d - session conversation history (from wake-up until sleep).

EVA remembers what was said in THIS session so follow-ups work:
    "what is the capital of France?"  ...  "and its population?"

- Kept in memory only. Nothing is saved to disk. Cleared when EVA goes to sleep, and also
  after 15 idle minutes (in case the sleep signal is missed).
- Small on purpose: the last 10 turns and at most about 1500 characters. The LLM gets the same
  small history every time, so replies stay fast.
- Private turns are never kept: if the user's words or EVA's reply look like a password, PIN,
  OTP or card number, that turn is dropped.
- Turns EVA did not understand (low confidence) or that crashed are not kept.
- It is CONTEXT ONLY. `with_note()` tells the LLM to act on the latest message only, so an old
  "open notepad" in the history can never make EVA open it again.

    history = SessionHistory()
    msgs = history.messages() + [{"role": "user", "content": new_text}]   # before the LLM call
    history.record(user_text, reply, mode, outcome, reason)               # after the turn is finished
    history.end_session()                                                 # when EVA goes to sleep
"""
from __future__ import annotations

import logging
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Optional

from eva.memory.long_term import looks_sensitive

log = logging.getLogger("eva.session")

MAX_TURNS = 10
MAX_CHARS = 1500
MAX_FIELD_CHARS = 300          # one long answer or sentence is cut to this
IDLE_TIMEOUT_S = 15 * 60
SKIP_REASONS = {"low_confidence", "internal_error", "conversation_not_ready"}

HISTORY_NOTE = (
    "The earlier messages in this conversation are context only. Act only on the user's LATEST "
    "message. Never repeat an earlier action unless the user clearly asks for it again."
)


def with_note(system_prompt: str) -> str:
    """Add the 'context only' rule to a system prompt (once)."""
    if HISTORY_NOTE in (system_prompt or ""):
        return system_prompt
    return f"{system_prompt}\n\n{HISTORY_NOTE}" if system_prompt else HISTORY_NOTE


def _tidy(text) -> str:
    t = " ".join(str(text or "").split())
    return t if len(t) <= MAX_FIELD_CHARS else t[: MAX_FIELD_CHARS - 1].rstrip() + "\u2026"


@dataclass
class Turn:
    user: str
    eva: str
    mode: str
    outcome: str
    t: float


class SessionHistory:
    def __init__(self, max_turns: int = MAX_TURNS, max_chars: int = MAX_CHARS,
                 idle_timeout_s: float = IDLE_TIMEOUT_S, clock=time.monotonic):
        self.max_turns, self.max_chars, self.idle_timeout_s = max_turns, max_chars, idle_timeout_s
        self._clock = clock
        self._turns = deque(maxlen=max_turns)
        self._lock = threading.Lock()
        self.last_stats = (0, 0)       # (turns, characters) of the last messages() call, for the log

    # ------------------------------------------------------------ session boundaries
    def _expire_if_idle(self) -> None:           # call with the lock held
        if self._turns and self._clock() - self._turns[-1].t > self.idle_timeout_s:
            log.info("Session idle for a long time: history cleared (%d turns)", len(self._turns))
            self._turns.clear()

    def start_session(self) -> None:
        with self._lock:
            self._turns.clear()

    def end_session(self) -> None:
        with self._lock:
            if self._turns:
                log.info("Session ended: history cleared (%d turns)", len(self._turns))
            self._turns.clear()

    # ------------------------------------------------------------ writing
    def record(self, user_text: str, reply_text: str, mode: str = "", outcome: str = "",
               reason: str = "") -> bool:
        """Keep one finished turn. Returns False when the turn is not kept."""
        if reason in SKIP_REASONS:
            return False
        user, eva = _tidy(user_text), _tidy(reply_text)
        if not user or not eva:
            return False
        if looks_sensitive(user_text or "") or looks_sensitive(reply_text or ""):
            return False                          # private turns are never kept
        with self._lock:
            self._expire_if_idle()
            self._turns.append(Turn(user, eva, mode, outcome, self._clock()))
        return True

    # ------------------------------------------------------------ reading
    def messages(self) -> list:
        """Earlier turns as [{"role": "user"|"assistant", "content": ...}], oldest first.
        The newest turn is always included; older ones are added while they fit the limits."""
        with self._lock:
            self._expire_if_idle()
            turns = list(self._turns)
        chosen, total = [], 0
        for turn in reversed(turns):
            size = len(turn.user) + len(turn.eva)
            if chosen and (len(chosen) >= self.max_turns or total + size > self.max_chars):
                break
            chosen.append(turn)
            total += size
        chosen.reverse()
        self.last_stats = (len(chosen), total)
        out = []
        for turn in chosen:
            out.append({"role": "user", "content": turn.user})
            out.append({"role": "assistant", "content": turn.eva})
        return out

    def as_text(self) -> str:
        """The same history as plain lines, for prompts that take one string."""
        return "\n".join(("User: " if m["role"] == "user" else "EVA: ") + m["content"]
                         for m in self.messages())

    def __len__(self) -> int:
        with self._lock:
            return len(self._turns)

    def last_turn(self) -> Optional[Turn]:
        with self._lock:
            return self._turns[-1] if self._turns else None
