"""All tunable values for Stage 12b. Change numbers here, not in the logic."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Tuple

COMMAND = "command"
CONVERSATION = "conversation"


def norm_mode(mode) -> str:
    """Accepts eva.modes.Mode, EVA's own COMMAND_MODE/CONVERSATION_MODE, or a plain string."""
    value = str(getattr(mode, "value", mode) or "").lower()
    return CONVERSATION if "conversation" in value else COMMAND


@dataclass(frozen=True)
class StyleProfile:
    max_sentences: int      # how many sentences she SPEAKS at most
    max_words: int          # soft word limit for the spoken part
    may_ask_followup: bool  # may she end with a short question?


@dataclass(frozen=True)
class ContextBudget:
    session_turns: int  # how many recent chat turns to give the Brain
    memory_items: int   # how many saved facts about the user
    habit_items: int    # how many learned habits
    max_chars: int      # hard cap for the whole context text (saves free-tier tokens)


# (mode, request kind) -> how she answers
DEFAULT_STYLES: Dict[Tuple[str, str], StyleProfile] = {
    (COMMAND, "action"):       StyleProfile(1, 18, False),
    (COMMAND, "smalltalk"):    StyleProfile(1, 18, False),
    (COMMAND, "question"):     StyleProfile(2, 35, False),
    (COMMAND, "personal"):     StyleProfile(2, 35, False),
    (COMMAND, "chat"):         StyleProfile(2, 35, False),
    (CONVERSATION, "action"):    StyleProfile(2, 30, False),
    (CONVERSATION, "smalltalk"): StyleProfile(2, 30, True),
    (CONVERSATION, "question"):  StyleProfile(3, 60, True),
    (CONVERSATION, "personal"):  StyleProfile(3, 60, True),
    (CONVERSATION, "chat"):      StyleProfile(3, 60, True),
}

# (mode, request kind) -> how much she looks at before answering
DEFAULT_BUDGETS: Dict[Tuple[str, str], ContextBudget] = {
    (COMMAND, "action"):       ContextBudget(1, 0, 0, 600),
    (COMMAND, "smalltalk"):    ContextBudget(0, 0, 0, 0),
    (COMMAND, "question"):     ContextBudget(2, 2, 0, 1200),
    (COMMAND, "personal"):     ContextBudget(2, 5, 0, 1500),
    (COMMAND, "chat"):         ContextBudget(2, 2, 0, 1200),
    (CONVERSATION, "action"):    ContextBudget(4, 1, 0, 1500),
    (CONVERSATION, "smalltalk"): ContextBudget(6, 1, 0, 1800),
    (CONVERSATION, "question"):  ContextBudget(10, 3, 0, 3500),
    (CONVERSATION, "personal"):  ContextBudget(10, 6, 3, 4000),
    (CONVERSATION, "chat"):      ContextBudget(12, 3, 2, 4000),
}


@dataclass(frozen=True)
class PersonalitySettings:
    assistant_name: str = "EVA"
    # Her voice is female, so Hindi/Hinglish replies use feminine grammar
    # ("main karti hoon"). Use "masculine" or "neutral" to change.
    self_gender: str = "feminine"
    # How Hinglish replies are written: "roman" (English letters) or "devanagari".
    hinglish_script: str = "roman"
    item_max_chars: int = 240   # one memory/habit/turn is cut after this many characters
    styles: Dict[Tuple[str, str], StyleProfile] = field(default_factory=lambda: dict(DEFAULT_STYLES))
    budgets: Dict[Tuple[str, str], ContextBudget] = field(default_factory=lambda: dict(DEFAULT_BUDGETS))

    def style_for(self, mode: str, kind: str) -> StyleProfile:
        return self.styles.get((mode, kind)) or self.styles[(COMMAND, "chat")]

    def budget_for(self, mode: str, kind: str) -> ContextBudget:
        return self.budgets.get((mode, kind)) or self.budgets[(COMMAND, "chat")]
