"""Stage 9b - spoken memory commands (English, Hinglish, Hindi).

    assistant = MemoryAssistant(MemoryStore())
    result = assistant.handle("remember that my college starts at 9")
    # -> {"outcome": "SUCCESS", "message": "Okay, I'll remember that.", "capability": "memory"}
    # -> None when the text is not a memory command (Core continues as normal)

Commands:
    remember that <fact>            yaad rakho ki <fact>          याद रखो कि <fact>
    what do you remember            tumhe kya yaad hai            तुम्हें क्या याद है
    what did I tell you about X     X ke baare mein kya bataya    X के बारे में क्या बताया था
    forget <thing>                  <thing> bhool jao             भूल जाओ
    forget everything  (asks to confirm first)   sab bhool jao
"""
from __future__ import annotations

import re
import time
from typing import Optional

from eva.memory.long_term import MemoryStore, tokens

CONFIRM_WINDOW_S = 30

_CLEAR = [
    r"^forget (?:everything|all|it all|all of it)$",
    r"^(?:delete|clear|erase) (?:all )?(?:your )?memory$",
    r"^sab (?:kuch )?(?:bhool|bhul) jao$",
    r"^सब (?:कुछ )?भूल जाओ$",
]
_FORGET = [
    r"^forget (?:about |that )?(.+)$",
    r"^(?:bhool|bhul) jao (.+)$",
    r"^(.+?) (?:bhool|bhul) jao$",
    r"^भूल जाओ (.+)$",
    r"^(.+?) भूल जाओ$",
]
_QUERY = [
    r"^what did i tell you about (.+)$",
    r"^what do you remember about (?!me$)(.+)$",
    r"^do you remember (.+)$",
    r"^(.+?) ke (?:baare|bare) mein (?:kya )?(?:bataya|kaha)(?: tha)?$",
    r"^(.+?) के बारे में (?:क्या )?(?:बताया|कहा)(?: था)?$",
]
_LIST = {
    "what do you remember", "what do you remember about me", "what do you know about me",
    "what have i told you", "show my memory", "show memories", "what is in your memory",
    "tumhe kya yaad hai", "tumhein kya yaad hai", "tujhe kya yaad hai",
    "तुम्हें क्या याद है", "तुझे क्या याद है",
}
_REMEMBER = [
    r"^remember(?: that)? (.+)$",
    r"^(?:note|save) that (.+)$",
    r"^yaad rakh(?:o|na)?(?: ki)? (.+)$",
    r"^(.+?) yaad rakh(?:o|na)$",
    r"^याद रख(?:ो|ना)?(?: कि)? (.+)$",
    r"^(.+?) याद रख(?:ो|ना)$",
]
_CONFIRM = {
    "yes", "yes forget everything", "yes forget all", "yes confirm", "confirm",
    "haan", "haan bhool jao", "haan sab bhool jao", "हाँ", "हां", "हाँ भूल जाओ", "हां भूल जाओ",
    "हाँ सब भूल जाओ", "हां सब भूल जाओ",
}
_FILLER = {"eva", "please", "pls", "प्लीज", "ईवा"}
_PUNCT = re.compile(r"[\.,!?;:\"।()\[\]{}]")


def _clean(text: str) -> str:
    """Tidy spacing and punctuation, keep the user's own wording and case."""
    words = _PUNCT.sub(" ", text or "").split()
    while words and words[0].lower() in _FILLER:
        words.pop(0)
    while words and words[-1].lower() in _FILLER:
        words.pop()
    return " ".join(words)


def _match(patterns, text):
    for p in patterns:
        m = re.match(p, text, re.IGNORECASE)
        if m:
            return m
    return None


def _reply(ok: bool, message: str, **extra) -> dict:
    out = {"outcome": "SUCCESS" if ok else "FAILED", "message": message, "capability": "memory"}
    if not ok:
        out["clear_answer"] = True   # Stage 7 rule: a clear refusal is never retried
    out.update(extra)
    return out


class MemoryAssistant:
    def __init__(self, store: Optional[MemoryStore] = None, clock=time.monotonic):
        self.store = store or MemoryStore()
        self._clock = clock
        self._pending_clear_until = 0.0

    # ---------------------------------------------------------------- main entry
    def handle(self, text: str) -> Optional[dict]:
        clean = _clean(text)
        low = clean.lower()
        if not low:
            return None

        # waiting for "yes" after "forget everything"?
        if self._pending_clear_until:
            waiting = self._clock() <= self._pending_clear_until
            self._pending_clear_until = 0.0          # one chance only
            if waiting and low in _CONFIRM:
                return self._do_clear()
            if waiting and low not in _CONFIRM and _match(_CLEAR, low):
                pass  # asked again: fall through and ask again
            elif waiting and low in ("no", "nahi", "नहीं", "cancel", "stop"):
                return _reply(True, "Okay, I kept everything.")

        if _match(_CLEAR, low):
            return self._ask_clear()
        m = _match(_FORGET, clean)
        if m:
            return self._forget(m.group(1))
        m = _match(_QUERY, clean)
        if m:
            return self._query(m.group(1))
        if low in _LIST:
            return self._list()
        m = _match(_REMEMBER, clean)
        if m:
            return self._remember(m.group(1))
        return None

    # ---------------------------------------------------------------- actions
    def _remember(self, fact: str) -> dict:
        res = self.store.add(fact)
        s = res["status"]
        if s == "saved":
            return _reply(True, "Okay, I'll remember that.", fact_id=res["fact"]["id"])
        if s == "duplicate":
            return _reply(True, "I already know that.")
        if s == "refused":
            return _reply(False, "I won't save passwords, PINs or card numbers.")
        if s == "full":
            return _reply(False, "My memory is full. Ask me to forget something first.")
        if s == "empty":
            return _reply(False, "What should I remember?")
        return _reply(False, "I couldn't save that.")

    def _list(self) -> dict:
        facts = self.store.list_all()
        if not facts:
            return _reply(True, "I don't remember anything yet.")
        recent = list(reversed(facts))[:5]
        parts = ". ".join(f["text"] for f in recent)
        more = f" And {len(facts) - 5} more." if len(facts) > 5 else ""
        n = len(facts)
        return _reply(True, f"I remember {n} thing{'s' if n != 1 else ''}. {parts}.{more}")

    def _query(self, subject: str) -> dict:
        found = self.store.find(subject, limit=3)
        if not found:
            return _reply(True, f"I don't have anything about {subject.strip()}.")
        return _reply(True, "You told me: " + ". ".join(f["text"] for _, f in found) + ".")

    def _forget(self, subject: str) -> dict:
        found = self.store.find(subject, limit=5)
        if not found:
            return _reply(True, f"I don't have anything about {subject.strip()}.")
        top = found[0][0]
        best = [f for score, f in found if score == top]
        if len(best) > 1:
            return _reply(False, f"I found {len(best)} things about that. Please say more of it, "
                                 f"or say forget everything.")
        if self.store.remove(best[0]["id"]):
            return _reply(True, "Okay, I forgot that.")
        return _reply(False, "I couldn't forget that.")

    def _ask_clear(self) -> dict:
        n = self.store.count()
        if n == 0:
            return _reply(True, "I don't remember anything, so there is nothing to forget.")
        self._pending_clear_until = self._clock() + CONFIRM_WINDOW_S
        return _reply(True, f"Do you want me to forget all {n} thing{'s' if n != 1 else ''}? "
                            f"Say yes, forget everything.", awaiting="confirm_clear")

    def _do_clear(self) -> dict:
        n = self.store.clear()
        if n is None:
            return _reply(False, "I couldn't clear my memory.")
        return _reply(True, "Okay, I forgot everything.")

    # ---------------------------------------------------------------- helper for the Brain
    def context_for(self, text: str, limit: int = 5) -> str:
        """Facts related to `text`, for the CHAT brain's prompt. '' when nothing fits."""
        found = self.store.find(text, limit=limit)
        if not found:
            return ""
        return "Things the user asked you to remember:\n" + "\n".join(f"- {f['text']}" for _, f in found)
