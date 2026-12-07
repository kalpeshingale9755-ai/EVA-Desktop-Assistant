"""Glue used by EVA's app: one shared MailService, and the optional background monitor.

Nothing here opens a browser or crashes EVA: if email is off, not authorized, or broken,
EVA simply starts without it.
"""
from __future__ import annotations

import threading

from eva.common.logging_setup import get_logger
from eva.mail.service import MailService
from eva.mail.settings import MailSettings

log = get_logger("eva.mail.runtime")
_service: MailService | None = None
_lock = threading.Lock()


def get_mail_service() -> MailService:
    global _service
    with _lock:
        if _service is None:
            _service = MailService(MailSettings.from_env())
        return _service


def start_mail_monitor(speaker):
    """Start watching the inbox. Returns the monitor (call .stop() on exit) or None."""
    try:
        service = get_mail_service()
        if not service.settings.enabled:
            log.info("Email monitoring is off (set EVA_MAIL_ENABLED=true in .env to turn it on).")
            return None
        problem = service.readiness()
        if problem:
            log.warning("Email monitoring not started: %s", problem)
            return None
        from eva.mail.monitor import InboxMonitor
        from eva.mail.notifier import MailNotifier
        notifier = MailNotifier(service, speaker, service.settings)
        monitor = InboxMonitor(service.client, service.settings, on_new_email=notifier.on_new_email)
        monitor.start()
        log.info("Email monitoring started.")
        return monitor
    except Exception:
        log.exception("Email monitoring could not start; EVA continues without it.")
        return None
