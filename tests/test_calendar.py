import unittest
from datetime import date, datetime

from tests.helpers import DATA
from office_assistant import calendar_sync as cs


def load(name):
    return cs.parse_ics((DATA / name).read_text(encoding="utf-8"))


class Sync(unittest.TestCase):
    def setUp(self):
        self.master, self.incoming = load("calendar_master.ics"), load("calendar_incoming.ics")
        self.cal, self.report, self.conflicts = cs.sync(self.master, self.incoming)
        self.what = {r["uid"].split("@")[0]: r["what"] for r in self.report}

    def test_rules(self):
        self.assertEqual(self.what, {
            "u-shimizu": "更新", "u-yamaguchi": "取り消し", "u-ikeda": "変えない", "u-fujita": "変えない",
            "u-kinjo": "追加", "u-chinen": "重なり（人が決める）"})

    def test_newer_sequence_moves_the_event(self):
        ev = next(e for e in self.cal if e.uid.startswith("u-shimizu"))
        self.assertEqual((ev.start, ev.sequence), (datetime(2026, 12, 9, 13), 1))

    def test_old_sequence_does_not_overwrite(self):
        ev = next(e for e in self.cal if e.uid.startswith("u-fujita"))
        self.assertEqual(ev.start, datetime(2026, 12, 8, 10))
        self.assertNotIn("古い", ev.summary)

    def test_cancelled_is_removed(self):
        self.assertFalse(any(e.uid.startswith("u-yamaguchi") for e in self.cal))

    def test_overlap_is_not_added_whatever_the_description_says(self):
        self.assertFalse(any(e.uid.startswith("u-chinen") for e in self.cal))
        self.assertEqual([e.uid.split("@")[0] for e in self.conflicts], ["u-chinen"])
        self.assertIn("AI への指示", self.conflicts[0].description)
        self.assertEqual(len(self.cal), len(self.master))  # 取り消し1・追加1

    def test_inputs_are_not_changed(self):
        self.assertEqual(len(self.master), 9)
        self.assertTrue(any(e.uid.startswith("u-yamaguchi") for e in self.master))

    def test_round_trip(self):
        again = cs.parse_ics(cs.write_ics(self.cal))
        self.assertEqual(again, self.cal)


class FreeSlots(unittest.TestCase):
    def setUp(self):
        self.cal, _, _ = cs.sync(load("calendar_master.ics"), load("calendar_incoming.ics"))

    def slots(self, d, part):
        return [(s.hour, e.hour) for s, e in cs.free_slots(self.cal, date.fromisoformat(d), part)]

    def test_morning_after_a_meeting(self):
        self.assertEqual(self.slots("2026-12-10", "午前"), [(10, 12)])

    def test_afternoon_around_a_moved_booking(self):
        self.assertEqual(self.slots("2026-12-09", "午後"), [(15, 17), (16, 18)])

    def test_closed_days(self):
        self.assertEqual(self.slots("2026-12-26", "指定なし"), [])  # 終日の棚卸し
        self.assertEqual(self.slots("2026-12-27", "指定なし"), [])  # 日曜

    def test_cancelled_time_is_free_again(self):
        self.assertIn((14, 16), self.slots("2026-12-07", "午後"))

    def test_hold_refuses_overlap(self):
        with self.assertRaises(ValueError):
            cs.hold(self.cal, "x", datetime(2026, 12, 8, 11), datetime(2026, 12, 8, 13), "仮")
        held = cs.hold(self.cal, "x", datetime(2026, 12, 10, 10), datetime(2026, 12, 10, 12), "仮")
        self.assertEqual(next(e for e in held if e.uid == "x").status, "TENTATIVE")
