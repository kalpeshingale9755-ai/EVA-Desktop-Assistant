"""Stage 9a - the memory data model: types, fields, validation, expiry.

A memory is no longer just a sentence. Each one has a TYPE, a SUBJECT, a clean
STATEMENT and a TIME RULE, so EVA knows what she saved and when it stops being true.

    item, error = validate_proposal(proposal_dict, raw_sentence, now)

`proposal_dict` comes from the LLM classifier (Stage 9b). The LLM only PROPOSES.
This file is the CODE that decides: type must be on the list, no secrets, dates must
make sense, and the expiry is set by code, never by the LLM.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import Enum
from typing import Optional

from eva.memory.long_term import looks_sensitive

GRACE_DAYS = 7            # expired memories are hidden for 7 days, then deleted
MAX_STATEMENT = 300
MAX_SUBJECT = 40
MAX_ATTRIBUTE = 30


class MemoryType(str, Enum):
    ABOUT_YOU = "about_you"        # my name is..., I study at...
    PREFERENCE = "preference"      # I like chai, call me boss
    PERSON = "person"              # my sister likes chess
    SCHEDULE = "schedule"          # my college starts at 9 (repeating)
    EVENT = "event"                # my exam is on 5 December (one date)
    TODAY_STATE = "today_state"    # today is not my college
    PLACE_THING = "place_thing"    # my keys are in the drawer
    PROJECT = "project"            # EVA is at Stage 9
    NOTE = "note"                  # anything else


TYPE_VALUES = [t.value for t in MemoryType]
TYPE_ORDER = TYPE_VALUES  # the order EVA speaks them in
# A new fact with the same (type, subject, attribute) REPLACES the old one.
REPLACE_TYPES = {"about_you", "preference", "schedule", "place_thing", "project"}
SOURCES = {"told", "learned"}   # Stage 10 will use "learned"

_SPACES = re.compile(r"\s+")


def clean_text(text) -> str:
    return _SPACES.sub(" ", str(text or "")).strip(" \t\r\n.,!?;:")


def norm_subject(text) -> str:
    return clean_text(text).lower()[:MAX_SUBJECT].strip()


def norm_attribute(text) -> Optional[str]:
    t = re.sub(r"[^\w\u0900-\u097F]+", "_", clean_text(text).lower()).strip("_")[:MAX_ATTRIBUTE]
    return t or None


def parse_date(value) -> Optional[date]:
    """Only real ISO dates (YYYY-MM-DD). The classifier must turn 'tomorrow' into a date."""
    try:
        return date.fromisoformat(str(value).strip())
    except (ValueError, TypeError):
        return None


@dataclass
class MemoryItem:
    id: int = 0
    type: str = "note"
    subject: str = "general"
    attribute: Optional[str] = None
    statement: str = ""
    raw: str = ""
    created: str = ""                 # ISO date and time
    updated: Optional[str] = None
    event_date: Optional[str] = None  # events only
    expires_on: Optional[str] = None  # last day it is still true (inclusive); None = no expiry
    source: str = "told"
    history: list = field(default_factory=list)   # older statements that were replaced

    # ---- time rules
    def _expiry(self) -> Optional[date]:
        return parse_date(self.expires_on) if self.expires_on else None

    def valid_on(self, day: date) -> bool:
        exp = self._expiry()
        return exp is None or day <= exp

    def hidden_on(self, day: date) -> bool:
        """Expired, but still kept for GRACE_DAYS in case the user asks."""
        exp = self._expiry()
        return exp is not None and exp < day <= exp.fromordinal(exp.toordinal() + GRACE_DAYS)

    def purge_due(self, day: date) -> bool:
        exp = self._expiry()
        return exp is not None and day > exp.fromordinal(exp.toordinal() + GRACE_DAYS)

    # ---- file format
    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}

    @classmethod
    def from_dict(cls, d: dict) -> "MemoryItem":
        known = {k: d[k] for k in cls.__dataclass_fields__ if k in d}
        item = cls(**known)
        if not isinstance(item.history, list):
            item.history = []
        return item


def validate_proposal(proposal, raw: str, now: datetime):
    """-> (MemoryItem, None) or (None, error_code).

    error codes: bad_proposal, bad_type, no_statement, sensitive, no_subject,
                 bad_date, event_needs_date, event_in_past
    """
    if not isinstance(proposal, dict):
        return None, "bad_proposal"
    mtype = str(proposal.get("type", "")).strip().lower()
    if mtype not in TYPE_VALUES:
        return None, "bad_type"
    statement = clean_text(proposal.get("statement"))[:MAX_STATEMENT]
    if not statement:
        return None, "no_statement"
    raw_clean = clean_text(raw)[:MAX_STATEMENT]
    if looks_sensitive(statement) or looks_sensitive(raw_clean):
        return None, "sensitive"

    subject = norm_subject(proposal.get("subject"))
    if not subject:
        if mtype != "note":
            return None, "no_subject"
        subject = "general"
    attribute = norm_attribute(proposal.get("attribute"))

    today = now.date()
    event_date = expires_on = None
    raw_date = proposal.get("date")
    given = None
    if raw_date not in (None, ""):
        given = parse_date(raw_date)
        if given is None:
            return None, "bad_date"

    if mtype == "today_state":
        expires_on = today.isoformat()           # code decides: true only today
    elif mtype == "event":
        if given is None:
            return None, "event_needs_date"
        if given < today:
            return None, "event_in_past"
        event_date = expires_on = given.isoformat()

    item = MemoryItem(type=mtype, subject=subject, attribute=attribute, statement=statement,
                      raw=raw_clean, created=now.isoformat(timespec="seconds"),
                      event_date=event_date, expires_on=expires_on, source="told")
    return item, None


def fallback_note(raw: str, now: datetime):
    """When the LLM is down: save the sentence as a plain Note (still safety-checked)."""
    text = clean_text(raw)
    return validate_proposal({"type": "note", "subject": "general", "statement": text}, raw, now)
