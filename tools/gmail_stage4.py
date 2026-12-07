"""Stage 4 check: classify and summarize your latest inbox emails.

Run from the project root:
  python tools/gmail_stage4.py            # latest 3 emails
  python tools/gmail_stage4.py --n 5
  python tools/gmail_stage4.py --id <message_id>

Needs GEMINI_API_KEY in .env (same key EVA's Brain uses). Without it EVA still works,
but you only get the rules-only fallback (source = fallback).
NOTE: for emails the rules cannot decide, the subject, sender and the first part of the body
are sent to the Gemini API to be analyzed.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from eva.mail.analyzer import EmailAnalyzer             # noqa: E402
from eva.mail.gmail.auth import GmailAuthError          # noqa: E402
from eva.mail.gmail.client import GmailClient           # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=3)
    ap.add_argument("--id")
    args = ap.parse_args()

    client, analyzer = GmailClient(), EmailAnalyzer()
    try:
        ids = [args.id] if args.id else [h.message_id for h in client.list_inbox(max(args.n, 1))]
        for mid in ids:
            m = client.get_message(mid)
            d = analyzer.analyze(m)
            print("=" * 70)
            print(f"From:     {m.header.sender}\nSubject:  {m.header.subject}")
            print(f"Category: {d.category.value}   needs reply: {'yes' if d.needs_reply else 'no'}"
                  f"   [source: {d.source}]   why: {d.reason}")
            print(f"Summary:  {d.summary}")
            if d.deadlines:
                print("Deadlines: " + "; ".join(d.deadlines))
            if d.source == "fallback":
                print("(AI summary unavailable: check GEMINI_API_KEY / internet. Showing a plain preview.)")
    except GmailAuthError as exc:
        print(f"Gmail setup problem: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
