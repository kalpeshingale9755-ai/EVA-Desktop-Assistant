"""Wake gate: is this sentence a command, only her name, or just talk about EVA?

Pure text logic, no audio and no LLM. This is the "local first" check.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import List

from .settings import ModeSettings
from .text_utils import Token, tokenize


class Verdict(Enum):
    NONE = "none"            # the wake word is not in the sentence
    COMMAND = "command"      # "EVA open chrome"
    CALLED = "called"        # only "EVA"
    AMBIGUOUS = "ambiguous"  # "EVA is working well", "I like EVA"


@dataclass(frozen=True)
class WakeResult:
    verdict: Verdict
    command_text: str = ""
    reason: str = ""


# "EVA is ..." / "EVA was ..." sounds like talking ABOUT her, not TO her.
_THIRD_PERSON_CUES = {"is", "was", "has", "had", "will", "would", "seems", "looks", "does", "did"}
# ...but "EVA is it raining?" is a real question to her.
_QUESTION_FOLLOWERS = {"it", "there", "that", "this"}
# "I love EVA", "this is EVA": a statement, not a command with the name at the end.
_NON_COMMAND_STARTS = {
    "i", "we", "my", "our", "this", "that", "it", "its", "the", "she", "he", "they",
    "so", "and", "but", "because", "yeh", "ye", "woh", "mera", "meri", "hamara",
}


class WakeGate:
    def __init__(self, settings: ModeSettings | None = None) -> None:
        self.settings = settings or ModeSettings()
        self._wake = {w.lower() for w in self.settings.wake_words}
        self._fillers = {w.lower() for w in self.settings.leading_fillers}

    def _is_wake(self, norm: str) -> bool:
        if norm.endswith("'s"):
            norm = norm[:-2]
        return norm in self._wake

    @staticmethod
    def _join(tokens: List[Token]) -> str:
        return " ".join(t.raw for t in tokens).strip()

    def analyze(self, text: str) -> WakeResult:
        tokens = tokenize(text)
        wake_positions = [i for i, t in enumerate(tokens) if self._is_wake(t.norm)]
        if not wake_positions:
            return WakeResult(Verdict.NONE, reason="no_wake_word")

        i = wake_positions[0]
        before, after = tokens[:i], tokens[i + 1:]

        # Case 1: name at the start ("EVA ...", "hey EVA ...")
        if len(before) <= 2 and all(t.norm in self._fillers for t in before):
            if not after:
                return WakeResult(Verdict.CALLED, reason="name_only")
            first = after[0].norm
            if first in _THIRD_PERSON_CUES:
                follower = after[1].norm if len(after) > 1 else ""
                if follower not in _QUESTION_FOLLOWERS:
                    return WakeResult(Verdict.AMBIGUOUS, reason="third_person")
            return WakeResult(Verdict.COMMAND, self._join(after), "name_first")

        # Case 2: name at the end ("open chrome EVA")
        if i == len(tokens) - 1 and before:
            if before[0].norm in _NON_COMMAND_STARTS:
                return WakeResult(Verdict.AMBIGUOUS, reason="statement_about_eva")
            return WakeResult(Verdict.COMMAND, self._join(before), "name_last")

        # Case 3: name in the middle of a normal sentence
        return WakeResult(Verdict.AMBIGUOUS, reason="name_in_middle")
