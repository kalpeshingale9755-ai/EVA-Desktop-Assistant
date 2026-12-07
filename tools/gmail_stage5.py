"""Stage 5 check WITHOUT starting EVA: type what you would say, see what EVA would answer.

Run from the project root (needs EVA_MAIL_ENABLED=true in .env and Gmail authorized):
  python tools/gmail_stage5.py "check my email"
  python tools/gmail_stage5.py "read my latest email"
  python tools/gmail_stage5.py "read my latest email fully"
  python tools/gmail_stage5.py "find an email about exam"
  python tools/gmail_stage5.py            # interactive: type commands, empty line to quit
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from eva.capabilities.email_capability import register_email_capabilities   # noqa: E402
from eva.common.types import Mode                                          # noqa: E402
from eva.core.registry import CapabilityRegistry                           # noqa: E402
from eva.understanding.request import InputSource, RequestObject           # noqa: E402


def ask(registry, text: str) -> None:
    req = RequestObject(raw_text=text, clean_text=text, source=InputSource.TEXT, mode=Mode.COMMAND_MODE)
    found = registry.find(req)
    if not found:
        print("  (no email capability matched; EVA would try her other skills)")
    elif len(found) > 1:
        print("  (matched several capabilities: " + ", ".join(c.name for c, _ in found) + ")")
    else:
        cap, args = found[0]
        print(f"  [{cap.name}] " + cap.execute(args).message)


def main() -> int:
    registry = CapabilityRegistry()
    register_email_capabilities(registry)
    if len(sys.argv) > 1:
        ask(registry, " ".join(sys.argv[1:]))
        return 0
    while True:
        text = input("you> ").strip()
        if not text:
            return 0
        ask(registry, text)


if __name__ == "__main__":
    raise SystemExit(main())
