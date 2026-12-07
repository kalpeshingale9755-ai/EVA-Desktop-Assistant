"""Stage 4 entry point: EmailMessage -> EmailDigest (category, needs_reply, summary, deadlines).

Never raises for normal problems (no API key, no internet, rate limit, bad LLM answer):
it falls back to a rules-only digest so EVA keeps working.
"""
from __future__ import annotations

from eva.common.logging_setup import get_logger
from eva.mail.classify import UserRules, classify_by_rules, load_rules
from eva.mail.gmail.parsing import sanitize
from eva.mail.mail_types import EmailCategory, EmailDigest, EmailMessage
from eva.mail.settings import MailSettings
from eva.mail.summarize import analyze_with_llm, clean_text

log = get_logger("eva.mail.analyzer")


class EmailAnalyzer:
    def __init__(self, settings: MailSettings | None = None, gateway=None,
                 rules: UserRules | None = None) -> None:
        self._s = settings or MailSettings()
        self._gateway = gateway          # tests inject a fake; normally the Brain gateway is built on first use
        self._rules = rules              # None = read the user's rules file on every call

    def _gw(self):
        if self._gateway is None:
            # Lazy: EVA must start even if the Brain is unavailable. Reuses the existing gateway.
            from eva.brain.brain_settings import BrainSettings
            from eva.brain.gateway import make_gateway
            self._gateway = make_gateway(BrainSettings.from_env())
        return self._gateway

    def _snippet_summary(self, msg: EmailMessage) -> str:
        text = msg.header.snippet or msg.body_text[:200]
        return clean_text(sanitize(text), self._s.summary_max_chars) or "(no preview)"

    def analyze(self, msg: EmailMessage, use_llm: bool = True) -> EmailDigest:
        rules = self._rules if self._rules is not None else load_rules(self._s.rules_path())
        decision = classify_by_rules(msg, rules)

        if decision.skip_llm:
            return EmailDigest(decision.category, False, self._snippet_summary(msg),
                               (), decision.reason, "rules")
        digest = None
        try:
            if use_llm:
                digest = analyze_with_llm(self._gw(), msg, self._s, decision.category)
        except Exception as exc:                       # gateway errors, no key, offline, anything
            log.warning("Email analysis fell back to rules only (%s).", type(exc).__name__)
        if digest is None:
            return EmailDigest(decision.category or EmailCategory.OTHER, False,
                               self._snippet_summary(msg), (),
                               decision.reason or "AI unavailable", "fallback")
        return digest
