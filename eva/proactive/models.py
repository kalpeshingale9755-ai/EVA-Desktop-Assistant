"""Small data classes shared by the Stage 12c modules."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum, IntEnum
from typing import Callable, Dict, Optional


class Priority(IntEnum):
    URGENT = 0   # something you asked for (reminder, timer) or a real emergency
    NORMAL = 1   # useful news (battery low, task finished)
    LOW = 2      # nice to have; only spoken in Conversation mode


class Outcome(Enum):
    SPEAK = "speak"
    SHOW = "show"    # show on screen only (she is muted or asleep)
    HOLD = "hold"    # not now, try again later
    DROP = "drop"    # no longer useful


@dataclass
class SpeakRequest:
    key: str                                   # same key = replaces the older request
    texts: Dict[str, str]                      # {"english": ..., "hindi": ..., "hinglish": ...}
    priority: Priority = Priority.NORMAL
    ttl_seconds: Optional[float] = None        # None: URGENT never expires, others use the default
    still_relevant: Optional[Callable[[], bool]] = None
    bypass_dnd: Optional[bool] = None          # None: only URGENT bypasses do-not-disturb
    created_at: float = 0.0                    # set by the speaker
    attempts: int = 0                          # failed delivery tries

    def text_for(self, language: str) -> str:
        if language in self.texts and self.texts[language]:
            return self.texts[language]
        if self.texts.get("english"):
            return self.texts["english"]
        return next((t for t in self.texts.values() if t), "")


@dataclass(frozen=True)
class AttentionState:
    """What EVA's app tells the speaker about this moment."""
    eva_speaking: bool = False
    core_busy: bool = False      # PROCESSING / EXECUTING
    mode: str = "command"        # "command" or "conversation"
    sleeping: bool = False
    muted: bool = False


@dataclass(frozen=True)
class Delivery:
    request: SpeakRequest
    how: Outcome       # SPEAK or SHOW
    text: str
