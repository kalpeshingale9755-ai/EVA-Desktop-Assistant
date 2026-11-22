"""Stage 11a - keep spoken answers short.

A long answer is spoken as the first 2 or 3 sentences (about 350 characters at most).
The rest is kept, and EVA offers: "Want me to continue?".
"""
from __future__ import annotations

import re

MORE_PROMPT = "Want me to continue?"
_SPLIT = re.compile(r"(?<=[.!?\u0964])\s+")


def split_sentences(text: str) -> list:
    return [s.strip() for s in _SPLIT.split(text.strip()) if s.strip()]


def shorten_text(text: str, max_sentences: int = 3, max_chars: int = 350):
    """-> (spoken, remainder).  remainder is '' when everything fits."""
    text = (text or "").strip()
    sentences = split_sentences(text)
    if len(sentences) <= max_sentences and len(text) <= max_chars:
        return text, ""
    taken, used = [], 0
    for s in sentences:
        if taken and (len(taken) >= max_sentences or used + len(s) + 1 > max_chars):
            break
        if not taken and len(s) > max_chars:             # one huge sentence: cut at a word edge
            cut = s.rfind(" ", 0, max_chars)
            cut = cut if cut > 0 else max_chars
            taken.append(s[:cut].rstrip(" ,;:") + "...")
            leftover = s[cut:].strip()
            rest = ([leftover] if leftover else []) + sentences[1:]
            return " ".join(taken), " ".join(rest)
        taken.append(s)
        used += len(s) + 1
    remainder = " ".join(sentences[len(taken):])
    return " ".join(taken), remainder
