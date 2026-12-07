"""Email capabilities (Stage 5). What the user said is understood by email_intent.py. 
All READ-ONLY, so Risk.LOW. They cannot send, delete or change mail.

  "check my email" / "any new emails"          -> unread count + the latest unread senders
  "read my latest email" / "read the email from Asha" [fully]  -> summary (or the start of the body)
  "find an email about the exam form"          -> up to 3 matching emails

Wording note: "search ... for ..." is taken by EVA's web search before capabilities are asked,
so for email search say "find" / "look for".

Email text is data: it is only ever spoken, never executed or used as a command.
The user's own words become Gmail search words only as plain letters and digits (email_intent.tokens()),
so search operators cannot be smuggled in.
"""
from __future__ import annotations

from eva.capabilities.email_intent import CHECK, FIND, READ, parse_intent
from eva.common.logging_setup import get_logger
from eva.common.types import TaskOutcome
from eva.core.capability import Capability, CapabilityResult, Risk
from eva.mail.speech import display_name, short
from eva.mail.summarize import clean_text
from eva.understanding.request import RequestObject

log = get_logger("eva.capabilities.email")

MSG_UNREACHABLE = "I couldn't reach Gmail right now. Please try again in a moment."
MSG_AUTH = "Gmail needs to be set up again. Run the Gmail setup once, then ask me again."


# ---- wording (pure functions, easy to test) ----------------------------------------
def _plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def format_overview(ov, shown: int = 3, hint: bool = False) -> str:
    if ov.unread == 0:
        return "You have no unread emails."
    text = f"You have {_plural(ov.unread, 'unread email')}."
    items = ov.items[:shown]
    if items:
        parts = [f"{display_name(h.sender)} about {short(h.subject, 60)}" for h, _ in items]
        text += " The latest " + ("is from " if len(parts) == 1 else "are from ")
        text += parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + ", and " + parts[-1]
        text += "."
        important = [display_name(h.sender) for h, d in items
                     if d is not None and d.category.value == "IMPORTANT"]
        if important:
            text += " Looks important: " + ", ".join(important) + "."
        if hint:
            text += " Say: read my latest email, to hear one."
    return text


def format_read(msg, digest, full: bool, full_chars: int = 700) -> str:
    h = msg.header
    text = f"Email from {display_name(h.sender)}, subject: {short(h.subject, 100)}."
    if full:
        body = clean_text(msg.body_text, full_chars + 1)
        if not body:
            text += " It has no readable text."
        else:
            cut = len(body) > full_chars or msg.truncated
            text += " " + body[:full_chars].rstrip()
            if cut:
                text += " ... That's the start of it."
    else:
        text += " " + digest.summary
        if digest.deadlines:
            text += " Deadline: " + "; ".join(digest.deadlines) + "."
        if digest.needs_reply and digest.source == "llm":
            text += " It looks like it needs a reply."
    if msg.attachments:
        text += f" It has {_plural(len(msg.attachments), 'attachment')}."
    return text


def format_find(headers) -> str:
    if not headers:
        return "I couldn't find any email like that."
    parts = [f"{display_name(h.sender)}, {short(h.subject, 60)}" for h in headers]
    return f"I found {_plural(len(parts), 'email')}. " + "; ".join(parts) + "."


# ---- shared behaviour ----------------------------------------------------------------
class _EmailCapability(Capability):
    risk = Risk.LOW

    def __init__(self, service) -> None:
        self._svc = service

    def verify(self, args: dict, result: CapabilityResult) -> bool:
        return bool((result.message or "").strip())      # a read-only answer is fine if there is one

    def _safe(self, fn) -> CapabilityResult:
        problem = self._svc.readiness()
        if problem:
            return CapabilityResult(TaskOutcome.FAILED, problem)
        try:
            return fn()
        except Exception as exc:
            name = type(exc).__name__
            log.warning("%s failed (%s).", self.name, name)
            msg = MSG_AUTH if name == "GmailAuthError" else MSG_UNREACHABLE
            return CapabilityResult(TaskOutcome.FAILED, msg, {"detail": name})


class EmailCheckCapability(_EmailCapability):
    name = "email_check"
    description = "Say how many unread emails there are and who the latest are from."
    timeout_s = 15.0

    def match(self, request: RequestObject) -> dict | None:
        i = parse_intent(request.clean_text)
        return dict(i.args) if i and i.kind == CHECK else None

    def execute(self, args: dict) -> CapabilityResult:
        def run():
            ov = self._svc.overview()
            return CapabilityResult(TaskOutcome.SUCCESS,
                                    format_overview(ov, self._svc.settings.overview_unread_shown,
                                                    bool(args.get("hint"))))
        return self._safe(run)


class EmailReadCapability(_EmailCapability):
    name = "email_read"
    description = "Read the latest email, or the latest one from a person (summary, or the start of it)."
    timeout_s = 30.0           # fetch + AI summary

    def match(self, request: RequestObject) -> dict | None:
        i = parse_intent(request.clean_text)
        return dict(i.args) if i and i.kind == READ else None

    def execute(self, args: dict) -> CapabilityResult:
        def run():
            who = args.get("who", "")
            found = self._svc.latest_from(who) if who else self._svc.latest()
            if found is None:
                what = f"an email from {who}" if who else "any email"
                return CapabilityResult(TaskOutcome.SUCCESS, f"I couldn't find {what}.")
            msg, digest = found
            return CapabilityResult(TaskOutcome.SUCCESS, format_read(
                msg, digest, bool(args.get("full")), self._svc.settings.read_full_chars))
        return self._safe(run)


class EmailFindCapability(_EmailCapability):
    name = "email_find"
    description = "Find emails from a person or about a topic and name the top matches."
    timeout_s = 15.0

    def match(self, request: RequestObject) -> dict | None:
        i = parse_intent(request.clean_text)
        return dict(i.args) if i and i.kind == FIND else None

    def execute(self, args: dict) -> CapabilityResult:
        def run():
            return CapabilityResult(TaskOutcome.SUCCESS, format_find(self._svc.find(args["query"])))
        return self._safe(run)


def register_email_capabilities(registry, service=None) -> None:
    """Always registered (cheap, lazy). If email is off or not set up, EVA says so when asked."""
    if service is None:
        from eva.mail.runtime import get_mail_service
        service = get_mail_service()
    for cap in (EmailCheckCapability(service), EmailReadCapability(service), EmailFindCapability(service)):
        registry.register(cap)
