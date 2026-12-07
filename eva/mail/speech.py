"""Small helpers that make email text safe and short enough for EVA to say or show."""
from __future__ import annotations

import re
from email.utils import parseaddr

from eva.mail.summarize import clean_text

_NAME_JUNK = re.compile(r"[^\w .'-]")


def display_name(sender: str) -> str:
    """'Asha Patil <asha@x.com>' -> 'Asha Patil'. Never returns an address or a link."""
    name, addr = parseaddr(sender or "")
    name = name or addr.split("@")[0]
    name = " ".join(_NAME_JUNK.sub("", clean_text(name, 100)).split())[:40]    # links/addresses first, then odd symbols
    return name or "someone"


def short(text: str, max_chars: int = 80) -> str:
    """One short, speakable line: links and addresses hidden, length capped."""
    return clean_text(text or "", max_chars)
