"""Gmail client tests with a fake Gmail service (no network, no real account)."""
from eva.mail.gmail.client import GmailClient, parse_message
from eva.mail.settings import GMAIL_READONLY, MailSettings

MSG = {
    "id": "m1", "threadId": "t1", "snippet": "hello", "labelIds": ["INBOX", "UNREAD"],
    "payload": {"headers": [
        {"name": "From", "value": "Asha <asha@example.com>"},
        {"name": "Subject", "value": "Exam schedule"},
        {"name": "Date", "value": "Tue, 02 Dec 2026 10:15:00 +0530"},
    ]},
}


class _Exec:
    def __init__(self, data): self._d = data
    def execute(self): return self._d


class FakeService:
    def users(self): return self
    def messages(self): return self
    def list(self, **kw): return _Exec({"messages": [{"id": "m1"}]})
    def get(self, **kw):
        assert kw["format"] == "metadata"       # never download full bodies in Stage 1
        return _Exec(MSG)


def test_parse_message():
    e = parse_message(MSG)
    assert e.sender.startswith("Asha") and e.subject == "Exam schedule"
    assert e.date is not None and e.unread


def test_parse_missing_headers():
    e = parse_message({"id": "x", "payload": {"headers": []}})
    assert e.subject == "(no subject)" and e.date is None


def test_list_inbox():
    out = GmailClient(service=FakeService()).list_inbox(5)
    assert len(out) == 1 and out[0].message_id == "m1"


def test_scope_is_read_only():
    assert MailSettings().gmail_scopes == (GMAIL_READONLY,)
