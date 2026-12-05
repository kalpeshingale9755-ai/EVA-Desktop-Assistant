"""Which language is the user speaking? English, Hindi, or Hinglish (Hindi in English letters).

Local and fast: no LLM. EVA replies in the language the user used last.
"""
from __future__ import annotations

from enum import Enum
from typing import Optional

_EDGE = ".,?!;:\"'`()[]{}<>…-–—।॥“”‘’"

# Common Hindi words written in English letters. Words that are also real English
# words ("to", "me", "do", "par") are left out on purpose.
HINGLISH_WORDS = frozenset("""
kya hai hain hoon nahi nahin mera meri mere mujhe tum tumhe tumhara aap aapko aapka
karo kar karna kardo kaise kaisa kaisi kyun kyu kab kahan kaun bhai yaar acha accha
theek thik abhi bata batao bol bolo dikhao kholo khol band chalo haan kuch sab ek aur
lekin bhi ab kal aaj namaste namaskar shukriya dhanyavad samajh samjha hua hui wala
wali chahiye chahta chahti raha rahi rahe sakte sakta sakti dena do_na
""".split())


class Language(Enum):
    ENGLISH = "english"
    HINDI = "hindi"        # Devanagari script
    HINGLISH = "hinglish"  # Hindi words in English letters, or a mix of both scripts


def _is_devanagari_letter(ch: str) -> bool:
    o = ord(ch)
    if not (0x0900 <= o <= 0x097F):
        return False
    if o in (0x0964, 0x0965):          # danda marks
        return False
    return not (0x0966 <= o <= 0x096F)  # Devanagari digits


def detect_language(text: str) -> Optional[Language]:
    """Returns None when the text has no letters at all (only numbers/symbols)."""
    dev = sum(1 for ch in text if _is_devanagari_letter(ch))
    latin = sum(1 for ch in text if ch.isascii() and ch.isalpha())
    total = dev + latin
    if total == 0:
        return None
    if dev:
        return Language.HINDI if dev / total >= 0.8 else Language.HINGLISH

    words = [w.strip(_EDGE).lower() for w in text.split()]
    words = [w for w in words if w]
    hits = sum(1 for w in words if w in HINGLISH_WORDS)
    if hits >= 2 or (hits >= 1 and len(words) <= 3):
        return Language.HINGLISH
    return Language.ENGLISH


class LanguageTracker:
    """Remembers the language of the user's last meaningful message.

    A single short English word like "ok" or "yes" does not switch the language.
    """

    def __init__(self, default: Language = Language.ENGLISH) -> None:
        self._current = default

    @property
    def current(self) -> Language:
        return self._current

    def observe(self, text: str) -> Language:
        lang = detect_language(text or "")
        if lang is None:
            return self._current
        if lang is Language.ENGLISH and len((text or "").split()) < 2:
            return self._current
        self._current = lang
        return self._current
