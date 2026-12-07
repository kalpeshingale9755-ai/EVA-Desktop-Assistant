"""Adds the two small Stage 5 hooks to EVA's existing files. Safe to run twice.

  python tools/apply_stage5_wiring.py            # apply
  python tools/apply_stage5_wiring.py --check    # only show what it would do

  eva/capabilities/defaults.py : 1 import + 1 line registering the email capabilities
  eva/app.py                   : starts the mail monitor (does nothing unless EVA_MAIL_ENABLED=true)

A backup copy (.bak_stage5) is written next to each file before it is changed.
Keeps the file's own line endings (Windows CRLF or LF).
"""
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

EDITS = [
    (ROOT / "eva" / "capabilities" / "defaults.py", [
        ("from eva.capabilities.close_app import CloseAppCapability\n",
         "from eva.capabilities.email_capability import register_email_capabilities\n",
         "email_capability import register_email_capabilities"),
        ("    register_quick_capabilities(registry)\n",
         "    register_email_capabilities(registry)\n",
         "    register_email_capabilities(registry)"),
    ]),
    (ROOT / "eva" / "app.py", [
        ("    core_runner.core.proactive = proactive\n",
         "\n    # Stage 5: Gmail notifications (off unless EVA_MAIL_ENABLED=true and Gmail is authorized)\n"
         "    from eva.mail.runtime import start_mail_monitor\n"
         "    mail_monitor = start_mail_monitor(proactive)\n"
         "    if mail_monitor is not None:\n"
         "        app.aboutToQuit.connect(mail_monitor.stop)\n",
         "start_mail_monitor"),
    ]),
]


def apply(path: Path, edits, check_only: bool) -> bool:
    raw = path.read_bytes()
    nl = "\r\n" if b"\r\n" in raw else "\n"
    text = raw.decode("utf-8")
    changed = False
    for anchor, addition, marker in edits:
        if marker in text:
            print(f"  already done: {marker!r}")
            continue
        a = anchor.replace("\n", nl)
        if text.count(a) != 1:
            print(f"  PROBLEM: could not find the place to edit in {path.name}: {anchor.strip()!r}")
            return False
        text = text.replace(a, a + addition.replace("\n", nl))
        changed = True
        print(f"  will add: {marker!r}")
    if changed and not check_only:
        shutil.copy2(path, path.with_name(path.name + ".bak_stage5"))
        path.write_bytes(text.encode("utf-8"))
    return True


def main() -> int:
    check_only = "--check" in sys.argv
    ok = True
    for path, edits in EDITS:
        print(path.relative_to(ROOT))
        ok = apply(path, edits, check_only) and ok
    print("Check only, nothing written." if check_only else ("Done." if ok else "Stopped: see PROBLEM above."))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
