"""PersonalityEngine: the one object the rest of EVA talks to."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Iterable, List, Optional

from .context_policy import ContextBuilder
from .language import Language, LanguageTracker
from .prompt_builder import build_persona_block
from .reply_shaper import ShapedReply, shape_reply
from .request_kind import RequestKind, classify_request
from .settings import PersonalitySettings, StyleProfile, norm_mode


@dataclass(frozen=True)
class TurnPlan:
    mode: str                 # "command" or "conversation"
    language: Language
    kind: RequestKind
    style: StyleProfile
    persona_block: str        # ADD to the end of the Brain system prompt
    context_text: str         # ADD to the Brain user message ("" = nothing to add)
    warnings: List[str] = field(default_factory=list)


class PersonalityEngine:
    def __init__(
        self,
        settings: Optional[PersonalitySettings] = None,
        session_turns: Optional[Callable[[int], Iterable]] = None,
        recall: Optional[Callable[[str, int], Iterable]] = None,
        habits: Optional[Callable[[int], Iterable]] = None,
    ) -> None:
        self.settings = settings or PersonalitySettings()
        self.language = LanguageTracker()
        self._builder = ContextBuilder(self.settings, session_turns, recall, habits)

    def prepare(self, user_text: str, mode) -> TurnPlan:
        mode_s = norm_mode(mode)
        lang = self.language.observe(user_text)
        kind = classify_request(user_text)
        style = self.settings.style_for(mode_s, kind.value)
        bundle = self._builder.build(user_text, mode_s, kind.value)
        return TurnPlan(
            mode=mode_s,
            language=lang,
            kind=kind,
            style=style,
            persona_block=build_persona_block(self.settings, mode_s, lang, style),
            context_text=bundle.as_text(),
            warnings=list(bundle.warnings),
        )

    def shape_reply(self, reply_text: str, plan: TurnPlan) -> ShapedReply:
        return shape_reply(reply_text, plan.style)
