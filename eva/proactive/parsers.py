"""Local phrase readers (no LLM): reminders, timers, do-not-disturb, cancel.

Each function returns None when the sentence is not for it, so the normal
pipeline (other capabilities, then the Brain) continues as before.
Recommended order in the Understanding System:
    parse_reminder  ->  parse_cancel_reminders  ->  parse_dnd
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import List, Optional, Tuple

_DEVANAGARI_DIGITS = {ord("०") + i: str(i) for i in range(10)}

_EN_SMALL = ("zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|"
             "fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty")
_TENS = "twenty|thirty|forty|fifty"
_ONES = "one|two|three|four|five|six|seven|eight|nine"
_HI = ("ek|do|teen|char|paanch|panch|chhe|chhah|saat|aath|nau|das|gyarah|barah|pandrah|bees|pachees|"
       "tees|chalis|pachas|saath")
_NUM = rf"\d+(?:\.\d+)?|(?:{_TENS})(?:[\s-](?:{_ONES}))?|{_EN_SMALL}|{_HI}"
_UNIT_ALT = r"seconds?|secs?|minutes?|mins?|mint|hours?|hrs?|ghante|ghanta|सेकंड|मिनट|घंटे|घंटा"

_WORD_VALUES = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30,
    "forty": 40, "fifty": 50, "sixty": 60,
    "ek": 1, "do": 2, "teen": 3, "char": 4, "paanch": 5, "panch": 5, "chhe": 6, "chhah": 6, "saat": 7,
    "aath": 8, "nau": 9, "das": 10, "gyarah": 11, "barah": 12, "pandrah": 15, "bees": 20, "pachees": 25,
    "tees": 30, "chalis": 40, "pachas": 50, "saath": 60,
}

_DUR = re.compile(
    rf"(?<![A-Za-z])(?:(?P<half>(?:half|aadha|adha|आधा)\s+(?:an?\s+)?)|(?P<num>{_NUM})\s*|(?P<one>an?\s+))"
    rf"(?P<unit>{_UNIT_ALT})(?![A-Za-z])",
    re.IGNORECASE,
)
_AT = re.compile(r"\bat\s+(?P<h>\d{1,2})(?::(?P<m>\d{2}))?\s*(?P<ap>[ap]\.?m\.?)?(?![A-Za-z\d])", re.IGNORECASE)
_BAJE = re.compile(r"(?<![\d:])(?P<h>\d{1,2})(?::(?P<m>\d{2}))?\s*baje", re.IGNORECASE)
_REMIND = re.compile(r"\bremind(?:er|ers)?\b|yaad\s*dil|याद\s*दिल", re.IGNORECASE)
_TIMER = re.compile(r"\btimer\b|टाइमर", re.IGNORECASE)
_PRE_PREP = re.compile(r"(?:\b(?:in|after|for|within)\s+)$", re.IGNORECASE)
_POST_PREP = re.compile(r"^\s+(?:baad|ke\s+baad|ke\s+liye|ka|mein|बाद|के\s+बाद|के\s+लिए|का)(?![A-Za-z])", re.IGNORECASE)
_BETWEEN = re.compile(r"^\s*(?:and|aur|और|,|&)?\s*$", re.IGNORECASE)
_NOISE = re.compile(
    r"\b(?:please|pls|can you|could you|will you|mujhe|"
    r"set\s+(?:a|an|the)?|add\s+(?:a|an)?|create\s+(?:a|an)?|"
    r"remind(?:er|ers)?(?:\s+me)?|yaad\s*dil\w*(?:\s+(?:do|dena|dijiye|karo))?|"
    r"laga(?:o|ana)?(?:\s+(?:do|dena))?|timer)\b|याद\s*दिल\S*|टाइमर",
    re.IGNORECASE,
)
_EDGE_WORDS = {"to", "that", "about", "ki", "ko", "ke", "ka", "liye", "for", "in", "after", "at",
               "baad", "and", "aur", "me", "की", "को", "के", "कि"}


@dataclass(frozen=True)
class ParsedReminder:
    kind: str                 # "reminder" or "timer"
    text: str                 # what to remind ("" for timers or "just remind me")
    delay_seconds: float
    due_epoch: float
    absolute: bool            # True for "at 6 pm"
    clock_label: str          # "6:00 PM" (used for absolute times)


def _clean(text: str) -> str:
    return (text or "").replace("’", "'").translate(_DEVANAGARI_DIGITS)


def _number_value(raw: str) -> float:
    raw = raw.lower().strip()
    try:
        return float(raw)
    except ValueError:
        pass
    parts = re.split(r"[\s-]+", raw)
    return float(sum(_WORD_VALUES.get(p, 0) for p in parts))


def _unit_seconds(unit: str) -> int:
    u = unit.lower()
    if u.startswith("sec") or u == "सेकंड":
        return 1
    if u.startswith("min") or u == "मिनट":
        return 60
    return 3600


def _find_durations(text: str) -> List[Tuple[int, int, float]]:
    """Returns merged duration spans: (start, end, seconds)."""
    found: List[Tuple[int, int, float]] = []
    for m in _DUR.finditer(text):
        unit = _unit_seconds(m.group("unit"))
        if m.group("half"):
            value = 0.5
        elif m.group("one"):
            value = 1.0
        else:
            value = _number_value(m.group("num"))
        found.append((m.start(), m.end(), value * unit))
    merged: List[Tuple[int, int, float]] = []
    for s, e, sec in found:
        if merged and _BETWEEN.match(text[merged[-1][1]:s]):
            ps, _, psec = merged[-1]
            merged[-1] = (ps, e, psec + sec)
        else:
            merged.append((s, e, sec))
    return merged


def parse_duration_seconds(text: str) -> Optional[float]:
    spans = _find_durations(_clean(text))
    return float(sum(sec for _, _, sec in spans)) if spans else None


def _clock_label(dt: datetime) -> str:
    return f"{dt.hour % 12 or 12}:{dt.minute:02d} {'AM' if dt.hour < 12 else 'PM'}"


def _next_clock_time(now: datetime, hour: int, minute: int, ap: Optional[str]) -> Optional[datetime]:
    if minute > 59:
        return None
    ap = (ap or "").lower().replace(".", "")
    if ap in ("am", "pm"):
        if not 1 <= hour <= 12:
            return None
        hours = [hour % 12 + (12 if ap == "pm" else 0)]
    elif 1 <= hour <= 12:
        hours = [hour % 12, hour % 12 + 12]       # no am/pm: take the soonest one
    elif 13 <= hour <= 23 or hour == 0:
        hours = [hour]
    else:
        return None
    candidates = [now.replace(hour=h, minute=minute, second=0, microsecond=0) for h in hours]
    future = [c for c in candidates if c > now]
    if future:
        return min(future)
    return min(candidates) + timedelta(days=1)


def _strip_edges(text: str) -> str:
    words = text.split()
    while words and words[0].lower().strip(".,;:!?") in _EDGE_WORDS:
        words.pop(0)
    while words and words[-1].lower().strip(".,;:!?") in _EDGE_WORDS:
        words.pop()
    return " ".join(words).strip(" .,;:")


def _safe_timestamp(dt: datetime) -> float:
    try:
        return dt.timestamp()
    except (OSError, OverflowError, ValueError):
        try:
            return (dt - datetime.fromtimestamp(0)).total_seconds()
        except Exception:
            return (dt - datetime(1970, 1, 1)).total_seconds()


def parse_reminder(text: str, now: Optional[datetime] = None) -> Optional[ParsedReminder]:
    """'remind me in 10 minutes to drink water', 'set a timer for 5 minutes',
    '10 minute baad paani peene ko yaad dilana', 'remind me at 6 pm to call mom'."""
    now = now or datetime.now()
    t = _clean(text)
    is_reminder = bool(_REMIND.search(t))
    is_timer = bool(_TIMER.search(t))
    if not (is_reminder or is_timer):
        return None

    work = t
    delay: Optional[float] = None
    absolute = False
    label = ""

    spans = _find_durations(t)
    if spans:
        delay = float(sum(sec for _, _, sec in spans))
        pieces = []
        last = 0
        for s, e, _ in spans:
            m = _PRE_PREP.search(t[:s])
            if m:
                s = m.start()
            m2 = _POST_PREP.match(t[e:])
            if m2:
                e += m2.end()
            pieces.append(t[last:s])
            last = e
        pieces.append(t[last:])
        work = " ".join(pieces)
    else:
        m = _AT.search(t) or _BAJE.search(t)
        if not m:
            return None
        due = _next_clock_time(now, int(m.group("h")), int(m.group("m") or 0), m.groupdict().get("ap"))
        if due is None:
            return None
        delay = (due - now).total_seconds()
        absolute = True
        label = _clock_label(due)
        work = t[:m.start()] + " " + t[m.end():]

    if delay is None or delay <= 0:
        return None

    kind = "reminder" if is_reminder else "timer"
    message = ""
    if kind == "reminder":
        message = _strip_edges(_NOISE.sub(" ", work))
    return ParsedReminder(
        kind=kind,
        text=message,
        delay_seconds=float(delay),
        due_epoch=_safe_timestamp(now) + delay,
        absolute=absolute,
        clock_label=label,
    )


# ---------------------------------------------------------------- cancel
_CANCEL = re.compile(r"\b(?:cancel|delete|remove|clear|hata|hatao|band)\b|हटा|रद्द", re.IGNORECASE)


def parse_cancel_reminders(text: str) -> Optional[str]:
    """Returns "reminder", "timer", "all", or None."""
    t = _clean(text).lower()
    if not _CANCEL.search(t):
        return None
    has_timer = bool(re.search(r"\btimers?\b|टाइमर", t))
    has_reminder = bool(re.search(r"\breminders?\b|रिमाइंडर", t))
    if has_timer and has_reminder:
        return "all"
    if has_timer:
        return "timer"
    if has_reminder:
        return "reminder"
    return None


# ---------------------------------------------------------------- do not disturb
_DND = re.compile(
    r"do\s*not\s+disturb|don'?t\s+disturb|dont\s+disturb|\bdnd\b|disturb\s+mat|mat\s+disturb|"
    r"डिस्टर्ब\s+मत|परेशान\s+मत",
    re.IGNORECASE,
)
_DND_OFF = re.compile(r"\b(?:off|stop|end|cancel|disable|band|hata|hatao|khatam)\b|बंद|हटा", re.IGNORECASE)


@dataclass(frozen=True)
class DndCommand:
    action: str                       # "on" or "off"
    seconds: Optional[float] = None   # None = use the default length


def parse_dnd(text: str) -> Optional[DndCommand]:
    t = _clean(text)
    if not _DND.search(t):
        return None
    if _DND_OFF.search(t):
        return DndCommand("off")
    return DndCommand("on", parse_duration_seconds(t))
