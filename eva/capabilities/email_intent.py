"""Understands what the user wants from their email, from messy speech-to-text sentences.

Real sentences EVA heard (from the log) that the first, strict version missed:
  'read my emails'  'can you read my mails'  'hey what check my emails'
  'Ek Bar check my email'  'check my letest email'

So this works on KEY WORDS, not on a rigid sentence shape:
  1. clean the sentence: lowercase, "e-mail"/"mails" -> email(s), drop filler words (hey, what, ek baar, can you ...)
  2. fix small typos in the command words ("letest" -> "latest"), but never in names after "from"/"about"
  3. refuse anything that is about writing/sending/deleting (those are later stages, or not allowed)
  4. decide ONE intent: CHECK (overview), READ (latest / from a person), FIND (list matches)

One function decides, and each capability only asks "is it mine?", so two capabilities can never both match.
Pure text in, small result out: no network, nothing is executed.
"""
from __future__ import annotations

import difflib
import re
import unicodedata
from dataclasses import dataclass

CHECK, READ, FIND = "check", "read", "find"

_BLOCK = {  # anything that is not "look at my mail": never matched here
    "send", "write", "compose", "reply", "respond", "forward", "draft", "delete", "remove",
    "archive", "mark", "unsubscribe", "spam", "trash", "cc", "bcc", "address", "password",
    "account", "settings", "signature", "template", "schedule", "attach", "download",
}
_NOISE = {
    "hey", "hi", "hello", "ok", "okay", "eva", "ek", "bar", "baar", "please", "pls", "kindly",
    "can", "could", "would", "you", "will", "bro", "boss", "sir", "mera", "meri", "mere", "my",
    "the", "me", "is", "was", "what", "whats", "where", "so", "um", "uh", "well", "just", "now",
    "zara", "mujhe", "a", "an", "there", "are", "of", "i", "it", "them", "all", "karo", "kar",
    "do", "thanks", "thank", "hai", "hain", "kya",
}
_LATEST = {"latest", "last", "newest", "recent", "aakhri"}
_READ_V = {"read", "show", "tell", "hear", "speak", "padho", "sunao", "dikhao", "get", "give", "fetch", "bolo"}
_READ_STRICT = {"read", "show", "tell", "hear", "speak", "padho", "sunao", "dikhao", "bolo"}   # "did I GET an email" is a question, not a read
_CHECK_W = {"check", "see", "any", "how", "many", "unread", "new", "aaya", "aaye", "have", "got",
            "count", "number", "anything", "naye", "dekho"}
_FIND_V = {"find", "look", "search", "dhundo", "khojo", "did", "do", "have", "got", "dhoondo"}
_FULL = {"full", "fully", "completely", "whole", "poora", "pura", "puri"}
_STOP = _FULL | {"the", "a", "an", "my", "please", "pls", "now", "thanks", "for", "me", "karo", "dikhao"}
_MARKERS = {"from", "about", "regarding", "containing", "for"}

_HINDI = {
    "ईमेल": "email", "ईमेल्स": "emails", "मेल": "email", "जीमेल": "gmail", "इनबॉक्स": "inbox",
    "चेक": "check", "पढ़ो": "read", "पढ़ें": "read", "सुनाओ": "read", "दिखाओ": "show",
    "नया": "new", "नए": "new", "आखिरी": "last", "लेटेस्ट": "latest", "खोजो": "find", "ढूंढो": "find",
}
_HINDI = {unicodedata.normalize("NFC", k): v for k, v in _HINDI.items()}

_MAILWORDS = {"mail": "email", "mails": "emails", "email": "email", "emails": "emails",
              "gmail": "gmail", "inbox": "inbox"}
_TOKEN = re.compile(r"[a-z0-9\u0900-\u097f]+")
_VOCAB = sorted(w for w in (_BLOCK | _LATEST | _READ_V | _CHECK_W | _FIND_V | _FULL | set(_MARKERS)
                            | {"email", "emails", "gmail", "inbox", "unread", "regarding", "containing"})
                if len(w) >= 5)


@dataclass(frozen=True)
class Intent:
    kind: str            # "check" | "read" | "find"
    args: dict


def tokens(text: str) -> list[str]:
    """Cleaned key words of a sentence (see module doc)."""
    t = unicodedata.normalize("NFC", (text or "").lower()).replace("\u2019", "").replace("'", "")
    t = re.sub(r"\be[\s\-]*mail", "email", t)
    t = re.sub(r"\bg[\s\-]*mail", "gmail", t)
    out: list[str] = []
    fuzzy = True                          # typo repair stops at the first marker: names stay untouched
    for raw in _TOKEN.findall(t):
        tok = _HINDI.get(raw, raw)
        tok = _MAILWORDS.get(tok, tok)
        if fuzzy and len(tok) >= 5 and tok not in _VOCAB and tok not in _NOISE:
            near = difflib.get_close_matches(tok, _VOCAB, n=1, cutoff=0.8)
            if near:
                tok = near[0]
                tok = _MAILWORDS.get(tok, tok)
        if tok in _MARKERS:
            fuzzy = False
        elif tok in _NOISE and fuzzy:         # after a marker, keep everything: a contact may be called "Boss"
            continue
        out.append(tok)
    return out


def _after(toks: list[str], markers: set[str], start: int = 0) -> str:
    """Words after the first marker, without filler, as one short string (for a person or a topic)."""
    for i in range(start, len(toks)):
        if toks[i] in markers:
            words = [w for w in toks[i + 1:] if w not in _STOP and w not in _BLOCK]
            return " ".join(words[:6])[:60]
    return ""


def parse_intent(text: str) -> Intent | None:
    toks = tokens(text)
    s = set(toks)
    if not toks or s & _BLOCK:
        return None
    strong = s & {"email", "emails"}
    weak = s & {"gmail", "inbox"}
    if not strong and not weak:
        return None
    full = bool(s & _FULL)

    if not strong:                                      # only "gmail" / "inbox": say it with check/see, never "open"
        return Intent(CHECK, {"hint": False}) if s & {"check", "see", "dekho"} and not s & _LATEST else None

    first_mail = min(i for i, w in enumerate(toks) if w in ("email", "emails"))
    if "from" in toks[first_mail:]:
        who = _after(toks, {"from"}, first_mail)
        if not who:
            return None
        if s & _FIND_V and not s & _READ_STRICT:
            return Intent(FIND, {"query": f"from:({who})"})
        return Intent(READ, {"who": who, "full": full})

    if s & {"about", "regarding", "containing"} or (s & _FIND_V and "for" in toks):
        topic = _after(toks, {"about", "regarding", "containing", "for"}, first_mail)
        return Intent(FIND, {"query": topic}) if topic else None

    if s & _LATEST:
        return Intent(READ, {"who": "", "full": full})

    if s & _READ_V:
        if "emails" in s and "email" not in s:           # "read my emails" -> overview, then offer the latest
            return Intent(CHECK, {"hint": True})
        return Intent(READ, {"who": "", "full": full})

    if s & _CHECK_W:
        return Intent(CHECK, {"hint": False})
    return None
