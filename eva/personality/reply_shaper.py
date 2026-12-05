"""Cuts a reply to the style limits. The first part is spoken, the rest is kept for 'continue'."""
from __future__ import annotations

import re
from dataclasses import dataclass

from .settings import StyleProfile

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?।])\s+")


@dataclass(frozen=True)
class ShapedReply:
    spoken: str      # say this out loud
    remaining: str   # the rest (empty if nothing was cut): feed it to the "continue" control
    display: str     # the full original text, for HUD subtitles


def split_sentences(text: str):
    clean = " ".join((text or "").split())
    return [s for s in _SENTENCE_SPLIT.split(clean) if s]


def shape_reply(text: str, style: StyleProfile) -> ShapedReply:
    """Takes whole sentences until the sentence or word limit is reached.
    The first sentence is always kept, even if it is long, so she never stops mid-sentence."""
    display = (text or "").strip()
    sentences = split_sentences(display)
    if not sentences:
        return ShapedReply("", "", display)

    taken = []
    words = 0
    for sentence in sentences:
        w = len(sentence.split())
        if taken and (len(taken) >= style.max_sentences or words + w > style.max_words):
            break
        taken.append(sentence)
        words += w
    return ShapedReply(" ".join(taken), " ".join(sentences[len(taken):]), display)


def reply_expects_answer(text: str) -> bool:
    """True if her reply ends with a question. In Command mode, call modes.expect_followup()
    so the user can answer without saying 'EVA' again."""
    t = (text or "").strip()
    return bool(t) and t[-1] in ("?", "？")
