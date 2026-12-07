"""Stage 5 tests: capabilities, service, notifier, runtime, wiring script. No network, no Qt."""
import os
import tempfile
from dataclasses import replace
from pathlib import Path

from eva.capabilities.email_capability import (MSG_AUTH, MSG_UNREACHABLE, EmailCheckCapability,
                                               EmailFindCapability, EmailReadCapability,
                                               format_find, format_overview, format_read,
                                               register_email_capabilities)
from eva.common.types import Mode, TaskOutcome
from eva.core.registry import CapabilityRegistry
from eva.mail import runtime
from eva.mail.mail_types import (AttachmentInfo, EmailCategory, EmailDigest, EmailHeader,
                                 EmailMessage)
from eva.mail.notifier import MailNotifier, build_request
from eva.mail.service import MSG_NOT_SETUP, MSG_OFF, MailService, Overview
from eva.mail.settings import MailSettings
from eva.mail.speech import display_name, short
from eva.proactive.models import AttentionState, Priority
from eva.proactive.speaker import ProactiveSpeaker
from eva.understanding.request import InputSource, RequestObject

ON = replace(MailSettings(), enabled=True)


def req(text):
    return RequestObject(text, text, InputSource.TEXT, Mode.COMMAND_MODE)


def head(i="m1", sender="Asha Patil <asha@college.edu>", subject="Exam form"):
    return EmailHeader(i, "t", sender, subject, None, "snippet text")


def msg(i="m1", body="Please submit the form by Friday.", atts=(), **kw):
    return EmailMessage(head(i, **kw), body, tuple(atts), ("INBOX",))


def digest(cat=EmailCategory.IMPORTANT, reply=True, summary="Asha needs the form by Friday.",
           deadlines=("form by Friday",), source="llm"):
    return EmailDigest(cat, reply, summary, tuple(deadlines), "r", source)


class FakeClient:
    def __init__(self):
        self.unread, self.items, self.fail = 12, [head("a"), head("b", "Bank <b@bank.com>", "Statement")], None
        self.gets = 0

    def _maybe(self):
        if self.fail:
            raise self.fail

    def unread_count(self): self._maybe(); return self.unread
    def search(self, q, n=3): self._maybe(); self.last_q = q; return self.items[:n]
    def list_inbox(self, n=1): self._maybe(); return self.items[:n]
    def get_message(self, i): self._maybe(); self.gets += 1; return msg(i)


class FakeAnalyzer:
    def __init__(self, d=None): self.d, self.calls = d or digest(), 0
    def analyze(self, m, use_llm=True): self.calls += 1; return self.d


def service(client=None, analyzer=None, settings=ON):
    return MailService(settings, client or FakeClient(), analyzer or FakeAnalyzer())


def caps(svc):
    return {c.name: c for c in (EmailCheckCapability(svc), EmailReadCapability(svc), EmailFindCapability(svc))}


def matches(svc, text):
    return [(n, c.match(req(text))) for n, c in caps(svc).items() if c.match(req(text)) is not None]


# ---- matching -----------------------------------------------------------------------
def test_phrases_match_exactly_one_capability():
    svc = service()
    table = {
        "check my email": "email_check", "Check my emails, please!": "email_check",
        "any new emails": "email_check", "do I have any new emails": "email_check",
        "how many unread emails do I have": "email_check", "check my inbox": "email_check",
        "check gmail": "email_check", "mera email check karo": "email_check",
        "koi naya email aaya hai": "email_check",
        "read my latest email": "email_read", "read my last email fully": "email_read",
        "what is my latest email": "email_read", "read the email from Asha": "email_read",
        "show me the email from asha patil": "email_read", "latest email padho": "email_read",
        "find an email about scholarship": "email_find", "find email from asha": "email_find",
        "look for emails about the exam form": "email_find", "did I get an email from the bank": "email_find",
    }
    for text, want in table.items():
        got = matches(svc, text)
        assert [n for n, _ in got] == [want], (text, got)


def test_real_sentences_from_the_log_now_match():
    """These exact transcripts failed in real use (EVA answered 'I do not have access')."""
    svc = service()
    table = {
        "read my emails": ("email_check", {"hint": True}),
        "can you read my mails": ("email_check", {"hint": True}),
        "hey what check my emails": ("email_check", {"hint": False}),
        "Ek Bar check my email": ("email_check", {"hint": False}),
        "check my letest email": ("email_read", {"who": "", "full": False}),
        "check my latest email": ("email_read", {"who": "", "full": False}),
        "hey eva read my latest mail": ("email_read", {"who": "", "full": False}),
        "hey eva check my emial": ("email_check", {"hint": False}),
        "eva please read my last e-mail fully": ("email_read", {"who": "", "full": True}),
        "ईमेल चेक करो": ("email_check", {"hint": False}),
        "लेटेस्ट ईमेल पढ़ो": ("email_read", {"who": "", "full": False}),
    }
    for text, (name, args) in table.items():
        assert matches(svc, text) == [(name, args)], (text, matches(svc, text))


def test_typos_are_repaired_but_names_are_not():
    svc = service()
    assert matches(svc, "read the email from Letest") == [("email_read", {"who": "letest", "full": False})]
    assert matches(svc, "find an email from shramaa") == [("email_find", {"query": "from:(shramaa)"})]


def test_non_email_phrases_do_not_match():
    svc = service()
    for text in ["what time is it", "open gmail", "open my email", "send an email to asha", "delete my emails",
                 "check my battery", "email me the file", "read my notes", "write an email to my professor",
                 "reply to my latest email", "forward the latest email to asha", "what is my email address",
                 "mark my emails as read", "show me my notes", "check my notes", "find an email",
                 "read the email from"]:
        assert matches(svc, text) == [], text


def test_search_wording_also_works_if_it_ever_reaches_us():
    assert matches(service(), "search my email for exam form") == [("email_find", {"query": "exam form"})]


def test_hint_only_when_asked():
    ov = Overview(5, [(head(), None)])
    assert format_overview(ov, 3, True).endswith("Say: read my latest email, to hear one.")
    assert "Say:" not in format_overview(ov, 3, False)
    assert "Say:" not in format_overview(Overview(0), 3, True)


def test_args_are_clean():
    svc = service()
    assert caps(svc)["email_read"].match(req("read the email from Asha Patil fully")) == {"who": "asha patil", "full": True}
    assert caps(svc)["email_check"].match(req("check my email")) == {"hint": False}
    assert caps(svc)["email_read"].match(req("read my latest email")) == {"who": "", "full": False}
    assert caps(svc)["email_find"].match(req("find email from asha")) == {"query": "from:(asha)"}
    # gmail operators cannot be smuggled in: only plain words survive, the only ":" is our own from:(...)
    assert caps(svc)["email_find"].match(req("find an email about exam in:anywhere from:boss")) == {"query": "from:(boss)"}
    q = caps(svc)["email_find"].match(req("find an email about exam in:anywhere label:inbox"))
    assert ":" not in q["query"] and q["query"] == "exam in anywhere label inbox"
    assert caps(svc)["email_find"].match(req("find an email about exam OR from:ceo"))["query"] == "from:(ceo)"


def test_contact_named_like_a_filler_word_still_works():
    svc = service()
    assert matches(svc, "read the email from my boss") == [("email_read", {"who": "boss", "full": False})]
    assert matches(svc, "find email from eva") == [("email_find", {"query": "from:(eva)"})]


# ---- execution ----------------------------------------------------------------------
def test_check_reply():
    svc = service()
    r = caps(svc)["email_check"].execute({})
    assert r.outcome is TaskOutcome.SUCCESS
    assert r.message.startswith("You have 12 unread emails.") and "Asha Patil about Exam form" in r.message


def test_check_zero_unread():
    c = FakeClient(); c.unread = 0
    assert caps(service(c))["email_check"].execute({}).message == "You have no unread emails."


def test_read_summary_and_full():
    svc = service()
    r = caps(svc)["email_read"].execute({"who": "", "full": False})
    assert "Email from Asha Patil, subject: Exam form." in r.message
    assert "needs the form by Friday" in r.message and "Deadline: form by Friday." in r.message
    assert "needs a reply" in r.message
    full = caps(svc)["email_read"].execute({"who": "", "full": True}).message
    assert "Please submit the form by Friday." in full


def test_read_from_person_searches_that_person():
    c = FakeClient(); svc = service(c)
    caps(svc)["email_read"].execute({"who": "asha", "full": False})
    assert c.last_q == "from:(asha)"


def test_read_nothing_found():
    c = FakeClient(); c.items = []
    r = caps(service(c))["email_read"].execute({"who": "zed", "full": False})
    assert r.outcome is TaskOutcome.SUCCESS and "couldn't find an email from zed" in r.message


def test_find_reply():
    r = caps(service())["email_find"].execute({"query": "exam"})
    assert r.message.startswith("I found 2 emails.") and "Bank, Statement" in r.message
    c = FakeClient(); c.items = []
    assert caps(service(c))["email_find"].execute({"query": "x"}).message == "I couldn't find any email like that."


def test_full_read_is_cut_and_attachments_mentioned():
    text = format_read(msg(body="word " * 400, atts=[AttachmentInfo("a.pdf", "application/pdf", 1)]),
                       digest(), True, 100)
    assert "That's the start of it." in text and "1 attachment." in text and len(text) < 400


def test_failures_are_spoken_honestly():
    c = FakeClient(); c.fail = OSError("net")
    r = caps(service(c))["email_check"].execute({})
    assert r.outcome is TaskOutcome.FAILED and r.message == MSG_UNREACHABLE

    class GmailAuthError(Exception):
        pass
    c.fail = GmailAuthError("x")
    assert caps(service(c))["email_check"].execute({}).message == MSG_AUTH


def test_off_and_not_set_up_messages():
    off = MailService(MailSettings(), FakeClient(), FakeAnalyzer())
    r = caps(off)["email_check"].execute({})
    assert r.outcome is TaskOutcome.FAILED and r.message == MSG_OFF
    with tempfile.TemporaryDirectory() as tmp:
        s = replace(ON, data_dir=tmp)
        svc = MailService(s)                         # real service, no token file, nothing injected
        assert svc.readiness() == MSG_NOT_SETUP
        assert caps(svc)["email_read"].execute({"who": "", "full": False}).message == MSG_NOT_SETUP


def test_verify_accepts_only_real_answers():
    cap = caps(service())["email_check"]
    from eva.core.capability import CapabilityResult
    assert cap.verify({}, CapabilityResult(TaskOutcome.SUCCESS, "You have no unread emails.")) is True
    assert cap.verify({}, CapabilityResult(TaskOutcome.SUCCESS, "  ")) is False
    assert all(c.risk.value == "LOW" for c in caps(service()).values())


def test_registry_registration_and_no_name_clash():
    reg = CapabilityRegistry()
    register_email_capabilities(reg, service())
    assert reg.names() == ["email_check", "email_read", "email_find"]


# ---- text safety --------------------------------------------------------------------
def test_names_and_subjects_never_carry_links_or_addresses():
    assert display_name("Asha <asha@x.com>") == "Asha"
    assert display_name("<bob@x.com>") == "bob"
    assert "http" not in display_name('"Win now https://evil.example" <a@b.com>')
    assert display_name("") == "someone"
    assert "http" not in short("Claim at https://evil.example/x now", 80)
    assert "@" not in short("write to boss@corp.com today", 80)
    ov = Overview(2, [(head(subject="Visit www.evil.com or mail x@y.com"), None)])
    out = format_overview(ov)
    assert "www" not in out and "@" not in out


def test_format_helpers_basic():
    assert format_find([]) == "I couldn't find any email like that."
    assert "Looks important: Asha Patil." in format_overview(Overview(1, [(head(), digest())]))


# ---- service cache ------------------------------------------------------------------
def test_same_email_is_analyzed_once():
    c, a = FakeClient(), FakeAnalyzer()
    svc = service(c, a)
    svc.analyze_id("x"); svc.analyze_id("x")
    assert c.gets == 1 and a.calls == 1


def test_fallback_results_are_not_cached():
    a = FakeAnalyzer(digest(source="fallback"))
    svc = service(analyzer=a)
    svc.analyze_id("x"); svc.analyze_id("x")
    assert a.calls == 2


def test_cache_is_bounded():
    svc = service(settings=replace(ON, cache_size=2))
    for i in "abc":
        svc.analyze_id(i)
    assert svc.cached_digest("a") is None and svc.cached_digest("c") is not None


# ---- notifier -----------------------------------------------------------------------
class Speaker:
    def __init__(self): self.sent = []
    def submit(self, r): self.sent.append(r)


def test_build_request_decisions():
    h = head()
    imp = build_request(h, digest(), ON)
    assert imp.priority is Priority.NORMAL and imp.key == "mail:m1" and imp.ttl_seconds == ON.notify_ttl_s
    assert set(imp.texts) == {"english", "hindi", "hinglish"}
    assert imp.texts["english"] == "Important email from Asha Patil. Asha needs the form by Friday. It looks like it needs a reply."
    assert "Asha Patil ki taraf se important email" in imp.texts["hinglish"]
    per = build_request(h, digest(EmailCategory.PERSONAL, False), ON)
    assert per.texts["english"] == "New email from Asha Patil: Exam form."
    assert build_request(h, digest(EmailCategory.PROMOTIONAL, False), ON) is None
    assert build_request(h, digest(EmailCategory.OTHER, False), ON) is None
    quiet = replace(ON, notify_personal=False, notify_important=False)
    assert build_request(h, digest(), quiet) is None and build_request(h, digest(EmailCategory.PERSONAL), quiet) is None


def test_notification_text_has_no_links_even_if_summary_had_one():
    d = digest(summary="Pay now at https://evil.example/pay or mail me@evil.com")
    text = build_request(head(), d, ON).texts["english"]
    assert "http" not in text and "@" not in text


def test_notifier_submits_important_and_stays_silent_for_promo():
    sp = Speaker()
    n = MailNotifier(service(), sp, ON)
    n.on_new_email(head("a"))
    assert [r.key for r in sp.sent] == ["mail:a"]
    sp2 = Speaker()
    MailNotifier(service(analyzer=FakeAnalyzer(digest(EmailCategory.PROMOTIONAL, False))), sp2, ON).on_new_email(head("p"))
    assert sp2.sent == []


def test_notifier_never_raises():
    c = FakeClient(); c.fail = OSError("net")
    sp = Speaker()
    MailNotifier(service(c), sp, ON).on_new_email(head())
    assert sp.sent == []


def test_notifier_overflow_announces_a_count_only():
    t = [0.0]
    sp, a = Speaker(), FakeAnalyzer()
    n = MailNotifier(service(analyzer=a), sp, replace(ON, max_llm_per_minute=2), clock=lambda: t[0])
    for i in range(5):
        t[0] += 1
        n.on_new_email(head(f"m{i}"))
    assert a.calls == 2
    over = [r for r in sp.sent if r.key == "mail:overflow"]
    assert len(over) == 3 and over[-1].texts["english"] == "3 more new emails arrived. Ask me to check your email."
    t[0] += 120                                         # a minute later the budget is back
    n.on_new_email(head("later"))
    assert a.calls == 3


def test_works_with_the_real_proactive_speaker():
    spoken = []
    speaker = ProactiveSpeaker(get_state=lambda: AttentionState(), speak=spoken.append,
                               language_fn=lambda: "hinglish")
    MailNotifier(service(), speaker, ON).on_new_email(head("a"))
    assert speaker.pending_keys() == ["mail:a"]
    speaker.tick()
    assert spoken and spoken[0].startswith("Asha Patil ki taraf se important email aaya hai.")


def test_busy_eva_holds_the_mail_news():
    spoken = []
    speaker = ProactiveSpeaker(get_state=lambda: AttentionState(core_busy=True), speak=spoken.append)
    MailNotifier(service(), speaker, ON).on_new_email(head("a"))
    speaker.tick()
    assert spoken == [] and speaker.pending_keys() == ["mail:a"]


# ---- runtime and settings -------------------------------------------------------------
def test_monitor_not_started_when_off_or_not_authorized():
    runtime._service = MailService(MailSettings(), FakeClient())
    assert runtime.start_mail_monitor(Speaker()) is None
    with tempfile.TemporaryDirectory() as tmp:
        runtime._service = MailService(replace(ON, data_dir=tmp))      # no token file
        assert runtime.start_mail_monitor(Speaker()) is None
    runtime._service = None


def test_monitor_starts_and_stops_when_ready():
    with tempfile.TemporaryDirectory() as tmp:
        class Quiet(FakeClient):
            def current_history_id(self): return "1"
            def recent_inbox_ids(self, n): return []
            def new_inbox_message_ids(self, s): return [], "1"
        runtime._service = MailService(replace(ON, data_dir=tmp, poll_interval_s=0.05), Quiet())
        m = runtime.start_mail_monitor(Speaker())
        assert m is not None
        m.stop()
    runtime._service = None


def test_from_env_flag():
    old = os.environ.get("EVA_MAIL_ENABLED")
    try:
        os.environ["EVA_MAIL_ENABLED"] = "true"
        assert MailSettings.from_env().enabled is True
        os.environ["EVA_MAIL_ENABLED"] = "no"
        assert MailSettings.from_env().enabled is False
        del os.environ["EVA_MAIL_ENABLED"]
        assert MailSettings.from_env().enabled is False or os.environ.get("EVA_MAIL_ENABLED") is not None
    finally:
        if old is None:
            os.environ.pop("EVA_MAIL_ENABLED", None)
        else:
            os.environ["EVA_MAIL_ENABLED"] = old


# ---- the wiring script ----------------------------------------------------------------
def _wiring():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "wiring", Path(__file__).resolve().parents[1] / "tools" / "apply_stage5_wiring.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


DEFAULTS = ("from eva.capabilities.close_app import CloseAppCapability\nfrom x import y\n\n"
            "def f(registry):\n    register_quick_capabilities(registry)\n    return 1\n")
APP = "def run():\n    core_runner.core.proactive = proactive\n    other()\n"


def _apply(tmp, name, text, edits_index, nl):
    w = _wiring()
    path = Path(tmp) / name
    path.write_bytes(text.replace("\n", nl).encode())
    ok = w.apply(path, w.EDITS[edits_index][1], False)
    return w, path, ok


def test_wiring_script_lf_and_crlf_and_idempotent():
    for nl in ("\n", "\r\n"):
        with tempfile.TemporaryDirectory() as tmp:
            w, path, ok = _apply(tmp, "defaults.py", DEFAULTS, 0, nl)
            assert ok
            out = path.read_bytes().decode()
            assert "email_capability import register_email_capabilities" in out
            assert "    register_email_capabilities(registry)" in out
            if nl == "\r\n":
                assert "\n" not in out.replace("\r\n", "")          # no mixed line endings
            assert (Path(tmp) / "defaults.py.bak_stage5").exists()
            before = path.read_bytes()
            assert w.apply(path, w.EDITS[0][1], False) and path.read_bytes() == before     # second run: no change
        with tempfile.TemporaryDirectory() as tmp:
            w, path, ok = _apply(tmp, "app.py", APP, 1, nl)
            assert ok and "mail_monitor = start_mail_monitor(proactive)" in path.read_bytes().decode()
            compile(path.read_bytes().decode().replace("\r\n", "\n"), "app.py", "exec")   # still valid Python


def test_wiring_script_stops_when_anchor_missing():
    with tempfile.TemporaryDirectory() as tmp:
        w, path, ok = _apply(tmp, "app.py", "nothing here\n", 1, "\n")
        assert ok is False and path.read_text() == "nothing here\n"


def test_wiring_check_only_writes_nothing():
    w = _wiring()
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "app.py"
        path.write_text(APP)
        assert w.apply(path, w.EDITS[1][1], True)
        assert path.read_text() == APP and not (Path(tmp) / "app.py.bak_stage5").exists()
