"""Email settings. Change a value here, not inside the code."""
from __future__ import annotations

import os
from dataclasses import dataclass, replace
from pathlib import Path

GMAIL_READONLY = "https://www.googleapis.com/auth/gmail.readonly"


@dataclass(frozen=True)
class MailSettings:
    # Stage 1 = read-only. EVA cannot send, delete or modify mail with this scope.
    # Never add a wider scope without a new, explicit decision.
    gmail_scopes: tuple[str, ...] = (GMAIL_READONLY,)
    inbox_fetch_count: int = 10
    oauth_port: int = 0                      # 0 = any free port

    # ---- reading email bodies (Stage 2) ---------------------------------------
    max_body_chars: int = 8000               # longer bodies are cut (and marked truncated)
    strip_quoted_replies: bool = True        # drop "> quoted" lines and "On ... wrote:" tails

    # ---- monitoring (Stage 3) --------------------------------------------------
    enabled: bool = False                    # EVA starts the monitor only if True (wired in Stage 5)
    poll_interval_s: float = 120.0
    backoff_max_s: float = 600.0             # after errors the wait doubles, up to this
    max_new_per_poll: int = 20               # safety cap: never announce more than this at once
    state_file: str = "mail_state.json"      # stored in the same folder as the token
    seen_ids_cap: int = 500                  # how many message ids to remember
    baseline_inbox_ids: int = 100            # first run: this many current inbox ids count as "old"

    # ---- classify + summarize (Stage 4) ---------------------------------------
    rules_file: str = "mail_rules.json"      # user-editable allow/ignore lists (same folder as token)
    llm_max_chars: int = 4000                # at most this much of an email body is sent to the LLM
    llm_max_output_tokens: int = 400
    summary_max_chars: int = 400
    summary_language: str = "English"        # language of the summary EVA produces
    max_deadlines: int = 5

    # ---- EVA integration (Stage 5) ----------------------------------------------
    notify_important: bool = True            # EVA tells you about IMPORTANT mail by herself
    notify_personal: bool = True             # ... and short mentions of PERSONAL mail
    notify_ttl_s: float = 1800.0             # a mail news item waiting this long is dropped (still in "check my email")
    max_llm_per_minute: int = 6              # more new mails than this in a minute: only a count is announced
    overflow_reset_s: float = 600.0          # how long the "N more emails" counter is remembered
    cache_size: int = 50                     # analyzed emails kept in memory
    read_full_chars: int = 700               # "read it fully" speaks at most this much
    overview_unread_shown: int = 3           # "check my email" names this many unread mails
    find_results_shown: int = 3

    # credentials.json lives in eva/mail/gmail/ (not the project root)
    credentials_file: str | None = None
    # token.json is stored OUTSIDE the project (%LOCALAPPDATA%\EVA), so it can't reach GitHub
    data_dir: str | None = None
    token_file: str = "gmail_token.json"

    def credentials_path(self) -> Path:
        if self.credentials_file:
            return Path(self.credentials_file)
        return Path(__file__).resolve().parent / "gmail" / "credentials.json"

    def _base_dir(self) -> Path:
        return Path(self.data_dir) if self.data_dir else (
            Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "EVA")

    def token_path(self) -> Path:
        return self._base_dir() / self.token_file

    def rules_path(self) -> Path:
        return self._base_dir() / self.rules_file

    def state_path(self) -> Path:
        return self._base_dir() / self.state_file

    @classmethod
    def from_env(cls) -> "MailSettings":
        """EVA_MAIL_ENABLED=true in .env turns email on (default: off)."""
        try:
            from eva.brain.brain_settings import load_env_file
            load_env_file()
        except Exception:
            pass
        raw = os.environ.get("EVA_MAIL_ENABLED", "").strip().lower()
        return replace(cls(), enabled=raw in ("1", "true", "yes", "on"))
