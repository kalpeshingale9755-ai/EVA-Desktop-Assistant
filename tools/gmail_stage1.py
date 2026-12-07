"""Stage 1 check: connect to Gmail, open the browser if needed, print the latest inbox emails.

Run from the project root:   python tools/gmail_stage1.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from eva.mail.gmail.auth import GmailAuthError          # noqa: E402
from eva.mail.gmail.client import GmailClient           # noqa: E402


def main() -> int:
    try:
        emails = GmailClient().list_inbox()
    except GmailAuthError as exc:
        print(f"Gmail setup problem: {exc}")
        return 1
    if not emails:
        print("Inbox is empty.")
        return 0
    for e in emails:
        when = e.date.strftime("%d %b %Y %H:%M") if e.date else "?"
        flag = "*" if e.unread else " "
        print(f"{flag} {when} | {e.sender} | {e.subject}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
