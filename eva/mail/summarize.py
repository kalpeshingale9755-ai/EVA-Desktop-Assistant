"""Stage 4, layer 2: one LLM call per undecided email, with a strict output schema.

Defenses against prompt injection:
  * the email sits between random markers and the system prompt says it is untrusted data;
  * the LLM gets NO tools (the gateway only generates text);
  * the answer must parse into the fixed schema below, anything else is thrown away;
  * unknown keys are dropped; the summary is cleaned (links removed, length capped).
"""
from __future__ import annotations

import json
import re
import secrets

from eva.mail import prompts
from eva.mail.gmail.parsing import sanitize
from eva.mail.mail_types import EmailCategory, EmailDigest, EmailMessage
from eva.mail.settings import MailSettings

_URL = re.compile(r"(https?://|www\.)\S+", re.IGNORECASE)
_ADDRESS = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def clean_text(text: str, max_chars: int) -> str:
    """Make LLM output safe to show or speak: no links, no control characters, capped length."""
    text = _ADDRESS.sub("(address)", _URL.sub("(link)", sanitize(str(text))))
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_chars:
        text = text[:max_chars].rstrip() + "..."
    return text


def _extract_json(raw: str):
    raw = _FENCE.sub("", (raw or "").strip())
    try:
        return json.loads(raw)
    except ValueError:
        pass
    start, end = raw.find("{"), raw.rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(raw[start:end + 1])
        except ValueError:
            return None
    return None


def parse_llm_output(raw: str, settings: MailSettings) -> EmailDigest | None:
    """Raw LLM text -> EmailDigest, or None if it does not match the schema."""
    data = _extract_json(raw)
    if not isinstance(data, dict):
        return None
    try:
        category = EmailCategory(str(data.get("category", "")).strip().upper())
    except ValueError:
        return None
    summary = clean_text(data.get("summary", ""), settings.summary_max_chars)
    if not summary:
        return None
    deadlines_raw = data.get("deadlines", [])
    deadlines: list[str] = []
    if isinstance(deadlines_raw, list):
        for item in deadlines_raw:
            text = clean_text(item, 80)
            if text:
                deadlines.append(text)
    return EmailDigest(
        category=category,
        needs_reply=data.get("needs_reply") is True,          # strict: only a real JSON true
        summary=summary,
        deadlines=tuple(deadlines[:settings.max_deadlines]),
        reason=clean_text(data.get("reason", ""), 120),
        source="llm",
    )


def analyze_with_llm(gateway, msg: EmailMessage, settings: MailSettings,
                     forced_category: EmailCategory | None = None) -> EmailDigest | None:
    """One LLM call. Returns None if the answer is unusable. Gateway errors propagate."""
    h = msg.header
    token = secrets.token_hex(8)
    user_text = prompts.build_user_message(
        token=token,
        sender=h.sender,
        subject=h.subject,
        date=h.date.isoformat() if h.date else "unknown",
        attachment_names=[a.filename for a in msg.attachments[:5]],
        attachment_count=len(msg.attachments),
        bulk_hint=msg.bulk_hint,
        body=msg.body_text[:settings.llm_max_chars],
        forced_category=forced_category.value if forced_category else None,
    )
    system = prompts.build_system_prompt(settings.summary_language, settings.max_deadlines)
    raw = gateway.generate(
        system, [("user", user_text)],
        temperature=0.0,
        max_output_tokens=settings.llm_max_output_tokens,
        response_mime_type="application/json",
    )
    digest = parse_llm_output(raw, settings)
    if digest is None:
        return None
    if forced_category is not None:                            # the user's rules win
        digest = EmailDigest(category=forced_category, needs_reply=digest.needs_reply,
                             summary=digest.summary, deadlines=digest.deadlines,
                             reason="user rule", source="llm")
    if digest.category is EmailCategory.PROMOTIONAL and digest.needs_reply:
        digest = EmailDigest(digest.category, False, digest.summary, digest.deadlines,
                             digest.reason, digest.source)
    return digest
