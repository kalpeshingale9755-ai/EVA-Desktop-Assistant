"""Stage 11a - make text fit for the VOICE.

EVA must never read out: error codes, tracebacks, URLs, file paths, markdown symbols, emojis.
The full text always goes to the log; only the cleaned text is spoken.

    humanize(message, outcome)   technical error details are cut off, the friendly part stays
    clean_for_speech(text)       URLs, paths, markdown, symbols, emojis made speakable
"""
from __future__ import annotations

import re

try:                                   # nice site names ("youtube.com" -> "YouTube")
    from eva.memory.habits import SITE_BY_DOMAIN
except Exception:                      # the response engine works without the memory package
    SITE_BY_DOMAIN = {}

DEFAULTS = {
    "SUCCESS": "Done.", "FAILED": "Sorry, that didn't work.",
    "TIMEOUT": "That is taking too long, so I stopped.", "PARTIAL": "I only did part of that.",
    "UNKNOWN": "I tried, but I can't confirm it worked.",
}

_TECH = re.compile(
    r"\[(?:Win)?Err|WinError|Errno|Traceback|(?-i:\b[A-Z][A-Za-z]*(?:Exception|Error)\b)|HTTP\s?\d{3}|"
    r"NoneType|Permission denied|0x[0-9a-fA-F]{4,}|\bat line \d+|File \"|status code \d{3}", re.IGNORECASE)
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?\u0964])\s+")
_URL = re.compile(r"(?:https?://|www\.)[^\s<>\"')]+", re.IGNORECASE)
_WIN_PATH_FILE = re.compile(r"[A-Za-z]:\\(?:[^\\/:*?\"<>|\r\n]+\\)*[^\\/:*?\"<>|\r\n]*\.\w{1,5}")
_WIN_PATH = re.compile(r"[A-Za-z]:\\[^\s\"'<>|?*]*")
_EMOJI = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]")
_BULLET = re.compile(r"^\s*(?:[-*\u2022]|\d+[.)])\s+", re.MULTILINE)


def _fix_sentence(sentence: str) -> str:
    m = _TECH.search(sentence)
    if not m:
        return sentence
    head = sentence[: m.start()]
    cut = max(head.rfind(": "), head.rfind(" - "), head.rfind(" ("), head.rfind(" ["))
    prefix = (head[:cut] if cut > 0 else head).rstrip(" :-([,")
    letters = re.sub(r"[^A-Za-z\u0900-\u097F]", "", prefix)
    reads_like_a_sentence = bool(prefix) and (prefix[0].isupper() or "\u0900" <= prefix[0] <= "\u097F")
    if len(letters) < 8 or not reads_like_a_sentence or prefix.lower().startswith(("error", "exception")):
        return ""                                   # nothing friendly in front of the technical part
    return prefix + "."


def strip_technical(text: str) -> str:
    parts = _SENTENCE_SPLIT.split(text.strip())
    return " ".join(p for p in (_fix_sentence(s) for s in parts) if p).strip()


def humanize(message: str, outcome: str = "SUCCESS") -> str:
    """Friendly text for the voice. A message that was ONLY technical becomes a short generic sentence."""
    message = (message or "").strip()
    if not message:
        return ""
    cleaned = strip_technical(message)
    return cleaned or DEFAULTS.get(outcome, DEFAULTS["FAILED"])


def _site_or_domain(url: str) -> str:
    host = re.sub(r"^(?:https?://)?(?:www\.)?", "", url.strip().lower())
    host = re.split(r"[/?#:]", host, maxsplit=1)[0].rstrip(".,;")
    return SITE_BY_DOMAIN.get(host, host)


def _last_part(path: str) -> str:
    parts = [p for p in path.rstrip("\\ ").split("\\") if p]
    return parts[-1] if parts else ""


def clean_for_speech(text: str) -> str:
    t = text or ""
    t = _URL.sub(lambda m: _site_or_domain(m.group(0)), t)
    t = _WIN_PATH_FILE.sub(lambda m: _last_part(m.group(0)), t)
    t = _WIN_PATH.sub(lambda m: _last_part(m.group(0)), t)
    t = _EMOJI.sub("", t)
    t = _BULLET.sub("", t)                                     # list markers
    t = t.replace("**", "").replace("__", "").replace("`", "")
    t = re.sub(r"^#+\s*", "", t, flags=re.MULTILINE)
    t = re.sub(r"(\d)\s*%", r"\1 percent", t)
    t = re.sub(r"(\d)\s*\u00b0\s*C\b", r"\1 degrees Celsius", t)
    t = re.sub(r"(\d)\s*\u00b0\s*F\b", r"\1 degrees Fahrenheit", t)
    t = t.replace("&", " and ").replace("->", " to ").replace("\u2192", " to ").replace("~", "about ")
    t = re.sub(r"\s*\n+\s*", ". ", t)                          # line breaks become sentence breaks
    t = re.sub(r"([.!?])\s*\.(?=\s|$)", r"\1", t)              # no ". ." or "?."
    t = re.sub(r"\.{2,}(?!\.)", "...", t)
    t = re.sub(r"\s{2,}", " ", t)
    return t.strip()
