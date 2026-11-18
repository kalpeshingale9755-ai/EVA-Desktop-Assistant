"""Stage 10 - EVA learns your habits (version 1).

She only COUNTS what you do. No LLM, no cloud, fully local.
Learns:      apps you open, sites you open or search in (site NAME only), and when
             (morning / afternoon / evening / night, weekday / weekend).
Never learns: search words, file names, chat, things you asked her to remember, anything sensitive.

A habit needs at least 5 uses on at least 3 different days. It fades after 30 days without use.
Learned habits live in their own file (eva_habits.json, same folder as the typed memory), so
"learned" never mixes with "told". Nothing here ever runs an action.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

from eva.memory import long_term
from eva.memory.long_term import looks_sensitive

log = logging.getLogger("eva.habits")

MIN_COUNT, MIN_DAYS = 5, 3            # to become a habit
QUIET_MIN_COUNT, QUIET_MIN_DAYS = 10, 5   # a habit you asked her to forget needs much more to come back
DECAY_DAYS = 30                       # not seen for this long = no longer a habit
PRUNE_DAYS = 90                       # counters not seen for this long are deleted
MAX_COUNTERS = 200
MAX_DAYS_KEPT = 60
DEBOUNCE_MIN = 10                     # the same thing within 10 minutes counts once

LEARNED_CAPABILITIES = {"open_app", "open_url", "site_search"}

BUCKETS = ("morning", "afternoon", "evening", "night")
BUCKET_LABEL = {"morning": "in the morning", "afternoon": "in the afternoon",
                "evening": "in the evening", "night": "at night"}

# friendly names so "youtube.com" (open_url) and "youtube" (site_search) are ONE habit
SITE_BY_KEY = {
    "youtube": "YouTube", "youtube_music": "YouTube Music", "maps": "Google Maps",
    "google_images": "Google Images", "amazon": "Amazon", "flipkart": "Flipkart",
    "wikipedia": "Wikipedia", "spotify": "Spotify", "jiosaavn": "JioSaavn",
    "github": "GitHub", "stackoverflow": "Stack Overflow", "reddit": "Reddit",
}
SITE_BY_DOMAIN = {
    "youtube.com": "YouTube", "music.youtube.com": "YouTube Music", "youtu.be": "YouTube",
    "maps.google.com": "Google Maps", "amazon.in": "Amazon", "amazon.com": "Amazon",
    "flipkart.com": "Flipkart", "wikipedia.org": "Wikipedia", "en.wikipedia.org": "Wikipedia",
    "open.spotify.com": "Spotify", "spotify.com": "Spotify", "jiosaavn.com": "JioSaavn",
    "github.com": "GitHub", "stackoverflow.com": "Stack Overflow", "reddit.com": "Reddit",
}
# Sites with these words are never learned (best effort; the user can also say "forget that").
_PRIVATE_WORDS = re.compile(
    r"bank|netbank|paytm|phonepe|gpay|upi|wallet|insurance|income-?tax|health|medical|hospital|"
    r"porn|xxx|adult|sex|dating|casino|bet|login|signin|password|vpn", re.IGNORECASE)


def bucket_of(now: datetime) -> str:
    h = now.hour
    if 5 <= h < 12:
        return "morning"
    if 12 <= h < 17:
        return "afternoon"
    if 17 <= h < 21:
        return "evening"
    return "night"


def daytype_of(now: datetime) -> str:
    return "weekday" if now.weekday() < 5 else "weekend"


def _domain(url: str) -> str:
    u = re.sub(r"^[a-z]+://", "", (url or "").strip().lower())
    host = re.split(r"[/?#:]", u, maxsplit=1)[0]
    return host[4:] if host.startswith("www.") else host


def what_was_done(capability: str, params: dict):
    """-> (kind, display_name) or None. NEVER returns search words or file names."""
    params = params or {}
    if capability == "open_app":
        apps = params.get("apps")
        name = None
        if isinstance(apps, list) and apps and isinstance(apps[0], dict):
            name = apps[0].get("name")
        name = name or params.get("name") or (str(params.get("query", "")).title() or None)
        return ("app", str(name).strip()) if name and str(name).strip() else None
    if capability == "site_search":
        site = str(params.get("site", "")).strip().lower()
        return ("site", SITE_BY_KEY[site]) if site in SITE_BY_KEY else None
    if capability == "open_url":
        dom = _domain(params.get("url", ""))
        if not dom or "." not in dom:
            return None
        return ("site", SITE_BY_DOMAIN.get(dom, SITE_BY_DOMAIN.get(".".join(dom.split(".")[-2:]), dom)))
    return None


@dataclass
class Habit:
    key: str
    kind: str
    name: str
    count: int
    buckets: dict
    daytype: dict
    last_seen: str

    def _share(self, table: dict, which: str) -> float:
        total = sum(table.values())
        return table.get(which, 0) / total if total else 0.0

    def time_label(self) -> str:
        best = max(BUCKETS, key=lambda b: self.buckets.get(b, 0))
        return BUCKET_LABEL[best] if self._share(self.buckets, best) >= 0.6 else ""

    def day_label(self) -> str:
        wd = self._share(self.daytype, "weekday")
        return "on weekdays" if wd >= 0.8 else "on weekends" if wd <= 0.2 and sum(self.daytype.values()) else ""

    def sentence(self) -> str:
        verb = "open" if self.kind == "app" else "visit"
        parts = [f"You often {verb} {self.name}", self.time_label(), self.day_label()]
        return " ".join(p for p in parts if p)


def default_path() -> Path:
    return long_term.default_path().parent / "eva_habits.json"


class HabitTracker:
    def __init__(self, path=None, now=datetime.now):
        self.path = Path(path) if path else default_path()
        self._now = now

    # ------------------------------------------------------------ file
    def _read(self) -> dict:
        fresh = {"version": 1, "enabled": True, "counters": {}}
        try:
            if not self.path.exists():
                return fresh
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not isinstance(data.get("counters"), dict):
                raise ValueError("bad layout")
            data.setdefault("enabled", True)
            return data
        except Exception:
            log.exception("Habits file is damaged, moving it aside: %s", self.path)
            try:
                self.path.rename(self.path.with_name(self.path.name + f".bad-{int(time.time())}"))
            except Exception:
                pass
            return fresh

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    # ------------------------------------------------------------ on / off
    @property
    def enabled(self) -> bool:
        return bool(self._read().get("enabled", True))

    def set_enabled(self, value: bool) -> bool:
        try:
            data = self._read()
            data["enabled"] = bool(value)
            self._write(data)
            return self._read().get("enabled") == bool(value)     # verified by reading back
        except Exception:
            log.exception("Could not save the learning on/off setting")
            return False

    # ------------------------------------------------------------ learning
    def observe(self, capability: str, params: dict, outcome: str) -> bool:
        """Call after an action finished. Counts it only if it is learnable. Never raises."""
        try:
            if outcome != "SUCCESS" or capability not in LEARNED_CAPABILITIES:
                return False
            what = what_was_done(capability, params)
            if not what:
                return False
            kind, name = what
            if looks_sensitive(name) or _PRIVATE_WORDS.search(name):
                return False
            data = self._read()
            if not data.get("enabled", True):
                return False
            now = self._now()
            key = f"{kind}:{name.lower()}"
            c = data["counters"].setdefault(key, {
                "kind": kind, "name": name, "count": 0, "days": [],
                "buckets": {b: 0 for b in BUCKETS}, "daytype": {"weekday": 0, "weekend": 0},
                "last_seen": None, "last_at": None, "quiet": False})
            if c.get("last_at"):
                try:
                    if now - datetime.fromisoformat(c["last_at"]) < timedelta(minutes=DEBOUNCE_MIN):
                        return False          # same thing again within minutes: counts once
                except ValueError:
                    pass
            c["count"] += 1
            today = now.date().isoformat()
            if today not in c["days"]:
                c["days"] = (c["days"] + [today])[-MAX_DAYS_KEPT:]
            c["buckets"][bucket_of(now)] = c["buckets"].get(bucket_of(now), 0) + 1
            c["daytype"][daytype_of(now)] = c["daytype"].get(daytype_of(now), 0) + 1
            c["last_seen"], c["last_at"] = today, now.isoformat(timespec="seconds")
            self._prune(data, now.date())
            self._write(data)
            return True
        except Exception:
            log.exception("Habit counting failed (ignored)")
            return False

    def _prune(self, data: dict, today: date) -> None:
        cs = data["counters"]
        for k in [k for k, c in cs.items()
                  if c.get("last_seen") and (today - date.fromisoformat(c["last_seen"])).days > PRUNE_DAYS]:
            del cs[k]
        if len(cs) > MAX_COUNTERS:
            for k in sorted(cs, key=lambda k: (cs[k]["count"], cs[k].get("last_seen") or ""))[: len(cs) - MAX_COUNTERS]:
                del cs[k]

    # ------------------------------------------------------------ reading
    def habits(self) -> list:
        """Counters that are real habits today, most used first."""
        today = self._now().date()
        out = []
        for key, c in self._read()["counters"].items():
            need_count, need_days = ((QUIET_MIN_COUNT, QUIET_MIN_DAYS) if c.get("quiet")
                                     else (MIN_COUNT, MIN_DAYS))
            try:
                seen = date.fromisoformat(c["last_seen"])
            except (KeyError, TypeError, ValueError):
                continue
            if c["count"] >= need_count and len(c["days"]) >= need_days and (today - seen).days <= DECAY_DAYS:
                out.append(Habit(key, c["kind"], c["name"], c["count"], c["buckets"], c["daytype"], c["last_seen"]))
        return sorted(out, key=lambda h: (-h.count, h.name.lower()))

    def counters(self) -> dict:
        return self._read()["counters"]

    def find(self, name_query: str) -> list:
        """[(key, name)] of counters whose name matches (even ones that are not habits yet)."""
        q = " ".join((name_query or "").lower().split())
        if not q:
            return []
        return [(k, c["name"]) for k, c in self._read()["counters"].items()
                if q in c["name"].lower() or c["name"].lower() in q]

    # ------------------------------------------------------------ forgetting
    def forget(self, key: str) -> bool:
        """Wipe what was learned about this one thing. It can only come back after a lot more use."""
        try:
            data = self._read()
            c = data["counters"].get(key)
            if not c:
                return False
            data["counters"][key] = {
                "kind": c["kind"], "name": c["name"], "count": 0, "days": [],
                "buckets": {b: 0 for b in BUCKETS}, "daytype": {"weekday": 0, "weekend": 0},
                "last_seen": None, "last_at": None, "quiet": True}
            self._write(data)
            return self._read()["counters"][key]["count"] == 0
        except Exception:
            log.exception("Could not forget a habit")
            return False

    def clear(self) -> Optional[int]:
        """Forget everything learned. Returns how many things were removed, or None on failure."""
        try:
            data = self._read()
            n = len(data["counters"])
            data["counters"] = {}
            self._write(data)
            return n if self._read()["counters"] == {} else None
        except Exception:
            log.exception("Could not clear habits")
            return None
