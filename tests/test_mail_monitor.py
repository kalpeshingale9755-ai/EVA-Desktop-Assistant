"""Stage 3 tests: inbox monitor with a fake client (no network, temp folder)."""
import json
import tempfile
import threading
import time
from dataclasses import replace
from pathlib import Path

from eva.mail.gmail.client import GmailClient, HistoryExpiredError
from eva.mail.mail_types import EmailHeader
from eva.mail.monitor import InboxMonitor, backoff_delay
from eva.mail.settings import MailSettings


def header(i):
    return EmailHeader(message_id=i, thread_id="t" + i, sender="a@x.com", subject="S " + i, date=None)


class FakeClient:
    def __init__(self):
        self.hist = "100"
        self.inbox = ["old1", "old2"]
        self.new = []
        self.expired = False

    def current_history_id(self): return self.hist
    def recent_inbox_ids(self, n): return list(self.inbox)

    def new_inbox_message_ids(self, start):
        if self.expired:
            raise HistoryExpiredError("old")
        return list(self.new), self.hist

    def headers_for_ids(self, ids): return [header(i) for i in ids]


def make(tmp, **over):
    s = replace(MailSettings(), data_dir=tmp, **over)
    got = []
    client = FakeClient()
    return client, InboxMonitor(client, s, on_new_email=got.append), got, s


def test_first_run_announces_nothing_and_saves_state():
    with tempfile.TemporaryDirectory() as tmp:
        client, mon, got, s = make(tmp)
        assert mon.poll_once() == [] and got == []
        data = json.loads(s.state_path().read_text())
        assert data["history_id"] == "100" and data["seen_ids"] == ["old1", "old2"]


def test_new_mail_announced_once_only():
    with tempfile.TemporaryDirectory() as tmp:
        client, mon, got, s = make(tmp)
        mon.poll_once()
        client.new = ["n1"]; client.hist = "101"
        mon.poll_once()
        assert [h.message_id for h in got] == ["n1"]
        mon.poll_once()                      # history returns n1 again
        assert len(got) == 1


def test_already_seen_old_mail_not_announced():
    with tempfile.TemporaryDirectory() as tmp:
        client, mon, got, s = make(tmp)
        mon.poll_once()
        client.new = ["old1"]
        mon.poll_once()
        assert got == []


def test_state_survives_restart():
    with tempfile.TemporaryDirectory() as tmp:
        client, mon, got, s = make(tmp)
        mon.poll_once()
        client.new = ["n1"]; mon.poll_once()
        mon2 = InboxMonitor(client, s, on_new_email=got.append)    # "restart"
        mon2.poll_once()
        assert len(got) == 1


def test_history_expired_rebaselines_without_backlog():
    with tempfile.TemporaryDirectory() as tmp:
        client, mon, got, s = make(tmp)
        mon.poll_once()
        client.expired = True; client.hist = "500"; client.inbox = ["old1", "x9"]
        assert mon.poll_once() == [] and got == []
        assert json.loads(s.state_path().read_text())["history_id"] == "500"
        client.expired = False; client.new = ["n2"]; client.hist = "501"
        mon.poll_once()
        assert [h.message_id for h in got] == ["n2"]


def test_cap_keeps_newest():
    with tempfile.TemporaryDirectory() as tmp:
        client, mon, got, s = make(tmp, max_new_per_poll=2)
        mon.poll_once()
        client.new = ["a", "b", "c", "d"]
        mon.poll_once()
        assert [h.message_id for h in got] == ["c", "d"]
        mon.poll_once()                      # the skipped ones are not announced later
        assert len(got) == 2


def test_callback_crash_does_not_break_anything():
    with tempfile.TemporaryDirectory() as tmp:
        s = replace(MailSettings(), data_dir=tmp)
        client, seen = FakeClient(), []

        def cb(h):
            seen.append(h.message_id)
            if h.message_id == "a":
                raise RuntimeError("boom")

        mon = InboxMonitor(client, s, on_new_email=cb)
        mon.poll_once()
        client.new = ["a", "b"]
        mon.poll_once()
        assert seen == ["a", "b"]
        assert "a" in json.loads(s.state_path().read_text())["seen_ids"]


def test_corrupt_state_is_first_run():
    with tempfile.TemporaryDirectory() as tmp:
        client, mon, got, s = make(tmp)
        Path(tmp).mkdir(exist_ok=True)
        s.state_path().write_text("{not json")
        client.new = ["n1"]
        assert mon.poll_once() == [] and got == []


def test_backoff_doubles_and_caps():
    assert backoff_delay(120, 1, 600) == 240
    assert backoff_delay(120, 2, 600) == 480
    assert backoff_delay(120, 3, 600) == 600
    assert backoff_delay(120, 0, 600) == 120


def test_failure_before_fetch_marks_nothing_seen():
    with tempfile.TemporaryDirectory() as tmp:
        client, mon, got, s = make(tmp)
        mon.poll_once()
        client.new = ["n1"]
        orig = client.headers_for_ids

        def boom(ids): raise RuntimeError("network")
        client.headers_for_ids = boom
        try:
            mon.poll_once()
        except RuntimeError:
            pass
        client.headers_for_ids = orig
        mon.poll_once()                      # retried, not lost
        assert [h.message_id for h in got] == ["n1"]


def test_start_stop_idempotent_and_fast():
    with tempfile.TemporaryDirectory() as tmp:
        client, mon, got, s = make(tmp, poll_interval_s=0.05)
        mon.start(); mon.start()
        time.sleep(0.2)
        t0 = time.time()
        mon.stop(); mon.stop()
        assert time.time() - t0 < 2
        assert not any(t.name == "eva-mail-monitor" and t.is_alive() for t in threading.enumerate())


def test_atomic_state_leaves_no_tmp_file():
    with tempfile.TemporaryDirectory() as tmp:
        client, mon, got, s = make(tmp)
        mon.poll_once()
        assert not list(Path(tmp).glob("*.tmp"))


# ---- the new GmailClient methods, with a fake Gmail service --------------------------
class _Exec:
    def __init__(self, d, exc=None): self._d, self._e = d, exc
    def execute(self):
        if self._e: raise self._e
        return self._d


class _HttpErr(Exception):
    def __init__(self, status):
        self.resp = type("R", (), {"status": status})()


class FakeHistoryService:
    def __init__(self, pages=None, err=None):
        self.pages, self.err = pages or [], err
    def users(self): return self
    def history(self): return self
    def messages(self): return self
    def getProfile(self, **kw): return _Exec({"historyId": 777})

    def list(self, **kw):
        if self.err:
            return _Exec(None, self.err)
        return _Exec(self.pages[1 if kw.get("pageToken") else 0])

    def get(self, **kw):
        if kw["id"] == "gone":
            return _Exec(None, _HttpErr(404))
        return _Exec({"id": kw["id"], "payload": {"headers": [{"name": "Subject", "value": "s"}]}})


def test_client_history_pages_and_label_filter():
    def added(i, labels): return {"messagesAdded": [{"message": {"id": i, "labelIds": labels}}]}
    pages = [
        {"history": [added("a", ["INBOX"]), added("sent1", ["SENT"]), added("d1", ["INBOX", "DRAFT"])],
         "nextPageToken": "p2", "historyId": "10"},
        {"history": [added("b", ["INBOX", "UNREAD"]), added("a", ["INBOX"])], "historyId": "11"},
    ]
    c = GmailClient(service=FakeHistoryService(pages))
    ids, new_hist = c.new_inbox_message_ids("5")
    assert ids == ["a", "b"] and new_hist == "11"
    assert c.current_history_id() == "777"


def test_client_history_404_is_expired_and_deleted_mail_skipped():
    c = GmailClient(service=FakeHistoryService(err=_HttpErr(404)))
    try:
        c.new_inbox_message_ids("5")
        assert False, "should raise"
    except HistoryExpiredError:
        pass
    assert [h.message_id for h in c.headers_for_ids(["x", "gone", "y"])] == ["x", "y"]
