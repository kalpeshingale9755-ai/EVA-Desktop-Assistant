"""Stage 9a - short-term context ("do that again", "close it").

EVA keeps the last few things she did IN MEMORY ONLY (nothing saved to disk).
When you say "again" or "close it", this file rewrites it into a normal command
("open spotify", "close spotify") and Core handles that like any other request,
so the safety rules, the verifier and the logs all work as usual.

    ctx = ShortTermContext()
    ctx.record(text, capability, params, outcome)    # after every action
    new_text = ctx.rewrite(text)                     # before matching; None = not a follow-up
"""
from __future__ import annotations

import re
import time
from collections import deque
from typing import Optional

MAX_TURNS = 10
STALE_AFTER_S = 600  # follow-ups work for 10 minutes after the last action

# Safe to repeat. close_app is NOT here on purpose (it can close unsaved work).
REPEATABLE = {
    "open_app", "open_file", "open_url", "web_search", "site_search",
    "tell_time", "tell_date", "battery_status",
    "volume_up", "volume_down", "volume_mute", "take_screenshot",
}

AGAIN = {
    "again", "do that again", "do it again", "once more", "one more time",
    "repeat", "repeat that", "open it again", "open that again", "search again",
    "dobara", "dobara karo", "phir se", "phir se karo", "firse", "firse karo",
    "ek aur baar", "फिर से", "फिर से करो", "दोबारा", "दोबारा करो",
}
CLOSE_IT = {
    "close it", "close that", "close this", "close it please",
    "band karo", "isse band karo", "ise band karo", "use band karo",
    "बंद करो", "इसे बंद करो",
}
_FILLER = {"eva", "please", "pls", "प्लीज", "ईवा"}
_PUNCT = re.compile(r"[\.,!?;:\"'।()\[\]{}]")


def _norm(text: str) -> str:
    words = _PUNCT.sub(" ", (text or "").lower()).split()
    return " ".join(w for w in words if w not in _FILLER)


def extract_subject(capability: str, params: dict) -> Optional[str]:
    """Best guess of WHAT the action was about (app name, file name...)."""
    params = params or {}
    for key in ("name", "query"):
        if isinstance(params.get(key), str) and params[key].strip():
            return params[key].strip()
    for key in ("apps", "items"):
        seq = params.get(key)
        if isinstance(seq, list) and seq and isinstance(seq[0], dict):
            for k in ("name", "display"):
                if seq[0].get(k):
                    return str(seq[0][k])
    return None


class ShortTermContext:
    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._turns = deque(maxlen=MAX_TURNS)

    def record(self, text: str, capability: Optional[str], params: Optional[dict], outcome: str):
        self._turns.append({
            "text": (text or "").strip(),
            "capability": capability,
            "subject": extract_subject(capability or "", params or {}),
            "outcome": outcome,
            "t": self._clock(),
        })

    def clear(self):
        self._turns.clear()

    def last_success(self) -> Optional[dict]:
        for turn in reversed(self._turns):
            if turn["outcome"] == "SUCCESS" and turn["capability"]:
                if self._clock() - turn["t"] <= STALE_AFTER_S:
                    return turn
                return None
        return None

    def rewrite(self, text: str) -> Optional[str]:
        """'again' -> the last command text. 'close it' -> 'close <app>'. Else None."""
        n = _norm(text)
        if n in AGAIN:
            last = self.last_success()
            if last and last["capability"] in REPEATABLE and last["text"]:
                return last["text"]
            return None
        if n in CLOSE_IT:
            last = self.last_success()
            if last and last["capability"] == "open_app" and last["subject"]:
                return f"close {last['subject']}"
            return None
        return None
