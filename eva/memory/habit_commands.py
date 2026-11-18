"""Stage 10 - spoken habit commands (English). No LLM needed, all local.

    assistant = HabitAssistant(HabitTracker())
    assistant.handle("what have you learned about me")     # -> {"outcome", "message", "capability": "habits"} or None

Commands:
    what have you learned (or learnt) about me / what are my habits
    what do I usually open in the evening  (morning, afternoon, evening, night, on weekdays, on weekends)
    forget the habit of opening Spotify  /  forget what you learned about Spotify
    forget that          (only right after she told you a habit)
    forget all my habits / forget everything you learned     (asks first)
    stop learning / start learning / are you learning
"""
from __future__ import annotations

import re
import time
from typing import Optional

from eva.memory import memory_commands as mc
from eva.memory.habits import BUCKETS, HabitTracker

CONFIRM_WINDOW_S = 30
CONTEXT_WINDOW_S = 60
MAX_LISTED = 5
_NO = {"no", "nahi", "nahin", "cancel", "stop"}

_LIST = {
    "what have you learned about me", "what have you learned", "what did you learn about me",
    "what do you know about my habits", "what are my habits", "show my habits",
    "show me my habits", "tell me my habits", "what habits do you know",
}
_LEARN = r"learn(?:ed|t)?"
_LIST_PATTERNS = [
    rf"^what (?:have|did|do) you {_LEARN}(?: so far)?(?: about (?:me|my habits|my routine))?(?: so far| today)?$",
    rf"^(?:have|did) you {_LEARN} anything(?: new)?(?: about (?:me|my habits))?$",
    r"^what (?:have|did) you (?:notice|noticed)(?: about (?:me|my habits))?$",
    r"^what habits (?:have you|did you) (?:learn|learned|learnt|notice|noticed)$",
    rf"^(?:tell|show) me what you(?:'ve| have) (?:learned|learnt|noticed)(?: about me)?$",
]
_USUALLY = re.compile(
    r"^what (?:(?:apps|sites|websites|things) )?do i (?:usually|normally|often) (?:open|use|visit)"
    r"(?: (?:in|at|on|during) (?:the )?(.+))?$", re.IGNORECASE)
_FORGET = [
    r"^forget (?:my |the )?habit(?: of)?(?: opening| using| visiting)? (.+)$",
    r"^forget (?:that )?i (?:usually |always |often )?(?:open|use|visit) (.+)$",
    r"^forget what you(?:'ve| have)? (?:learned|learnt) about (.+)$",
    r"^stop thinking i (?:usually |always |often )?(?:open|use|visit) (.+)$",
]
_FORGET_BARE = {"forget that", "forget it", "forget this", "forget that one", "forget that habit",
                "forget this habit"}
_CLEAR = {
    "forget all my habits", "forget all habits", "forget everything you learned",
    "forget everything you learned about me", "clear my habits", "delete my habits",
    "delete what you learned", "reset my habits",
}
_STOP = {"stop learning", "stop learning my habits", "turn off learning", "don't learn my habits",
         "do not learn my habits", "stop learning about me", "disable learning"}
_START = {"start learning", "start learning my habits", "turn on learning", "learn my habits",
          "enable learning", "keep learning"}
_STATUS = {"are you learning", "are you learning my habits", "is learning on", "is learning off",
           "do you learn my habits"}
_FILTERS = {
    "morning": ("bucket", "morning"), "afternoon": ("bucket", "afternoon"),
    "evening": ("bucket", "evening"), "night": ("bucket", "night"), "tonight": ("bucket", "night"),
    "weekday": ("day", "weekday"), "weekdays": ("day", "weekday"),
    "weekend": ("day", "weekend"), "weekends": ("day", "weekend"),
}
_FILTER_WORDS = {"morning": "in the morning", "afternoon": "in the afternoon", "evening": "in the evening",
                 "night": "at night", "weekday": "on weekdays", "weekend": "on weekends"}


def _reply(ok: bool, message: str, **extra) -> dict:
    out = {"outcome": "SUCCESS" if ok else "FAILED", "message": message, "capability": "habits"}
    if not ok:
        out["clear_answer"] = True
    out.update(extra)
    return out


def _join(names: list) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


class HabitAssistant:
    def __init__(self, tracker: Optional[HabitTracker] = None, clock=time.monotonic):
        self.tracker = tracker or HabitTracker()
        self._clock = clock
        self._pending_clear_until = 0.0
        self._last_keys, self._last_until = [], 0.0     # habits she just spoke about

    def handle(self, text: str) -> Optional[dict]:
        clean = mc._clean(text)
        low = clean.lower()
        if not low:
            return None

        if self._pending_clear_until:                       # waiting for yes / no?
            waiting = self._clock() <= self._pending_clear_until
            self._pending_clear_until = 0.0                  # one chance only
            if waiting and low in mc._CONFIRM:
                return self._do_clear()
            if waiting and low in _NO:
                return _reply(True, "Okay, I kept everything I learned.")

        if low in _STOP:
            return self._set_learning(False)
        if low in _START:
            return self._set_learning(True)
        if low in _STATUS:
            return _reply(True, "Yes, I'm learning which apps and sites you use and when."
                          if self.tracker.enabled else "No, learning is turned off.")
        if low in _CLEAR:
            return self._ask_clear()
        m = mc._match(_FORGET, clean)
        if m:
            return self._forget_named(m.group(1))
        if low in _FORGET_BARE and self._clock() <= self._last_until and self._last_keys:
            return self._forget_last()
        if low in _LIST or mc._match(_LIST_PATTERNS, low):
            return self._list()
        m = _USUALLY.match(clean)
        if m:
            return self._usually(m.group(1))
        return None

    # ------------------------------------------------------------ answers
    def _remember_spoken(self, habits):
        self._last_keys = [h.key for h in habits]
        self._last_until = self._clock() + CONTEXT_WINDOW_S

    def _list(self) -> dict:
        habits = self.tracker.habits()
        if not habits:
            extra = " Learning is turned off." if not self.tracker.enabled else ""
            return _reply(True, "I haven't learned any habits yet. I need to see something a few "
                                "times, on different days, first." + extra)
        shown = habits[:MAX_LISTED]
        self._remember_spoken(shown)
        parts = [f"{h.sentence()}, seen {h.count} times." for h in shown]
        more = f" And {len(habits) - len(shown)} more." if len(habits) > len(shown) else ""
        off = " Learning is turned off right now." if not self.tracker.enabled else ""
        return _reply(True, "Here is what I've noticed. " + " ".join(parts) + more + off)

    def _usually(self, when: Optional[str]) -> dict:
        habits = self.tracker.habits()
        kind_value = _FILTERS.get((when or "").strip().lower())
        if kind_value:
            kind, value = kind_value
            table = "buckets" if kind == "bucket" else "daytype"
            chosen = [h for h in habits if h._share(getattr(h, table), value) >= (0.4 if kind == "bucket" else 0.6)]
            phrase = _FILTER_WORDS[value]
        else:
            chosen, phrase = habits, ""
        if not chosen:
            where = f" {phrase}" if phrase else ""
            return _reply(True, f"I haven't noticed a habit{where} yet.")
        top = chosen[:3]
        self._remember_spoken(top)
        where = f" {phrase}" if phrase else ""
        return _reply(True, f"{where.strip().capitalize() + ', y' if where else 'Y'}ou usually open or visit "
                            f"{_join([h.name for h in top])}.")

    # ------------------------------------------------------------ forgetting
    def _forget_named(self, subject: str) -> dict:
        found = self.tracker.find(subject)
        if not found:
            return _reply(True, f"I haven't learned anything about {subject.strip()}.")
        if len(found) > 1:
            return _reply(False, f"I found {len(found)} things like that. Please say the full name.")
        return self._forget_key(*found[0])

    def _forget_last(self) -> dict:
        if len(self._last_keys) != 1:
            return _reply(False, "Which habit? Say forget the habit of opening, and the name.")
        key = self._last_keys[0]
        name = self.tracker.counters().get(key, {}).get("name", "that")
        return self._forget_key(key, name)

    def _forget_key(self, key: str, name: str) -> dict:
        if self.tracker.forget(key):
            self._last_keys = []
            return _reply(True, f"Okay, I forgot what I learned about {name}. "
                                f"I won't pick it up again unless you keep using it a lot.")
        return _reply(False, "I couldn't forget that.")

    def _ask_clear(self) -> dict:
        n = len(self.tracker.counters())
        if n == 0:
            return _reply(True, "I haven't learned anything, so there is nothing to forget.")
        self._pending_clear_until = self._clock() + CONFIRM_WINDOW_S
        return _reply(True, f"Do you want me to forget everything I learned, {n} thing"
                            f"{'s' if n != 1 else ''}? Say yes, forget everything.", awaiting="confirm_clear_habits")

    def _do_clear(self) -> dict:
        if self.tracker.clear() is None:
            return _reply(False, "I couldn't clear what I learned.")
        self._last_keys = []
        return _reply(True, "Okay, I forgot everything I learned about your habits.")

    def _set_learning(self, on: bool) -> dict:
        if not self.tracker.set_enabled(on):
            return _reply(False, "I couldn't change that setting.")
        return _reply(True, "Okay, I'll keep learning which apps and sites you use." if on else
                      "Okay, I stopped learning. What I already learned stays until you ask me to forget it.")
