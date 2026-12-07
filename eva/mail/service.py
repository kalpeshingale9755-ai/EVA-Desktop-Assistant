"""MailService: one object the EVA side talks to (capabilities and notifier).

It wraps GmailClient + EmailAnalyzer and keeps recent analyzed emails in memory, so the
same email is analyzed only once. Read-only. No Qt. Network calls are BLOCKING, so call
it from a worker thread (EVA's Core already runs capabilities off the UI thread).
"""
from __future__ import annotations

import threading
from collections import OrderedDict
from dataclasses import dataclass, field

from eva.common.logging_setup import get_logger
from eva.mail.analyzer import EmailAnalyzer
from eva.mail.mail_types import EmailDigest, EmailHeader, EmailMessage
from eva.mail.settings import MailSettings

log = get_logger("eva.mail.service")

MSG_OFF = "Email is turned off. Set EVA_MAIL_ENABLED to true in the dot env file, then restart me."
MSG_NOT_SETUP = "Gmail is not set up yet. Run the Gmail setup once, then ask me again."


@dataclass
class Overview:
    unread: int
    items: list[tuple[EmailHeader, EmailDigest | None]] = field(default_factory=list)


class MailService:
    def __init__(self, settings: MailSettings | None = None, client=None, analyzer=None) -> None:
        self.settings = settings or MailSettings()
        self._client = client
        self._injected = client is not None          # tests inject a fake client
        self._analyzer = analyzer
        self._cache: "OrderedDict[str, tuple[EmailMessage, EmailDigest]]" = OrderedDict()
        self._lock = threading.Lock()

    # ---- lazy parts (EVA starts even without Google libraries) ---------------------
    @property
    def client(self):
        if self._client is None:
            from eva.mail.gmail.client import GmailClient
            self._client = GmailClient(self.settings)
        return self._client

    @property
    def analyzer(self):
        if self._analyzer is None:
            self._analyzer = EmailAnalyzer(self.settings)
        return self._analyzer

    def readiness(self) -> str | None:
        """None when email can be used, else a sentence EVA can say. Never opens a browser."""
        if not self.settings.enabled:
            return MSG_OFF
        if not self._injected and not self.settings.token_path().exists():
            return MSG_NOT_SETUP
        return None

    # ---- analysis with a small cache ------------------------------------------------
    def analyze_id(self, message_id: str, use_llm: bool = True) -> tuple[EmailMessage, EmailDigest]:
        with self._lock:
            hit = self._cache.get(message_id)
            if hit:
                self._cache.move_to_end(message_id)
                return hit
        msg = self.client.get_message(message_id)
        digest = self.analyzer.analyze(msg, use_llm=use_llm)
        if digest.source != "fallback":              # never keep a "AI was down" result
            with self._lock:
                self._cache[message_id] = (msg, digest)
                while len(self._cache) > self.settings.cache_size:
                    self._cache.popitem(last=False)
        return msg, digest

    def cached_digest(self, message_id: str) -> EmailDigest | None:
        with self._lock:
            hit = self._cache.get(message_id)
        return hit[1] if hit else None

    # ---- what the capabilities need -------------------------------------------------
    def overview(self) -> Overview:
        unread = self.client.unread_count()
        heads = self.client.search("is:unread in:inbox", self.settings.overview_unread_shown) if unread else []
        return Overview(unread, [(h, self.cached_digest(h.message_id)) for h in heads])

    def latest(self) -> tuple[EmailMessage, EmailDigest] | None:
        heads = self.client.list_inbox(1)
        return self.analyze_id(heads[0].message_id) if heads else None

    def latest_from(self, who: str) -> tuple[EmailMessage, EmailDigest] | None:
        heads = self.client.search(f"from:({who})", 1)
        return self.analyze_id(heads[0].message_id) if heads else None

    def find(self, query: str) -> list[EmailHeader]:
        return self.client.search(query, self.settings.find_results_shown)
