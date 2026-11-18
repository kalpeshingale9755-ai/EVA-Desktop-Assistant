"""Stage 9b - long-term memory: facts the user TOLD EVA to remember.

- Saved in one small local JSON file (default: EVA/data/eva_memory.json). No cloud.
- Only saved when the user says so ("remember that ..."). Never silently.
- Never saves passwords, PINs, OTPs, card or ID numbers.
- A save counts only after the file is read back and the fact is really there.
- A damaged file is moved aside (.bad-...) and EVA starts fresh. She never crashes.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Optional

log = logging.getLogger("eva.memory")

MAX_FACTS = 200
MAX_FACT_CHARS = 300

_STOPWORDS = {
    "the", "a", "an", "my", "is", "are", "was", "at", "of", "to", "that", "i", "you", "your",
    "about", "me", "it", "in", "on", "for", "and", "do", "did", "what", "when", "where", "tell",
    "told", "have", "has", "be", "am", "this", "with", "remember", "eva",
    "hai", "hain", "ka", "ki", "ke", "mera", "meri", "mere", "ko", "me", "mein", "se", "tha",
    "का", "की", "के", "मेरा", "मेरी", "मेरे", "है", "हैं", "को", "में", "से", "था",
}
_WORD = re.compile(r"[\w\u0900-\u097F]+", re.UNICODE)

# Words / numbers EVA must never store.
_SENSITIVE_WORDS = re.compile(
    r"\b(password|passwd|passcode|otp|cvv|cvc|aadhaar|aadhar|ssn|api key|secret key|upi pin|atm pin|"
    r"pin(?!\s*code))\b|पासवर्ड|ओटीपी|आधार|सीवीवी",
    re.IGNORECASE,
)
_LONG_NUMBER = re.compile(r"\d(?:[ -]?\d){11,}")  # 12+ digits: card / Aadhaar like


def looks_sensitive(text: str) -> bool:
    return bool(_SENSITIVE_WORDS.search(text) or _LONG_NUMBER.search(text))


def tokens(text: str) -> set:
    out = set()
    for w in _WORD.findall((text or "").lower()):
        if w in _STOPWORDS:
            continue
        if len(w) > 3 and w.endswith("s"):
            w = w[:-1]
        out.add(w)
    return out


def default_path() -> Path:
    env = os.environ.get("EVA_MEMORY_FILE")
    if env:
        return Path(env).expanduser().resolve()
    # .../EVA/eva/memory/long_term.py -> project root is parents[2]
    return Path(__file__).resolve().parents[2] / "data" / "eva_memory.json"


class MemoryStore:
    def __init__(self, path=None, now=time.time):
        self.path = Path(path) if path else default_path()
        self._now = now

    # ---------------- file
    def _read(self) -> list:
        if not self.path.exists():
            return []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            facts = data["facts"]
            if not isinstance(facts, list):
                raise ValueError("facts is not a list")
            return [f for f in facts if isinstance(f, dict) and f.get("text")]
        except Exception:
            log.exception("Memory file is damaged, moving it aside and starting fresh: %s", self.path)
            try:
                self.path.rename(self.path.with_name(self.path.name + f".bad-{int(self._now())}"))
            except Exception:
                pass
            return []

    def _write(self, facts: list) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps({"facts": facts}, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)  # all-or-nothing: no half-written file

    # ---------------- public
    def list_all(self) -> list:
        return self._read()

    def count(self) -> int:
        return len(self._read())

    def add(self, text: str) -> dict:
        """-> {"status": saved|duplicate|refused|full|empty|error, "fact": dict|None}"""
        text = " ".join((text or "").split()).strip(" .,!?;:")
        if not text:
            return {"status": "empty", "fact": None}
        if looks_sensitive(text):
            return {"status": "refused", "fact": None}
        text = text[:MAX_FACT_CHARS]
        try:
            facts = self._read()
            if any(f["text"].lower() == text.lower() for f in facts):
                return {"status": "duplicate", "fact": None}
            if len(facts) >= MAX_FACTS:
                return {"status": "full", "fact": None}
            new_id = max([f.get("id", 0) for f in facts] + [0]) + 1
            fact = {"id": new_id, "text": text, "created": int(self._now())}
            self._write(facts + [fact])
            # verify the real result: read the file back
            if not any(f.get("id") == new_id and f["text"] == text for f in self._read()):
                return {"status": "error", "fact": None}
            return {"status": "saved", "fact": fact}
        except Exception:
            log.exception("Could not save a memory")
            return {"status": "error", "fact": None}

    def find(self, query: str, limit: int = 5) -> list:
        """Facts that share words with the query, best first. -> [(score, fact)]"""
        q = tokens(query)
        if not q:
            return []
        scored = []
        for f in self._read():
            score = len(q & tokens(f["text"]))
            if score:
                scored.append((score, f))
        scored.sort(key=lambda s: (-s[0], -s[1].get("id", 0)))
        return scored[:limit]

    def remove(self, fact_id: int) -> bool:
        try:
            facts = self._read()
            left = [f for f in facts if f.get("id") != fact_id]
            if len(left) == len(facts):
                return False
            self._write(left)
            return not any(f.get("id") == fact_id for f in self._read())
        except Exception:
            log.exception("Could not remove a memory")
            return False

    def clear(self) -> Optional[int]:
        """Remove everything. Returns how many were removed, or None if it failed."""
        try:
            n = len(self._read())
            self._write([])
            return n if self._read() == [] else None
        except Exception:
            log.exception("Could not clear memory")
            return None
