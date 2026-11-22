"""Stage 11b - pick the right online voice for the language of a reply.

- Mostly Hindi in Devanagari script  -> the Hindi voice (hi-IN-SwaraNeural)
- English, and Hinglish written in English letters -> the normal Indian English voice (en-IN-NeerjaNeural),
  which reads Hinglish well.
The offline fallback voice is not touched here.
"""
from __future__ import annotations

import re

DEFAULT_HINDI_VOICE = "hi-IN-SwaraNeural"
_DEVA = re.compile(r"[\u0900-\u097F]")
_LATIN = re.compile(r"[A-Za-z]")


def script_counts(text: str):
    t = text or ""
    return len(_DEVA.findall(t)), len(_LATIN.findall(t))


def detect_language(text: str) -> str:
    """'hi' (mostly Devanagari), 'mixed' (some Devanagari), 'en' (Latin letters only), 'none' (no letters)."""
    deva, latin = script_counts(text)
    if not deva and not latin:
        return "none"
    if not deva:
        return "en"
    return "hi" if deva / (deva + latin) >= 0.7 else "mixed"


def choose_edge_voice(text: str, default_voice: str, hindi_voice: str = DEFAULT_HINDI_VOICE,
                      threshold: float = 0.3) -> str:
    """The Hindi voice when at least `threshold` of the letters are Devanagari, else the default voice."""
    deva, latin = script_counts(text)
    if deva + latin == 0:
        return default_voice
    return hindi_voice if deva / (deva + latin) >= threshold else default_voice
