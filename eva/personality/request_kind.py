"""What kind of request is this? Decides how much context she needs. Local keyword rules, no LLM."""
from __future__ import annotations

from enum import Enum

from .language import _EDGE


class RequestKind(Enum):
    ACTION = "action"        # "open chrome", "set volume to 40"
    QUESTION = "question"    # "what is a GNN?"
    PERSONAL = "personal"    # "what do you know about me?"
    SMALLTALK = "smalltalk"  # "hi", "thanks", "how are you"
    CHAT = "chat"            # anything else


_SMALLTALK = (
    "hi", "hello", "hey", "thanks", "thank you", "thx", "ok", "okay", "cool", "nice",
    "good morning", "good night", "good evening", "how are you", "whats up", "what's up",
    "kaise ho", "kya haal", "kya haal hai", "shukriya", "dhanyavad", "theek hai", "thik hai",
    "namaste", "acha", "accha", "bye",
)
_PERSONAL_WORDS = {"my", "mine", "mera", "meri", "mere", "remember", "yaad", "myself"}
_PERSONAL_PHRASES = (
    "about me", "who am i", "know me", "mere baare", "mere bare", "mujhe yaad", "do you remember",
)
_ACTION_VERBS = {
    "open", "close", "search", "play", "pause", "start", "stop", "set", "turn", "take", "show",
    "find", "send", "create", "make", "run", "launch", "mute", "unmute", "increase", "decrease",
    "lower", "raise", "go", "type", "write", "save", "delete", "minimize", "maximize",
    "khol", "kholo", "band", "chalao", "chala", "dikhao", "dikha", "bhejo", "banao", "badhao",
    "ghatao", "search_karo",
}
_QUESTION_STARTS = {
    "what", "why", "how", "who", "when", "where", "which", "can", "could", "is", "are", "do",
    "does", "should", "would", "kya", "kyun", "kyu", "kaise", "kab", "kaun", "kahan", "kitna",
    "explain", "tell",
}


def _words(text: str):
    return [w.strip(_EDGE).lower() for w in text.split() if w.strip(_EDGE)]


def classify_request(text: str) -> RequestKind:
    words = _words(text or "")
    if not words:
        return RequestKind.CHAT
    joined = " ".join(words)

    if len(words) <= 4 and any(joined == p or joined.startswith(p + " ") or joined.endswith(" " + p)
                               for p in _SMALLTALK):
        return RequestKind.SMALLTALK
    if any(p in joined for p in _PERSONAL_PHRASES) or any(w in _PERSONAL_WORDS for w in words):
        return RequestKind.PERSONAL
    if words[0] in _ACTION_VERBS:
        return RequestKind.ACTION
    if "?" in text or words[0] in _QUESTION_STARTS:
        return RequestKind.QUESTION
    return RequestKind.CHAT
