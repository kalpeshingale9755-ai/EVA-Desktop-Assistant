"""Stage 4, layer 1: rules. No LLM, no network. Decides what it can, cheaply.

Order (first match wins):
  1. sender is in the user's important list   -> IMPORTANT
  2. sender is in the user's ignore list      -> PROMOTIONAL (no LLM call)
  3. Gmail label CATEGORY_PROMOTIONS          -> PROMOTIONAL (no LLM call)
  4. Gmail label CATEGORY_SOCIAL / FORUMS     -> OTHER       (no LLM call)
  5. otherwise undecided                      -> the LLM decides

The user's list is checked first on purpose: a wrongly-labelled important mail
(for example from your college) can always be rescued by adding the sender.

User rules file (%LOCALAPPDATA%\\EVA\\mail_rules.json), edit it by hand:
  {"important_senders": ["principal@college.edu", "mycollege.edu"],
   "ignore_senders":    ["noreply@shop.example"]}
An entry with "@" is an exact address; without "@" it is a domain (and its subdomains).
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from email.utils import parseaddr
from pathlib import Path

from eva.common.logging_setup import get_logger
from eva.mail.mail_types import EmailCategory, EmailMessage

log = get_logger("eva.mail.classify")


@dataclass(frozen=True)
class UserRules:
    important_senders: tuple[str, ...] = ()
    ignore_senders: tuple[str, ...] = ()


@dataclass(frozen=True)
class RuleDecision:
    category: EmailCategory | None      # None = rules could not decide
    reason: str = ""
    skip_llm: bool = False              # True = do not spend an LLM call on this email


def load_rules(path: Path) -> UserRules:
    """Read the user's rules. A missing or broken file means 'no rules', never a crash."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return UserRules()
    except (ValueError, OSError):
        log.warning("mail_rules.json is unreadable, ignoring it.")
        return UserRules()
    if not isinstance(data, dict):
        return UserRules()

    def _clean(key: str) -> tuple[str, ...]:
        items = data.get(key, [])
        if not isinstance(items, list):
            return ()
        return tuple(str(i).strip().lower() for i in items if str(i).strip())

    return UserRules(_clean("important_senders"), _clean("ignore_senders"))


def sender_address(sender: str) -> str:
    """'Asha <ASHA@College.edu>' -> 'asha@college.edu' ('' if there is none)."""
    return parseaddr(sender or "")[1].strip().lower()


def _matches(address: str, entries: tuple[str, ...]) -> bool:
    if not address:
        return False
    domain = address.rpartition("@")[2]
    for entry in entries:
        if "@" in entry:
            if address == entry:
                return True
        elif domain == entry or domain.endswith("." + entry):
            return True
    return False


def classify_by_rules(msg: EmailMessage, rules: UserRules) -> RuleDecision:
    address = sender_address(msg.header.sender)
    labels = set(msg.labels)

    if _matches(address, rules.important_senders):
        return RuleDecision(EmailCategory.IMPORTANT, "sender is in your important list")
    if _matches(address, rules.ignore_senders):
        return RuleDecision(EmailCategory.PROMOTIONAL, "sender is in your ignore list", skip_llm=True)
    if "CATEGORY_PROMOTIONS" in labels:
        return RuleDecision(EmailCategory.PROMOTIONAL, "Gmail marked it as promotion", skip_llm=True)
    if labels & {"CATEGORY_SOCIAL", "CATEGORY_FORUMS"}:
        return RuleDecision(EmailCategory.OTHER, "Gmail marked it as social/forum mail", skip_llm=True)
    return RuleDecision(None)
