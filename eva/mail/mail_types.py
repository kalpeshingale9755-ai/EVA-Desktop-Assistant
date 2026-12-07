"""Provider-neutral email types. Gmail, Outlook, ... all produce these."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from datetime import datetime


@dataclass(frozen=True)
class EmailHeader:
    """Metadata only (Stage 1). Body text comes in Stage 2.

    All text here is UNTRUSTED input from the outside world. It is data to show or
    summarize, never an instruction for EVA to follow.
    """
    message_id: str
    thread_id: str
    sender: str
    subject: str
    date: datetime | None
    snippet: str = ""
    unread: bool = False


@dataclass(frozen=True)
class AttachmentInfo:
    """Attachment METADATA only. EVA never downloads or opens attachments."""
    filename: str
    mime_type: str
    size: int = 0


@dataclass(frozen=True)
class EmailMessage:
    """A full email: header + readable body text. Everything in it is UNTRUSTED data."""
    header: EmailHeader
    body_text: str = ""
    attachments: tuple[AttachmentInfo, ...] = ()
    labels: tuple[str, ...] = ()
    truncated: bool = False          # True if the body was cut at max_body_chars
    bulk_hint: bool = False          # List-Unsubscribe / Precedence: bulk (newsletter-like mail)


class EmailCategory(str, Enum):
    IMPORTANT = "IMPORTANT"          # college, work, deadlines, bills, people waiting for an answer
    PERSONAL = "PERSONAL"            # friends and family
    PROMOTIONAL = "PROMOTIONAL"      # offers, marketing, newsletters
    OTHER = "OTHER"


@dataclass(frozen=True)
class EmailDigest:
    """Result of Stage 4 for one email. Plain data: it carries no instructions for EVA."""
    category: EmailCategory
    needs_reply: bool
    summary: str
    deadlines: tuple[str, ...] = ()
    reason: str = ""
    source: str = "rules"            # "rules" | "llm" | "fallback"
