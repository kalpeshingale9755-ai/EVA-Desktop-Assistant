"""Stage 9b - TypedMemoryAssistant: spoken memory commands on top of the typed store.

Drop-in replacement for the Stage 9 `MemoryAssistant`:
    same  handle(text) -> dict | None        same result keys (outcome, message, capability,
                                             clear_answer, awaiting)
    same  context_for(text) -> str

    assistant = TypedMemoryAssistant(MemoryStoreV2(), generate=my_llm_adapter)

Saving:   sentence -> (secret check) -> LLM classifier -> validate_proposal -> store.add
          LLM down or nonsense -> saved as a plain Note, and EVA says so.
Speaking: EVA says the CLEAN statement back, groups "what do you remember" by type,
          and only speaks memories that are still true today.
"""
from __future__ import annotations

import logging
import time
from datetime import date, datetime
from typing import Callable, Optional

from eva.memory import memory_commands as mc
from eva.memory.classifier import classify
from eva.memory.long_term import looks_sensitive
from eva.memory.memory_model import MemoryItem, fallback_note, validate_proposal
from eva.memory.memory_store_v2 import MemoryStoreV2

log = logging.getLogger("eva.memory")

CONFIRM_WINDOW_S = 30
MAX_SPOKEN = 8
_NO = {"no", "nahi", "nahin", "नहीं", "cancel", "stop"}
_REPLACE_YES = mc._CONFIRM | {"yes change it", "yes update it", "change it", "update it",
                              "yes replace it", "replace it", "yes update", "yes change"}
LABELS = {
    "about_you": "About you", "preference": "Your preferences", "person": "About people",
    "schedule": "Your routine", "event": "Coming up", "today_state": "Today",
    "place_thing": "Places and things", "project": "Projects", "note": "Notes",
}
# if the LLM's proposal is odd in one of these ways, keep the sentence as a Note instead of failing
_FALL_BACK_ON = {"bad_proposal", "bad_type", "no_statement", "no_subject", "bad_date",
                 "event_needs_date", "event_in_past"}


def when_phrase(day: date, today: date) -> str:
    n = (day - today).days
    if n == 0:
        return "today"
    if n == 1:
        return "tomorrow"
    if 2 <= n <= 6:
        return f"in {n} days"
    return f"on {day.day} {day.strftime('%B')}"


def _reply(ok: bool, message: str, **extra) -> dict:
    out = {"outcome": "SUCCESS" if ok else "FAILED", "message": message, "capability": "memory"}
    if not ok:
        out["clear_answer"] = True     # Stage 7 rule: a clear refusal is never retried
    out.update(extra)
    return out


def _sentence(text: str) -> str:
    return text.rstrip(" .!?") + "."


class TypedMemoryAssistant:
    def __init__(self, store: Optional[MemoryStoreV2] = None, generate: Optional[Callable] = None,
                 clock=time.monotonic, now=datetime.now, llm_timeout: float = 8.0):
        self.store = store or MemoryStoreV2()
        self._generate, self._clock, self._now, self._timeout = generate, clock, now, llm_timeout
        self._pending = None
        try:
            self.store.purge()          # delete memories expired for more than 7 days
        except Exception:
            log.exception("Memory purge failed")

    # ---------------------------------------------------------------- main entry
    def handle(self, text: str) -> Optional[dict]:
        clean = mc._clean(text)
        low = clean.lower()
        if not low:
            return None

        if self._pending:                                   # waiting for yes / no?
            pend, self._pending = self._pending, None        # one chance only
            if self._clock() <= pend["until"]:
                if pend["kind"] == "clear":
                    if low in mc._CONFIRM:
                        return self._do_clear()
                    if low in _NO:
                        return _reply(True, "Okay, I kept everything.")
                    if mc._match(mc._CLEAR, low):
                        return self._ask_clear()
                elif pend["kind"] == "replace":
                    if low in _REPLACE_YES:
                        return self._do_replace(pend["item"])
                    if low in _NO:
                        return _reply(True, "Okay, I kept the old one.")
            # anything else cancels the question; carry on normally

        if mc._match(mc._CLEAR, low):
            return self._ask_clear()
        m = mc._match(mc._FORGET, clean)
        if m:
            return self._forget(m.group(1))
        m = mc._match(mc._QUERY, clean)
        if m:
            return self._query(m.group(1))
        if low in mc._LIST:
            return self._list()
        m = mc._match(mc._REMEMBER, clean)
        if m:
            return self._remember(m.group(1))
        return None

    # ---------------------------------------------------------------- remember
    def _build_item(self, sentence: str):
        """-> (item, how, error). how: 'typed' or 'note'."""
        now = self._now()
        proposal, status = classify(sentence, self._generate, now, self._timeout)
        if proposal is not None:
            item, err = validate_proposal(proposal, sentence, now)
            if item is not None:
                return item, "typed", None
            if err == "sensitive":
                return None, "note", err
            log.warning("Classifier proposal rejected (%s), saving a note instead", err)
        item, err = fallback_note(sentence, now)
        return item, "note", err

    def _remember(self, sentence: str) -> dict:
        sentence = mc._clean(sentence)
        if not sentence:
            return _reply(False, "What should I remember?")
        if looks_sensitive(sentence):                     # check BEFORE anything is sent to the LLM
            return _reply(False, "I won't save passwords, PINs or card numbers.")
        item, how, err = self._build_item(sentence)
        if item is None:
            if err == "sensitive":
                return _reply(False, "I won't save passwords, PINs or card numbers.")
            return _reply(False, "I couldn't save that.")

        res = self.store.add(item, on_conflict="ask")
        s = res["status"]
        if s == "saved":
            return _reply(True, self._saved_message(res["item"], how), fact_id=res["item"].id,
                          memory_type=res["item"].type)
        if s == "conflict":
            self._pending = {"kind": "replace", "item": item, "until": self._clock() + CONFIRM_WINDOW_S}
            return _reply(True, f"I already know this: {_sentence(res['existing'].statement)} "
                                f"Should I change it to: {_sentence(item.statement)} Say yes or no.",
                          awaiting="confirm_replace")
        if s == "duplicate":
            return _reply(True, "I already know that.")
        if s == "refused":
            return _reply(False, "I won't save passwords, PINs or card numbers.")
        if s == "full":
            return _reply(False, "My memory is full. Ask me to forget something first.")
        return _reply(False, "I couldn't save that.")

    def _saved_message(self, item: MemoryItem, how: str) -> str:
        if how == "note":
            return f"Okay, I saved that as a note: {_sentence(item.statement)}"
        msg = f"Okay, I'll remember that. {_sentence(item.statement)}"
        if item.type == "today_state":
            msg += " I'll forget it after today."
        elif item.type == "event" and item.event_date:
            msg += f" That's {when_phrase(date.fromisoformat(item.event_date), self._now().date())}."
        return msg

    def _do_replace(self, item: MemoryItem) -> dict:
        res = self.store.add(item, on_conflict="replace")
        if res["status"] in ("updated", "saved"):
            return _reply(True, f"Okay, I updated it. {_sentence(item.statement)}")
        if res["status"] == "duplicate":
            return _reply(True, "I already know that.")
        return _reply(False, "I couldn't update that.")

    # ---------------------------------------------------------------- recall
    def _list(self) -> dict:
        groups = self.store.grouped()
        total = sum(len(v) for v in groups.values())
        if not total:
            return _reply(True, "I don't remember anything yet.")
        parts, spoken = [], 0
        for mtype, items in groups.items():
            take = items[: max(0, MAX_SPOKEN - spoken)]
            if not take:
                break
            parts.append(f"{LABELS[mtype]}: " + ". ".join(i.statement for i in take) + ".")
            spoken += len(take)
        more = f" And {total - spoken} more." if total > spoken else ""
        return _reply(True, f"I remember {total} thing{'s' if total != 1 else ''}. "
                            + " ".join(parts) + more)

    def _query(self, subject: str) -> dict:
        subject = subject.strip()
        found = self.store.find(subject, limit=3)
        if found:
            items = [i for _, i in found]
            msg = "You told me: " + " ".join(_sentence(i.statement) for i in items)
            if len(items) == 1 and items[0].history:
                msg += f" Before, it was: {_sentence(items[0].history[0]['statement'])}"
            return _reply(True, msg)
        old = self.store.find(subject, include_hidden=True, limit=2)
        if old:
            i = old[0][1]
            when = when_phrase(date.fromisoformat(i.created[:10]), self._now().date())
            when = when if when != "today" else "earlier today"
            return _reply(True, f"Earlier you told me: {_sentence(i.statement)} "
                                f"That was {when}, so it may not be true now.")
        return _reply(True, f"I don't have anything about {subject}.")

    # ---------------------------------------------------------------- forget
    def _forget(self, subject: str) -> dict:
        found = self.store.find(subject, limit=5)
        if not found:
            return _reply(True, f"I don't have anything about {subject.strip()}.")
        top = found[0][0]
        best = [i for score, i in found if score == top]
        if len(best) > 1:
            return _reply(False, f"I found {len(best)} things about that. Please say more of it, "
                                 f"or say forget everything.")
        if self.store.remove(best[0].id):
            return _reply(True, f"Okay, I forgot: {_sentence(best[0].statement)}")
        return _reply(False, "I couldn't forget that.")

    def _ask_clear(self) -> dict:
        n = self.store.count_active()
        if n == 0:
            return _reply(True, "I don't remember anything, so there is nothing to forget.")
        self._pending = {"kind": "clear", "until": self._clock() + CONFIRM_WINDOW_S}
        return _reply(True, f"Do you want me to forget all {n} thing{'s' if n != 1 else ''}? "
                            f"Say yes, forget everything.", awaiting="confirm_clear")

    def _do_clear(self) -> dict:
        if self.store.clear() is None:
            return _reply(False, "I couldn't clear my memory.")
        return _reply(True, "Okay, I forgot everything.")

    # ---------------------------------------------------------------- helper for the chat Brain
    def context_for(self, text: str, limit: int = 5) -> str:
        """Memories that are true TODAY and related to `text`, for the CHAT brain's prompt."""
        found = self.store.find(text, limit=limit)
        if not found:
            return ""
        today = self._now().date()
        lines = []
        for _, i in found:
            tag = " (true only today)" if i.type == "today_state" else ""
            lines.append(f"- {i.statement}{tag}")
        return (f"Things the user asked you to remember (today is {today.isoformat()}):\n"
                + "\n".join(lines))
