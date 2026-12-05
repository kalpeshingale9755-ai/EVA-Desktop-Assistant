"""EVA Stage 12a - Modes (Command / Conversation) and always-on listening.

Public pieces:
    ModeManager      decides what to do with every heard sentence
    ModeSettings     all tunable numbers and phrases in one place
    WakeGate         decides: command / only her name / just talking about EVA
    ContinuousListener  background loop that replaces the hotkey
"""
from .listener import ContinuousListener
from .mode_manager import Action, Mode, ModeDecision, ModeManager
from .settings import ModeSettings
from .wake_gate import Verdict, WakeGate, WakeResult

__all__ = [
    "ModeSettings",
    "WakeGate",
    "WakeResult",
    "Verdict",
    "ModeManager",
    "ModeDecision",
    "Mode",
    "Action",
    "ContinuousListener",
]
