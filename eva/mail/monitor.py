"""Inbox monitor (Stage 3): notices NEW inbox emails and hands each one to a callback.

It only detects. It does not classify, summarize, speak or touch the UI (later stages).
No Qt in here: EVA's UI layer adapts the callback to a signal in Stage 5.
Email text only travels as data (EmailHeader). Nothing here can run a command.
"""
from __future__ import annotations

import json
import os
import threading
from typing import Callable

from eva.common.logging_setup import get_logger
from eva.mail.gmail.auth import GmailAuthError
from eva.mail.gmail.client import HistoryExpiredError
from eva.mail.mail_types import EmailHeader
from eva.mail.settings import MailSettings

log = get_logger("eva.mail.monitor")


def backoff_delay(base_s: float, failures: int, cap_s: float) -> float:
    """Wait time after `failures` errors in a row: doubles each time, never above cap_s."""
    return min(base_s * (2 ** max(failures, 0)), cap_s)


class InboxMonitor:
    def __init__(self, client, settings: MailSettings | None = None,
                 on_new_email: Callable[[EmailHeader], None] | None = None) -> None:
        self._client = client
        self._s = settings or MailSettings()
        self._on_new = on_new_email or (lambda header: None)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    # ---- state file (only ids, never email text) ---------------------------------
    def _load_state(self) -> dict:
        path = self._s.state_path()
        if not path.exists():
            return {"history_id": None, "seen_ids": []}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            hid = data.get("history_id")
            seen = [str(i) for i in data.get("seen_ids", [])]
            return {"history_id": str(hid) if hid else None, "seen_ids": seen}
        except (ValueError, OSError, AttributeError):
            log.warning("Mail state file is unreadable, starting fresh (old mail will not be announced).")
            return {"history_id": None, "seen_ids": []}

    def _save_state(self, state: dict) -> None:
        path = self._s.state_path()
        state = {"history_id": state["history_id"],
                 "seen_ids": state["seen_ids"][-self._s.seen_ids_cap:]}
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(state), encoding="utf-8")
        os.replace(tmp, path)          # atomic: never a half-written file

    def _baseline(self) -> dict:
        """Remember 'now'. Everything already in the inbox counts as old."""
        state = {"history_id": self._client.current_history_id(),
                 "seen_ids": self._client.recent_inbox_ids(self._s.baseline_inbox_ids)}
        self._save_state(state)
        return state

    # ---- one polling cycle -------------------------------------------------------
    def poll_once(self) -> list[EmailHeader]:
        with self._lock:
            state = self._load_state()
            if not state["history_id"]:
                self._baseline()
                log.info("Mail monitor ready. Existing mail will not be announced.")
                return []

            try:
                ids, new_history_id = self._client.new_inbox_message_ids(state["history_id"])
            except HistoryExpiredError:
                log.warning("Mail history expired, re-baselining. No backlog is announced.")
                self._baseline()
                return []

            seen = set(state["seen_ids"])
            ids = [i for i in ids if i not in seen]
            all_new_ids = list(ids)                               # skipped ones are marked seen too
            skipped = 0
            if len(ids) > self._s.max_new_per_poll:
                skipped = len(ids) - self._s.max_new_per_poll
                ids = ids[-self._s.max_new_per_poll:]            # keep the newest
                log.warning("Too many new emails at once, skipped %d older one(s).", skipped)

            headers = self._client.headers_for_ids(ids) if ids else []   # may raise: nothing is marked seen

            for header in headers:                                # oldest first
                try:
                    self._on_new(header)
                except Exception:
                    log.exception("on_new_email callback failed (monitor keeps running).")

            state["seen_ids"] = state["seen_ids"] + all_new_ids
            state["history_id"] = new_history_id
            self._save_state(state)
            if headers:
                log.info("Announced %d new email(s).", len(headers))
            return headers

    # ---- background thread -------------------------------------------------------
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="eva-mail-monitor", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=3)

    def _run(self) -> None:
        failures = 0
        last_error = None
        while not self._stop.is_set():
            try:
                self.poll_once()
                if failures:
                    log.info("Mail monitor recovered.")
                failures, last_error = 0, None
                delay = self._s.poll_interval_s
            except GmailAuthError as exc:
                log.warning("Mail monitor stopped: %s", exc)
                return                                    # not fixable by retrying
            except Exception as exc:
                failures += 1
                key = f"{type(exc).__name__}: {str(exc)[:80]}"
                if key != last_error:                      # one log line per error streak
                    log.warning("Mail check failed (%s). Will retry with backoff.", key)
                    last_error = key
                delay = backoff_delay(self._s.poll_interval_s, failures, self._s.backoff_max_s)
            self._stop.wait(delay)
