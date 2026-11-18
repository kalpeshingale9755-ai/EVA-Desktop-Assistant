"""Stage 9a - memory store v2: typed memories, expiry, replace-on-update, migration.

File: EVA/data/eva_memory_v2.json  (same folder as the old eva_memory.json, so if you
moved the old one outside OneDrive with EVA_MEMORY_FILE, v2 goes to that folder too).

Rules (same spirit as Stage 7): a save counts only after the file is read back.
Damaged file -> moved aside (.bad-...), EVA starts fresh. Never crashes.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from datetime import date, datetime
from pathlib import Path
from typing import Optional

from eva.memory import long_term
from eva.memory.long_term import looks_sensitive, tokens
from eva.memory.memory_model import (
    MemoryItem, REPLACE_TYPES, TYPE_ORDER,
)

log = logging.getLogger("eva.memory")

MAX_ITEMS = 300
_TODAY_WORDS = re.compile(r"\b(today|tonight|aaj)\b|आज", re.IGNORECASE)


class MemoryStoreV2:
    def __init__(self, path=None, now=datetime.now, v1_path=None, auto_migrate=True):
        self._now = now
        self.v1_path = Path(v1_path) if v1_path else long_term.default_path()
        self.path = Path(path) if path else self.v1_path.parent / "eva_memory_v2.json"
        self.auto_migrate = auto_migrate

    # ------------------------------------------------------------ file
    def _read_raw(self) -> dict:
        fresh = {"version": 2, "migrated_v1": False, "items": []}
        if not self.path.exists():
            return fresh
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not isinstance(data.get("items"), list):
                raise ValueError("bad layout")
            data.setdefault("migrated_v1", False)
            data["items"] = [d for d in data["items"] if isinstance(d, dict) and d.get("statement")]
            return data
        except Exception:
            log.exception("Memory v2 file is damaged, moving it aside: %s", self.path)
            try:
                self.path.rename(self.path.with_name(self.path.name + f".bad-{int(time.time())}"))
            except Exception:
                pass
            return fresh

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)   # all-or-nothing

    def _prepared(self) -> dict:
        """Read the file, running the one-time import of the old memory file if needed."""
        data = self._read_raw()
        if self.auto_migrate and not data["migrated_v1"]:
            self._migrate_v1(data)
            self._write(data)
        return data

    def _items(self, data=None) -> list:
        data = data or self._prepared()
        return [MemoryItem.from_dict(d) for d in data["items"]]

    # ------------------------------------------------------------ migration
    def _migrate_v1(self, data: dict) -> None:
        """Old facts (just sentences) become Notes. A sentence about 'today' becomes a
        today_state that is already expired (so 'today is not my college' stops being believed)."""
        data["migrated_v1"] = True
        if not self.v1_path.exists():
            return
        try:
            old = long_term.MemoryStore(self.v1_path).list_all()
        except Exception:
            log.exception("Could not read the old memory file")
            return
        next_id = max([d.get("id", 0) for d in data["items"]] + [0]) + 1
        for fact in old:
            text = str(fact.get("text", "")).strip()
            if not text or looks_sensitive(text):
                continue
            created = datetime.fromtimestamp(fact.get("created") or self._now().timestamp())
            item = MemoryItem(id=next_id, type="note", subject="general", statement=text, raw=text,
                              created=created.isoformat(timespec="seconds"), source="told")
            if _TODAY_WORDS.search(text):
                item.type = "today_state"
                item.expires_on = created.date().isoformat()
            data["items"].append(item.to_dict())
            next_id += 1
        log.info("Imported %d old memories into v2", len(old))

    # ------------------------------------------------------------ writing
    def add(self, item: MemoryItem, on_conflict: str = "replace") -> dict:
        """-> {"status": saved|updated|duplicate|conflict|refused|full|error,
                "item": MemoryItem|None, "old": str|None, "existing": MemoryItem|None}
        on_conflict: "replace" (default) or "ask" (return 'conflict' and write nothing)."""
        out = {"status": "error", "item": None, "old": None, "existing": None}
        try:
            if looks_sensitive(item.statement) or looks_sensitive(item.raw):
                out["status"] = "refused"
                return out
            data = self._prepared()
            now = self._now()
            today = now.date()
            items = [i for i in self._items(data) if not i.purge_due(today)]   # housekeeping
            active = [i for i in items if i.valid_on(today)]

            conflict = None
            if item.type in REPLACE_TYPES and item.attribute:
                key = (item.type, item.subject, item.attribute)
                conflict = next((i for i in active if (i.type, i.subject, i.attribute) == key), None)

            if conflict:
                out["existing"] = conflict
                if conflict.statement.lower() == item.statement.lower():
                    out["status"] = "duplicate"
                    return out
                if on_conflict == "ask":
                    out["status"] = "conflict"
                    return out
                out["old"] = conflict.statement
                conflict.history = ([{"statement": conflict.statement, "until": today.isoformat()}]
                                    + list(conflict.history))[:3]
                conflict.statement, conflict.raw = item.statement, item.raw
                conflict.updated = now.isoformat(timespec="seconds")
                target, status = conflict, "updated"
            else:
                if any(i.type == item.type and i.statement.lower() == item.statement.lower()
                       and i.expires_on == item.expires_on for i in active):
                    out["status"] = "duplicate"
                    return out
                if len(items) >= MAX_ITEMS:
                    out["status"] = "full"
                    return out
                item.id = max([i.id for i in items] + [0]) + 1
                items.append(item)
                target, status = item, "saved"

            data["items"] = [i.to_dict() for i in items]
            self._write(data)
            # verify the real result: read the file back
            back = self._read_raw()["items"]
            if not any(d.get("id") == target.id and d.get("statement") == target.statement for d in back):
                return out   # status stays "error"
            out.update(status=status, item=target)
            return out
        except Exception:
            log.exception("Could not save a memory")
            return out

    def remove(self, item_id: int) -> bool:
        try:
            data = self._prepared()
            before = len(data["items"])
            data["items"] = [d for d in data["items"] if d.get("id") != item_id]
            if len(data["items"]) == before:
                return False
            self._write(data)
            return not any(d.get("id") == item_id for d in self._read_raw()["items"])
        except Exception:
            log.exception("Could not remove a memory")
            return False

    def clear(self) -> Optional[int]:
        try:
            data = self._prepared()
            n = len(data["items"])
            data["items"] = []
            self._write(data)
            return n if self._read_raw()["items"] == [] else None
        except Exception:
            log.exception("Could not clear memory")
            return None

    def purge(self) -> int:
        """Delete memories expired for more than the grace period. Call once at startup."""
        try:
            data = self._prepared()
            today = self._now().date()
            keep = [d for d in data["items"] if not MemoryItem.from_dict(d).purge_due(today)]
            removed = len(data["items"]) - len(keep)
            if removed:
                data["items"] = keep
                self._write(data)
            return removed
        except Exception:
            log.exception("Could not purge memory")
            return 0

    # ------------------------------------------------------------ reading
    def _today(self, day: Optional[date]) -> date:
        return day or self._now().date()

    def active(self, day: Optional[date] = None, types=None) -> list:
        """Memories that are true on `day` (default today), oldest first."""
        day = self._today(day)
        out = [i for i in self._items() if i.valid_on(day)]
        if types:
            out = [i for i in out if i.type in types]
        return sorted(out, key=lambda i: i.id)

    def hidden(self, day: Optional[date] = None) -> list:
        """Expired recently (kept for the grace period)."""
        day = self._today(day)
        return sorted((i for i in self._items() if i.hidden_on(day)), key=lambda i: i.id)

    def count_active(self, day: Optional[date] = None) -> int:
        return len(self.active(day))

    def grouped(self, day: Optional[date] = None) -> dict:
        """{type: [items]} in speaking order, only types that have something."""
        by_type = {}
        for i in self.active(day):
            by_type.setdefault(i.type, []).append(i)
        return {t: by_type[t] for t in TYPE_ORDER if t in by_type}

    def find(self, query: str, day: Optional[date] = None, types=None,
             include_hidden: bool = False, limit: int = 5) -> list:
        """[(score, item)], best first. A subject match counts double."""
        q = tokens(query)
        if not q:
            return []
        day = self._today(day)
        pool = [i for i in self._items() if i.valid_on(day) or (include_hidden and i.hidden_on(day))]
        scored = []
        for i in pool:
            if types and i.type not in types:
                continue
            score = (len(q & tokens(i.statement))
                     + 2 * len(q & tokens(i.subject))
                     + len(q & tokens((i.attribute or "").replace("_", " ")))
                     + len(q & tokens(i.raw)))      # 9b: the user's own words (any language) match too
            if score:
                scored.append((score, i))
        scored.sort(key=lambda s: (-s[0], -s[1].id))
        return scored[:limit]
