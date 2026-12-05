"""ContextBuilder: decides WHAT and HOW MUCH she looks at before answering.

It does not know how memory or history are stored. You give it three small
functions (all optional). If one fails, it is skipped and the answer still works.

    session_turns(limit) -> list of (role, text), oldest first, newest last
    recall(query, limit) -> list of short strings (saved facts about the user)
    habits(limit)        -> list of short strings (learned habits)
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Callable, Iterable, List, Optional, Sequence, Tuple

from .settings import PersonalitySettings

log = logging.getLogger("eva.personality")

Turn = Tuple[str, str]  # (role, text)


def _clip(text: str, limit: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _normalize_turn(item) -> Optional[Turn]:
    if isinstance(item, dict):
        role = item.get("role") or item.get("speaker") or ""
        text = item.get("text") or item.get("content") or ""
    else:
        try:
            role, text = item
        except (TypeError, ValueError):
            return None
    text = str(text or "").strip()
    if not text:
        return None
    label = "User" if str(role).lower() in ("user", "you", "human") else "EVA"
    return (label, text)


@dataclass
class ContextBundle:
    session: List[Turn] = field(default_factory=list)
    memories: List[str] = field(default_factory=list)
    habits: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    def is_empty(self) -> bool:
        return not (self.session or self.memories or self.habits)

    def as_text(self) -> str:
        parts: List[str] = []
        if self.session:
            parts.append("Recent conversation:\n" + "\n".join(f"{r}: {t}" for r, t in self.session))
        if self.memories:
            parts.append("Known about the user:\n" + "\n".join(f"- {m}" for m in self.memories))
        if self.habits:
            parts.append("Habits (use only if relevant):\n" + "\n".join(f"- {h}" for h in self.habits))
        return "\n\n".join(parts)


class ContextBuilder:
    def __init__(
        self,
        settings: Optional[PersonalitySettings] = None,
        session_turns: Optional[Callable[[int], Iterable]] = None,
        recall: Optional[Callable[[str, int], Iterable]] = None,
        habits: Optional[Callable[[int], Iterable]] = None,
    ) -> None:
        self.settings = settings or PersonalitySettings()
        self._session = session_turns
        self._recall = recall
        self._habits = habits

    def build(self, user_text: str, mode: str, kind: str) -> ContextBundle:
        budget = self.settings.budget_for(mode, kind)
        cap = self.settings.item_max_chars
        bundle = ContextBundle()
        if budget.max_chars <= 0:
            return bundle

        if budget.session_turns > 0 and self._session:
            try:
                turns = [t for t in (_normalize_turn(x) for x in (self._session(budget.session_turns) or [])) if t]
                turns = turns[-budget.session_turns:]
                # The current message may already be saved as the last turn: do not repeat it.
                if turns and turns[-1][0] == "User" and turns[-1][1].strip() == (user_text or "").strip():
                    turns = turns[:-1]
                bundle.session = [(r, _clip(t, cap)) for r, t in turns]
            except Exception as exc:
                bundle.warnings.append(f"session history unavailable: {exc}")
                log.warning("session provider failed: %s", exc)

        if budget.memory_items > 0 and self._recall:
            try:
                items = [_clip(m, cap) for m in (self._recall(user_text, budget.memory_items) or []) if str(m).strip()]
                bundle.memories = items[: budget.memory_items]
            except Exception as exc:
                bundle.warnings.append(f"memory recall unavailable: {exc}")
                log.warning("recall provider failed: %s", exc)

        if budget.habit_items > 0 and self._habits:
            try:
                items = [_clip(h, cap) for h in (self._habits(budget.habit_items) or []) if str(h).strip()]
                bundle.habits = items[: budget.habit_items]
            except Exception as exc:
                bundle.warnings.append(f"habits unavailable: {exc}")
                log.warning("habits provider failed: %s", exc)

        self._fit(bundle, budget.max_chars)
        return bundle

    @staticmethod
    def _fit(bundle: ContextBundle, max_chars: int) -> None:
        """Too long? Drop habits first, then the last memories, then the OLDEST chat turns."""
        while len(bundle.as_text()) > max_chars:
            if bundle.habits:
                bundle.habits.pop()
            elif bundle.memories:
                bundle.memories.pop()
            elif bundle.session:
                bundle.session.pop(0)
            else:
                break
