"""Tiny text helpers (standard library only).

We split on spaces and strip punctuation by hand. We do NOT use the regex \\w,
because it can cut Hindi letters (matras) in the middle.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Sequence

_EDGE_CHARS = ".,?!;:\"'`()[]{}<>…-–—।॥“”‘’"


@dataclass(frozen=True)
class Token:
    raw: str   # as the speech engine wrote it (keeps punctuation)
    norm: str  # lowercase, punctuation removed from the edges


def normalize_phrase(phrase: str) -> List[str]:
    return phrase.replace("’", "'").lower().split()


def tokenize(text: str) -> List[Token]:
    tokens: List[Token] = []
    for raw in (text or "").split():
        norm = raw.replace("’", "'").strip(_EDGE_CHARS).lower()
        if norm:
            tokens.append(Token(raw.strip(), norm))
    return tokens


def norms(text: str) -> List[str]:
    return [t.norm for t in tokenize(text)]


def at_edge(words: Sequence[str], phrase: str) -> bool:
    """True if `phrase` is at the very start or very end of `words`."""
    p = normalize_phrase(phrase)
    n = len(p)
    if n == 0 or len(words) < n:
        return False
    return list(words[:n]) == p or list(words[-n:]) == p


def equals_phrase(words: Sequence[str], phrase: str, ignore: Sequence[str] = ()) -> bool:
    """True if `words` (minus polite words) are exactly `phrase`."""
    cleaned = [w for w in words if w not in ignore]
    return cleaned == normalize_phrase(phrase)
