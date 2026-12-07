"""Stage 3 check: watch the inbox and print every NEW email as it arrives.

Run from the project root:   python tools/gmail_stage3.py
Then send yourself a test email. Press Ctrl+C to stop.
Old emails are NOT shown. Only mail that arrives while (or after the last time) this runs.
"""
import sys
import time
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from eva.mail.gmail.client import GmailClient           # noqa: E402
from eva.mail.monitor import InboxMonitor               # noqa: E402
from eva.mail.settings import MailSettings              # noqa: E402


def show(h) -> None:
    when = h.date.strftime("%d %b %Y %H:%M") if h.date else "?"
    print(f"NEW: {when} | {h.sender} | {h.subject}", flush=True)


def main() -> int:
    settings = replace(MailSettings(), poll_interval_s=15)     # fast, for the demo
    monitor = InboxMonitor(GmailClient(settings), settings, on_new_email=show)
    monitor.start()
    print("Watching your inbox (checks every 15 s). Old mail will not be shown. Ctrl+C to stop.")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nStopping...")
    finally:
        monitor.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
