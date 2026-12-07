"""MailNotifier: decides whether a NEW email is worth EVA speaking about, then hands it to
EVA's ProactiveSpeaker. The speaker decides WHEN (not while you talk, not in do-not-disturb,
not too often); this class only decides WHETHER and WHAT.

  IMPORTANT -> EVA tells you (with the summary)       PERSONAL -> short mention
  PROMOTIONAL / OTHER -> silent (still counted by "check my email")

Runs on the monitor thread. Never raises. Only text from the cleaned digest is ever spoken:
no links, no addresses, nothing the email wrote as a command.
"""
from __future__ import annotations

import time
from collections import deque

from eva.common.logging_setup import get_logger
from eva.mail import messages
from eva.mail.mail_types import EmailCategory, EmailDigest, EmailHeader
from eva.mail.settings import MailSettings
from eva.mail.speech import display_name, short
from eva.proactive.messages import all_langs
from eva.proactive.models import Priority, SpeakRequest

log = get_logger("eva.mail.notifier")


def build_request(header: EmailHeader, digest: EmailDigest, s: MailSettings) -> SpeakRequest | None:
    """Pure decision: None = stay silent."""
    name = display_name(header.sender)
    if digest.category is EmailCategory.IMPORTANT and s.notify_important:
        summary = short(digest.summary, s.summary_max_chars)      # links/addresses hidden again, just in case
        texts = all_langs(lambda lang: messages.important(name, summary, digest.needs_reply, lang))
    elif digest.category is EmailCategory.PERSONAL and s.notify_personal:
        subject = short(header.subject, 80)
        texts = all_langs(lambda lang: messages.personal(name, subject, lang))
    else:
        return None
    return SpeakRequest(key=f"mail:{header.message_id}", texts=texts,
                        priority=Priority.NORMAL, ttl_seconds=s.notify_ttl_s)


class MailNotifier:
    OVERFLOW_KEY = "mail:overflow"

    def __init__(self, service, speaker, settings: MailSettings | None = None, clock=time.monotonic) -> None:
        self._service = service
        self._speaker = speaker
        self._s = settings or service.settings
        self._clock = clock
        self._llm_times: deque[float] = deque()
        self._overflow = 0
        self._overflow_since: float | None = None

    def on_new_email(self, header: EmailHeader) -> None:
        """Give this to InboxMonitor as on_new_email."""
        try:
            now = self._clock()
            if not self._take_budget(now):
                self._note_overflow(now)
                return
            _, digest = self._service.analyze_id(header.message_id)
            request = build_request(header, digest, self._s)
            if request is not None:
                self._speaker.submit(request)
                log.info("Queued a mail notification (%s).", digest.category.value)
        except Exception as exc:
            log.warning("Could not prepare a mail notification (%s).", type(exc).__name__)

    # ---- too many mails at once: do not call the LLM for all of them -----------------
    def _take_budget(self, now: float) -> bool:
        while self._llm_times and now - self._llm_times[0] > 60:
            self._llm_times.popleft()
        if len(self._llm_times) >= self._s.max_llm_per_minute:
            return False
        self._llm_times.append(now)
        return True

    def _note_overflow(self, now: float) -> None:
        if self._overflow_since is None or now - self._overflow_since > self._s.overflow_reset_s:
            self._overflow, self._overflow_since = 0, now
        self._overflow += 1
        count = self._overflow
        self._speaker.submit(SpeakRequest(      # same key: the newest count replaces the older one
            key=self.OVERFLOW_KEY,
            texts=all_langs(lambda lang: messages.overflow(count, lang)),
            priority=Priority.NORMAL, ttl_seconds=self._s.notify_ttl_s))
