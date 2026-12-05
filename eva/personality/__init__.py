"""EVA Stage 12b - Personality: how she talks, in which language, and how much she looks at.

Main entry:  PersonalityEngine
    plan = engine.prepare(user_text, mode)        # before calling the Brain
    shaped = engine.shape_reply(reply_text, plan) # after the reply is ready
"""
from .context_policy import ContextBundle, ContextBuilder
from .engine import PersonalityEngine, TurnPlan
from .language import Language, LanguageTracker, detect_language
from .prompt_builder import build_persona_block
from .reply_shaper import ShapedReply, reply_expects_answer, shape_reply
from .request_kind import RequestKind, classify_request
from .settings import ContextBudget, PersonalitySettings, StyleProfile, norm_mode

__all__ = [
    "PersonalitySettings",
    "StyleProfile",
    "ContextBudget",
    "norm_mode",
    "Language",
    "LanguageTracker",
    "detect_language",
    "RequestKind",
    "classify_request",
    "ContextBuilder",
    "ContextBundle",
    "build_persona_block",
    "ShapedReply",
    "shape_reply",
    "reply_expects_answer",
    "PersonalityEngine",
    "TurnPlan",
]
