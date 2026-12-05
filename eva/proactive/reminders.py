"""Reminders and timers that survive closing EVA.

ReminderStore    saves them in a small JSON file (safe write, bad file is set aside)
ReminderService  every second: finds due ones and gives them to the ProactiveSpeaker.
                 A reminder is removed ONLY after it was really delivered, so a crash
                 or a busy moment never loses it.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from dataclasses import asdict, dataclass
from typing import Callable, Dict, List, Optional, Set

from . import messages
from .models import Delivery, Priority, SpeakRequest
from .parsers import ParsedReminder
from .settings import ProactiveSettings

log = logging.getLogger("eva.proactive")


@dataclass
class Reminder:
    id: str
    kind: str               # "reminder" or "timer"
    text: str
    due_epoch: float
    created_epoch: float
    length_seconds: float   # how long it was set for (used in the timer message)


class ReminderStore:
    def __init__(self, path: str, wall: Callable[[], float] = time.time,
                 settings: Optional[ProactiveSettings] = None) -> None:
        self.path = path
        self._wall = wall
        self.settings = settings or ProactiveSettings()
        self._lock = threading.RLock()
        self._items: List[Reminder] = []
        self._load()

    # -- persistence -------------------------------------------------------
    def _load(self) -> None:
        if not os.path.exists(self.path):
            return
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            self._items = [Reminder(**item) for item in data.get("items", [])]
        except Exception:
            bad = self.path + ".bad"
            log.exception("reminder file is damaged; moved to %s", bad)
            try:
                os.replace(self.path, bad)
            except OSError:
                pass
            self._items = []

    def _save(self) -> bool:
        tmp = self.path + ".tmp"
        try:
            folder = os.path.dirname(self.path)
            if folder:
                os.makedirs(folder, exist_ok=True)
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump({"version": 1, "items": [asdict(i) for i in self._items]}, fh, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)   # the old file stays intact until the new one is complete
            return True
        except OSError:
            log.exception("could not save reminders")
            return False

    # -- public --------------------------------------------------------------
    def add(self, kind: str, text: str, delay_seconds: float, due_epoch: Optional[float] = None) -> Reminder:
        """Raises ValueError (too far / too many) or OSError (could not save)."""
        s = self.settings
        if delay_seconds <= 0 or delay_seconds > s.reminder_max_delay_seconds:
            raise ValueError("too_far")
        with self._lock:
            if len(self._items) >= s.reminder_max_items:
                raise ValueError("too_many")
            now = self._wall()
            item = Reminder(
                id=uuid.uuid4().hex[:10], kind=kind, text=(text or "").strip(),
                due_epoch=due_epoch if due_epoch is not None else now + delay_seconds,
                created_epoch=now, length_seconds=float(delay_seconds),
            )
            self._items.append(item)
            if not self._save():
                self._items.remove(item)
                raise OSError("could not save reminder")
            return item

    def remove(self, reminder_id: str) -> bool:
        with self._lock:
            before = len(self._items)
            self._items = [i for i in self._items if i.id != reminder_id]
            changed = len(self._items) != before
            if changed:
                self._save()
            return changed

    def cancel(self, kind: Optional[str] = None) -> int:
        """kind None = everything. Returns how many were removed."""
        with self._lock:
            keep = [i for i in self._items if kind is not None and i.kind != kind]
            removed = len(self._items) - len(keep)
            self._items = keep
            if removed:
                self._save()
            return removed

    def list(self) -> List[Reminder]:
        with self._lock:
            return sorted(self._items, key=lambda i: i.due_epoch)

    def due(self, now_epoch: Optional[float] = None) -> List[Reminder]:
        now = self._wall() if now_epoch is None else now_epoch
        with self._lock:
            return sorted((i for i in self._items if i.due_epoch <= now), key=lambda i: i.due_epoch)


class ReminderService:
    PREFIX = "reminder:"

    def __init__(self, store: ReminderStore, speaker, settings: Optional[ProactiveSettings] = None,
                 wall: Callable[[], float] = time.time) -> None:
        self.store = store
        self.speaker = speaker
        self.settings = settings or ProactiveSettings()
        self._wall = wall
        self._submitted: Set[str] = set()

    def add_from_parsed(self, parsed: ParsedReminder) -> Reminder:
        text = parsed.text if parsed.kind == "reminder" else ""
        return self.store.add(parsed.kind, text, parsed.delay_seconds, due_epoch=parsed.due_epoch)

    def tick(self) -> int:
        """Call about once per second. Returns how many reminders were handed to the speaker."""
        count = 0
        now = self._wall()
        for item in self.store.due(now):
            if item.id in self._submitted:
                continue
            late = (now - item.due_epoch) > self.settings.reminder_late_seconds
            if item.kind == "timer":
                texts: Dict[str, str] = messages.all_langs(lambda l, i=item: messages.timer_done(i.length_seconds, l))
            else:
                texts = messages.all_langs(lambda l, i=item, lt=late: messages.reminder_due(i.text, lt, l))
            self.speaker.submit(SpeakRequest(key=self.PREFIX + item.id, texts=texts, priority=Priority.URGENT))
            self._submitted.add(item.id)
            count += 1
        return count

    def handle_delivery(self, delivery: Delivery) -> None:
        """Connect to ProactiveSpeaker(on_delivery=...). Removes a reminder once it was delivered."""
        key = delivery.request.key
        if key.startswith(self.PREFIX):
            rid = key[len(self.PREFIX):]
            self.store.remove(rid)
            self._submitted.discard(rid)

    def cancel(self, kind: Optional[str] = None) -> int:
        for item in self.store.list():
            if kind is None or item.kind == kind:
                self.speaker.cancel(self.PREFIX + item.id)
                self._submitted.discard(item.id)
        return self.store.cancel(kind)
