"""Stage 2 check: read one full email, or search.

Run from the project root:
  python tools/gmail_stage2.py                       # latest inbox email
  python tools/gmail_stage2.py --n 3                 # 3rd latest inbox email
  python tools/gmail_stage2.py --search "is:unread"  # list matches (Gmail search syntax)
  python tools/gmail_stage2.py --id <message_id>     # one specific email
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from eva.mail.gmail.auth import GmailAuthError          # noqa: E402
from eva.mail.gmail.client import GmailClient           # noqa: E402


def _line(e) -> str:
    when = e.date.strftime("%d %b %Y %H:%M") if e.date else "?"
    return f"{'*' if e.unread else ' '} {when} | {e.sender} | {e.subject}  [id={e.message_id}]"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=1, help="read the Nth latest inbox email")
    ap.add_argument("--search", help="Gmail search query")
    ap.add_argument("--id", help="message id")
    args = ap.parse_args()

    client = GmailClient()
    try:
        if args.search:
            results = client.search(args.search)
            print("\n".join(_line(e) for e in results) or "No matches.")
            return 0
        mid = args.id
        if not mid:
            inbox = client.list_inbox(max(args.n, 1))
            if len(inbox) < args.n:
                print("Not enough emails in the inbox.")
                return 0
            mid = inbox[args.n - 1].message_id
        m = client.get_message(mid)
    except GmailAuthError as exc:
        print(f"Gmail setup problem: {exc}")
        return 1

    h = m.header
    print(f"From:    {h.sender}\nSubject: {h.subject}\nDate:    {h.date}\nLabels:  {', '.join(m.labels)}")
    print("-" * 60)
    print(m.body_text or "(no readable text)")
    if m.truncated:
        print("\n[... body cut, it was longer ...]")
    print("-" * 60)
    if m.attachments:
        print("Attachments (not downloaded):")
        for a in m.attachments:
            print(f"  - {a.filename} ({a.mime_type}, {a.size} bytes)")
    else:
        print("No attachments.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
