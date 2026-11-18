import json
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

from eva.memory.long_term import MemoryStore
from eva.memory.memory_model import (
    MemoryItem, validate_proposal, fallback_note, parse_date, TYPE_VALUES,
)
from eva.memory.memory_store_v2 import MemoryStoreV2

NOW = datetime(2026, 11, 11, 9, 30, 0)


def prop(**kw):
    base = {"type": "note", "subject": "general", "attribute": None, "statement": "Something", "date": None}
    base.update(kw)
    return base


class ModelTests(unittest.TestCase):
    def test_all_nine_types_exist(self):
        self.assertEqual(len(TYPE_VALUES), 9)

    def test_user_example_today_state(self):
        item, err = validate_proposal(
            prop(type="today_state", subject="College", statement="You don't have college today"),
            "today is not my college", NOW)
        self.assertIsNone(err)
        self.assertEqual((item.type, item.subject, item.expires_on), ("today_state", "college", "2026-11-11"))
        self.assertTrue(item.valid_on(date(2026, 11, 11)))
        self.assertFalse(item.valid_on(date(2026, 11, 12)))     # tomorrow it is no longer believed
        self.assertTrue(item.hidden_on(date(2026, 11, 12)))
        self.assertTrue(item.purge_due(date(2026, 11, 19)))
        self.assertFalse(item.purge_due(date(2026, 11, 18)))

    def test_llm_cannot_set_expiry_for_today_state(self):
        item, _ = validate_proposal(prop(type="today_state", subject="x", statement="s", date="2030-01-01"), "r", NOW)
        self.assertEqual(item.expires_on, "2026-11-11")

    def test_event_rules(self):
        ok, err = validate_proposal(prop(type="event", subject="exam", statement="Exam on 5 Dec", date="2026-12-05"), "r", NOW)
        self.assertIsNone(err)
        self.assertEqual((ok.event_date, ok.expires_on), ("2026-12-05", "2026-12-05"))
        self.assertEqual(validate_proposal(prop(type="event", subject="e", statement="s"), "r", NOW)[1], "event_needs_date")
        self.assertEqual(validate_proposal(prop(type="event", subject="e", statement="s", date="2026-01-01"), "r", NOW)[1], "event_in_past")
        self.assertEqual(validate_proposal(prop(type="event", subject="e", statement="s", date="tomorrow"), "r", NOW)[1], "bad_date")

    def test_other_errors(self):
        self.assertEqual(validate_proposal("nope", "r", NOW)[1], "bad_proposal")
        self.assertEqual(validate_proposal(prop(type="weather"), "r", NOW)[1], "bad_type")
        self.assertEqual(validate_proposal(prop(statement=" . "), "r", NOW)[1], "no_statement")
        self.assertEqual(validate_proposal(prop(type="person", subject=""), "r", NOW)[1], "no_subject")
        self.assertEqual(validate_proposal(prop(statement="wifi password is abc"), "r", NOW)[1], "sensitive")
        self.assertEqual(validate_proposal(prop(statement="fine"), "my atm pin is 4444", NOW)[1], "sensitive")

    def test_note_without_subject_is_ok_and_attribute_cleaned(self):
        item, err = validate_proposal(prop(subject="", attribute="Start Time!"), "r", NOW)
        self.assertIsNone(err)
        self.assertEqual((item.subject, item.attribute), ("general", "start_time"))

    def test_long_statement_is_cut(self):
        item, _ = validate_proposal(prop(statement="x" * 500), "r", NOW)
        self.assertEqual(len(item.statement), 300)

    def test_dict_round_trip_and_unknown_keys(self):
        item, _ = validate_proposal(prop(statement="hello"), "r", NOW)
        d = item.to_dict()
        d["future_field"] = 1
        self.assertEqual(MemoryItem.from_dict(d).statement, "hello")

    def test_fallback_note(self):
        item, err = fallback_note("buy milk on the way", NOW)
        self.assertEqual((item.type, err), ("note", None))
        self.assertEqual(fallback_note("my otp is 123456", NOW)[1], "sensitive")
        self.assertEqual(parse_date("2026-02-30"), None)


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.dir = Path(self.d.name)
        self.clock = [NOW]
        self.v1 = self.dir / "eva_memory.json"
        self.s = self.new_store()

    def new_store(self):
        return MemoryStoreV2(path=self.dir / "eva_memory_v2.json", now=lambda: self.clock[0], v1_path=self.v1)

    def tearDown(self):
        self.d.cleanup()

    def make(self, **kw):
        item, err = validate_proposal(prop(**kw), kw.get("statement", "raw"), self.clock[0])
        self.assertIsNone(err, err)
        return item

    def test_save_is_verified_and_persists(self):
        r = self.s.add(self.make(type="about_you", subject="you", attribute="college", statement="You study at ABC College"))
        self.assertEqual(r["status"], "saved")
        again = self.new_store().active()
        self.assertEqual(again[0].statement, "You study at ABC College")

    def test_same_attribute_replaces_and_keeps_history(self):
        self.s.add(self.make(type="schedule", subject="college", attribute="start_time", statement="College starts at 9"))
        r = self.s.add(self.make(type="schedule", subject="college", attribute="start_time", statement="College starts at 10"))
        self.assertEqual((r["status"], r["old"]), ("updated", "College starts at 9"))
        items = self.s.active()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].statement, "College starts at 10")
        self.assertEqual(items[0].history[0]["statement"], "College starts at 9")

    def test_conflict_ask_writes_nothing(self):
        self.s.add(self.make(type="preference", subject="drink", attribute="favourite", statement="You like chai"))
        r = self.s.add(self.make(type="preference", subject="drink", attribute="favourite", statement="You like coffee"), on_conflict="ask")
        self.assertEqual(r["status"], "conflict")
        self.assertEqual(r["existing"].statement, "You like chai")
        self.assertEqual(self.s.active()[0].statement, "You like chai")

    def test_duplicates_and_notes_accumulate(self):
        self.assertEqual(self.s.add(self.make(statement="Buy milk"))["status"], "saved")
        self.assertEqual(self.s.add(self.make(statement="buy MILK"))["status"], "duplicate")
        self.assertEqual(self.s.add(self.make(statement="Call mom"))["status"], "saved")
        self.assertEqual(self.s.count_active(), 2)

    def test_person_notes_accumulate(self):
        self.s.add(self.make(type="person", subject="rohan", statement="Rohan is your friend"))
        self.s.add(self.make(type="person", subject="rohan", statement="Rohan likes cricket"))
        self.assertEqual(self.s.count_active(), 2)

    def test_sensitive_never_saved(self):
        item = MemoryItem(type="note", subject="general", statement="my cvv is 123", raw="x", created=NOW.isoformat())
        self.assertEqual(self.s.add(item)["status"], "refused")
        self.assertEqual(self.s.count_active(), 0)

    def test_expiry_over_days(self):
        self.s.add(self.make(type="today_state", subject="college", statement="No college today"))
        self.s.add(self.make(type="event", subject="exam", statement="Exam on 15 Nov", date="2026-11-15"))
        self.s.add(self.make(type="about_you", subject="you", attribute="name", statement="Your name is Kalpesh"))
        self.assertEqual(self.s.count_active(), 3)
        self.clock[0] = NOW + timedelta(days=1)                       # tomorrow
        self.assertEqual([i.type for i in self.s.active()], ["event", "about_you"])
        self.assertEqual([i.subject for i in self.s.hidden()], ["college"])
        self.assertEqual(len(self.s.find("college", include_hidden=True)), 1)
        self.assertEqual(self.s.find("college"), [])
        self.clock[0] = NOW + timedelta(days=5)                       # exam passed
        self.assertEqual([i.type for i in self.s.active()], ["about_you"])
        self.clock[0] = NOW + timedelta(days=9)                       # past the 7-day grace
        self.assertEqual(self.s.purge(), 1)                           # only the 'today' one is old enough
        self.assertEqual([i.subject for i in self.s.hidden()], ["exam"])
        self.clock[0] = NOW + timedelta(days=30)
        self.assertEqual(self.s.purge(), 1)
        self.assertEqual(self.s.hidden(), [])

    def test_find_prefers_subject_and_grouping_order(self):
        self.s.add(self.make(type="schedule", subject="college", attribute="start_time", statement="College starts at 9"))
        self.s.add(self.make(type="person", subject="sister", statement="Your sister likes chess"))
        self.s.add(self.make(type="about_you", subject="you", attribute="name", statement="Your name is Kalpesh"))
        best = self.s.find("when does college start")[0][1]
        self.assertEqual(best.subject, "college")
        self.assertEqual(list(self.s.grouped().keys()), ["about_you", "person", "schedule"])
        self.assertEqual(self.s.find("pizza"), [])

    def test_remove_and_clear(self):
        r = self.s.add(self.make(statement="one"))
        self.s.add(self.make(statement="two"))
        self.assertTrue(self.s.remove(r["item"].id))
        self.assertFalse(self.s.remove(999))
        self.assertEqual(self.s.clear(), 1)
        self.assertEqual(self.s.count_active(), 0)

    def test_damaged_file(self):
        self.s.path.parent.mkdir(parents=True, exist_ok=True)
        self.s.path.write_text("{oops", encoding="utf-8")
        self.assertEqual(self.s.active(), [])
        self.assertTrue(any(".bad-" in p.name for p in self.dir.iterdir()))
        self.assertEqual(self.s.add(self.make(statement="works again"))["status"], "saved")

    def test_migration_from_v1(self):
        old = MemoryStore(self.v1, now=lambda: NOW.timestamp())   # saved on 11 Nov
        old.add("today is not my college")
        old.add("my sister likes chess")
        self.clock[0] = NOW + timedelta(days=1)                   # EVA starts on 12 Nov
        s = self.new_store()
        self.assertEqual([i.statement for i in s.active()], ["my sister likes chess"])
        types = {i.statement: i.type for i in s._items()}
        self.assertEqual(types["today is not my college"], "today_state")      # now expired
        self.assertEqual(types["my sister likes chess"], "note")
        # runs only once
        old.add("a newer v1 fact")
        self.assertEqual(len(self.new_store()._items()), 2)
        self.assertTrue(self.v1.exists())                                      # old file is untouched

    def test_no_v1_file_is_fine(self):
        self.assertEqual(self.new_store().active(), [])
        data = json.loads((self.dir / "eva_memory_v2.json").read_text(encoding="utf-8"))
        self.assertTrue(data["migrated_v1"])


if __name__ == "__main__":
    unittest.main()
