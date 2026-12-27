"""2026-12-28 の検査で見つけた問題が、もどらないこと。"""

import contextlib
import io
import json
import shutil
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from pathlib import Path
from unittest import mock

from tests.helpers import DATA, ROOT, by_question
from office_assistant import __main__ as cli
from office_assistant import assistant, sheet
from office_assistant import calendar_sync as cs
from office_assistant.approvals import DONE, FAILED, WAITING, Audit
from office_assistant.mail_flow import mail_text, process_mail
from office_assistant.mailbox_file import load_mbox

RUN = ROOT / "runs" / "glm-4.6v-flash-small-asks.json"
DATE = "Date: Tue, 08 Dec 2026 09:00:00 +0900\n"


def row(no, name, **kw):
    return {**dict.fromkeys(sheet.COLUMNS, ""), "番号": no, "名前": name, **kw}


def hold_event(uid, h1, h2, summary):
    return cs.Event(uid, datetime(2026, 12, 21, h1), datetime(2026, 12, 21, h2), summary)


class Folder(unittest.TestCase):
    """data/ と state/ を、使い捨てのフォルダに置きかえる。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        shutil.copytree(DATA, self.dir / "data")
        for name, value in (("DATA", self.dir / "data"), ("STATE", self.dir / "state")):
            p = mock.patch.object(cli, name, value)
            p.start()
            self.addCleanup(p.stop)

    def run_cli(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            cli.main(list(args))
        return out.getvalue()

    def propose(self):
        return self.run_cli("propose", "--record", str(RUN))

    def mbox(self, *mails):
        p = self.dir / "in.mbox"
        p.write_bytes(b"".join(b"From x\n" + m.encode("utf-8") + b"\n\n" for m in mails))
        return p


class SameTime(Folder):
    def test_approvals_at_the_same_time_are_all_kept(self):
        self.propose()
        ids = [p.id for p in cli.open_queue()[0].items if p.kind == "mail.label"][:16]
        gate = threading.Barrier(8)

        def approve(pid):
            gate.wait(10)
            cli.cmd_decide(mock.Mock(id=pid, user="ogawa"), True)

        with contextlib.redirect_stdout(io.StringIO()), ThreadPoolExecutor(8) as ex:
            list(ex.map(approve, ids))
        q, state = cli.open_queue()
        self.assertEqual([q.get(i).status for i in ids], [DONE] * 16)
        self.assertEqual(len(state.labels), 16)


class NextDay(Folder):
    def test_second_run_continues_from_the_approved_result(self):
        self.propose()
        q, _ = cli.open_queue()
        n = len(q.items)
        hold = next(p for p in q.items if p.kind == "calendar.hold")
        merge = next(p for p in q.items if p.kind == "sheet.merge")
        for p in (hold, merge):
            self.run_cli("approve", p.id, "--user", "sasaki")
        self.assertIn("0 件", self.propose())
        q, state = cli.open_queue()
        self.assertEqual(len(q.items), n)
        self.assertEqual(q.get(hold.id).status, DONE)
        self.assertTrue(any(e.uid == hold.payload["uid"] for e in state.calendar))
        self.assertFalse(any(r["番号"] == merge.payload["drop"] for r in state.customers))

    def test_only_new_mail_is_asked_and_the_held_time_is_not_offered(self):
        d = date.today().toordinal() + 14
        day = next(x for x in map(date.fromordinal, range(d, d + 7)) if x.weekday() == 0)
        mail = "Message-ID: <{0}@x>\nFrom: a@example.com\nSubject: s{0}\n" + DATE + "\nhello"
        box = self.dir / "data" / "inbox.mbox"
        llm = by_question({"分類": {"category": "予約・変更"}, "急ぎ度": {"urgency": "中"}, "下書き": {"draft": "確認します"},
                           "希望の日": {"dates": [day.isoformat()], "part": "午前"}, "同じ人か": {"answer": "別"}})
        llm.model = "m"
        with mock.patch("office_assistant.llm.LocalLLM", return_value=llm):
            shutil.copy(self.mbox(mail.format("n1")), box)
            self.run_cli("propose")
            first = next(p for p in cli.open_queue()[0].items if p.kind == "calendar.hold")
            self.assertEqual(first.payload["start"], f"{day}T09:00:00")
            self.run_cli("approve", first.id, "--user", "sasaki")
            llm.calls.clear()
            shutil.copy(self.mbox(mail.format("n1"), mail.format("n2")), box)
            self.run_cli("propose")
        self.assertFalse(any("s1" in c["user"] or "sn1" in c["user"] for c in llm.calls))
        self.assertTrue(any("sn2" in c["user"] for c in llm.calls))
        later = [p for p in cli.open_queue()[0].items if p.payload.get("uid", "").startswith("hold-n2")]
        self.assertEqual(later, [])  # 午前はもう仮押さえでうまっている


class Merge(unittest.TestCase):
    a = row("1", "山田 花", 電話="090-0000-0001", 住所="那覇市", メール="A@example.com")
    b = row("2", "山田花", 電話="090 0000 0002", 住所="浦添市", メール="a@example.com")

    def test_person_sees_what_will_be_lost(self):
        self.assertEqual(sheet.lost_values(self.a, self.b), {"電話": "090 0000 0002", "住所": "浦添市"})
        self.assertIn("090 0000 0002", sheet.lost_notes(self.a, self.b)[0])
        self.assertEqual(sheet.lost_notes(self.a, dict(self.a, 番号="3")), [])

    def test_removed_row_is_kept(self):
        with tempfile.TemporaryDirectory() as d:
            st = assistant.State(customers=[self.a, self.b])
            assistant.Executor(st).run("sheet.merge", {"keep": "1", "drop": "2"})
            st.save(Path(d))
            self.assertEqual(assistant.State.load(Path(d)).merged, [self.b])


class OddMail(Folder):
    def test_one_bad_mail_does_not_stop_the_rest(self):
        got = load_mbox(self.mbox(
            "Message-ID: <a@x>\nFrom: a@x\nSubject: no date\n\nhi",
            "Message-ID: <b@x>\nFrom: a@x\nSubject: charset\n" + DATE + "Content-Type: text/plain; charset=x-foo\n\nhi",
            "Message-ID: <c@x>\nFrom: a@x\nSubject: ok\n" + DATE + "\nhi"))
        self.assertEqual([(m.id, m.body, bool(m.problems)) for m in got], [("a", "hi", True), ("b", "hi", True), ("c", "hi", False)])
        r = process_mail(got[0], by_question({"分類": {"category": "あやしい"}}))
        self.assertTrue(r.needs_human)
        b = assistant.build(DATA, [r.to_dict()], [], "m")
        self.assertTrue(any(p.kind == "mail.review" for p in b["queue"].items))

    def test_html_only_mail_is_read_and_flagged(self):
        m, = load_mbox(self.mbox("Message-ID: <a@x>\nFrom: a@x\nSubject: s\n" + DATE
                                 + "Content-Type: text/html; charset=utf-8\n\n<style>p{}</style><p>予約を<b>変えたい</b></p><p>二行目</p>"))
        self.assertEqual(m.body, "予約を変えたい\n二行目")
        self.assertIn("HTML", m.problems[0])

    def test_same_number_from_another_sender_is_another_mail(self):
        one, two = ("Message-ID: <1@x>\nFrom: a@x\nSubject: s\n" + DATE + "\nhi", "Message-ID: <1@y>\nFrom: b@y\nSubject: s\n" + DATE + "\nyo")
        got = load_mbox(self.mbox(one, two, one))
        self.assertEqual([m.id for m in got], ["1", "1@y"])
        from office_assistant.mailbox_file import fingerprint
        seen = {"1": fingerprint(got[0].sender, got[0].subject, got[0].date_text, got[0].body)}
        self.assertEqual([m.id for m in load_mbox(self.mbox(two), seen)], ["1@y"])  # 次の日に来ても分ける

    def test_subject_and_dotted_numbers_are_hidden_from_ai(self):
        m, = load_mbox(self.mbox("Message-ID: <a@x>\nFrom: a@x\nSubject: call 090-1111-2222 me@example.com\n" + DATE
                                 + "\n090.1111.2222 / 090 - 1111 - 2222 / 2026.12.08 09:00"))
        text, _ = mail_text(m)
        self.assertNotRegex(text, r"1111|me@example")
        self.assertIn("2026.12.08 09:00", text)


class OddTable(Folder):
    def write(self, change, encoding="utf-8"):
        p = self.dir / "data" / "customers.csv"
        lines = (DATA / "customers.csv").read_text(encoding="utf-8").strip().split("\n")
        p.write_bytes("\n".join(change(lines)).encode(encoding))

    def test_extra_column_is_kept_to_the_end(self):
        self.write(lambda ls: [ls[0] + ",備考"] + [x + f",メモ{i}" for i, x in enumerate(ls[1:], 1)])
        self.propose()
        p = next(p for p in cli.open_queue()[0].items if p.kind == "sheet.merge")
        self.run_cli("approve", p.id, "--user", "sasaki")
        rows = cli.open_queue()[1].customers
        self.assertEqual((len(rows), rows[0]["備考"]), (30, "メモ1"))

    def test_excel_mark_and_old_japanese_encoding(self):
        want = sheet.load_rows(DATA / "customers.csv")
        for enc in ("utf-8-sig", "cp932"):
            self.write(lambda ls: ls, enc)
            self.assertEqual(sheet.load_rows(self.dir / "data" / "customers.csv"), want, enc)

    def test_unreadable_table_leaves_nothing_half_saved(self):
        self.write(lambda ls: [ls[0].replace("電話", "TEL")] + ls[1:])
        with self.assertRaisesRegex(SystemExit, "電話"):
            self.propose()
        self.assertFalse((cli.STATE / "queue.json").exists())
        self.write(lambda ls: ls)
        self.propose()


class OtherCalendars(unittest.TestCase):
    def event(self, *lines):
        return cs.parse_ics("\n".join(["BEGIN:VEVENT", "UID:g", "SUMMARY:予定", *lines, "END:VEVENT"]))

    def test_world_time_and_other_zones_become_japan_time(self):
        for a, b in (("DTSTART:20261221T010000Z", "DTEND:20261221T030000Z"),
                     ("DTSTART;TZID=Asia/Singapore:20261221T090000", "DTEND;TZID=Asia/Singapore:20261221T110000"),
                     ('DTSTART;TZID="Tokyo Standard Time":20261221T100000', "DTEND;TZID=Asia/Tokyo:20261221T120000")):
            ev, = self.event(a, b)
            self.assertEqual((ev.start.hour, ev.end.hour), (10, 12), a)

    def test_unknown_zone_stops_instead_of_guessing(self):
        with self.assertRaisesRegex(ValueError, "Moon/Base"):
            self.event("DTSTART;TZID=Moon/Base:20261221T090000")
        with self.assertRaises(ValueError):
            self.event("DTSTART:20261221T010000Z", "RRULE:FREQ=WEEKLY;BYDAY=MO")

    def test_repeating_event_blocks_later_days_and_survives_saving(self):
        cal = self.event("DTSTART;TZID=Asia/Tokyo:20261221T090000", "DTEND;TZID=Asia/Tokyo:20261221T120000", "RRULE:FREQ=WEEKLY;UNTIL=20270131T000000Z")
        for c in (cal, cs.parse_ics(cs.write_ics(cal))):
            self.assertEqual(cs.free_slots(c, date(2027, 1, 4), "午前"), [])
            self.assertNotEqual(cs.free_slots(c, date(2027, 1, 5), "午前"), [])
            self.assertNotEqual(cs.free_slots(c, date(2027, 2, 8), "午前"), [])
        self.assertTrue(cs.clashes(cs.Event("n", datetime(2027, 1, 4, 11), datetime(2027, 1, 4, 13), ""), cal))

    def test_monthly_and_daily_rules(self):
        def busy(rule, d):
            cal = self.event("DTSTART;TZID=Asia/Tokyo:20261210T090000", "DTEND;TZID=Asia/Tokyo:20261210T120000", "RRULE:" + rule)
            return cs.free_slots(cal, d, "午前") == []
        self.assertTrue(busy("FREQ=MONTHLY", date(2027, 2, 10)))
        self.assertFalse(busy("FREQ=MONTHLY", date(2027, 2, 9)))
        self.assertTrue(busy("FREQ=MONTHLY;BYDAY=2TH", date(2027, 1, 14)))
        self.assertTrue(busy("FREQ=DAILY", date(2027, 1, 5)))
        self.assertTrue(busy("FREQ=YEARLY", date(2027, 12, 10)))

    def test_one_moved_day_does_not_erase_the_series(self):
        master = self.event("DTSTART;TZID=Asia/Tokyo:20261221T090000", "RRULE:FREQ=WEEKLY")
        moved = self.event("SEQUENCE:1", "DTSTART;TZID=Asia/Tokyo:20261229T140000", "RECURRENCE-ID;TZID=Asia/Tokyo:20261228T090000")
        cal, _, _ = cs.sync(master, moved)
        self.assertEqual(len(cal), 2)


class Overlap(unittest.TestCase):
    def test_booking_added_after_the_question_stops_the_approval(self):
        b = assistant.build(DATA, [], [], "m", audit=Audit())
        p = next(p for p in b["queue"].items if p.kind == "calendar.conflict")
        start = datetime.fromisoformat(p.payload["start"])
        late = cs.Event("late", start, datetime.fromisoformat(p.payload["end"]), "あとから来た予定")
        b["state"].calendar.append(late)
        b["queue"].approve(p.id, "sasaki")
        self.assertEqual(p.status, FAILED)
        self.assertIn("あとから来た予定", p.result)
        self.assertFalse(any(e.uid == p.payload["uid"] for e in b["state"].calendar))
        again = assistant.build(DATA, [], [], "m", queue=b["queue"], state=b["state"])["queue"].items[-1]
        self.assertEqual((again.kind, again.status), ("calendar.conflict", WAITING))
        self.assertIn("あとから来た予定", again.title)
        b["queue"].approve(again.id, "sasaki")
        self.assertEqual(again.status, DONE)


class PastDays(unittest.TestCase):
    def kinds(self, day, today=None, received="2026-12-14（月） 10:30"):
        m = {"id": "x", "sender": "a", "subject": "s", "date": received, "body": "b", "category": None, "urgency": None,
             "draft": "", "needs_human": False, "notes": [], "dates": {"dates": [day], "part": "午前"}}
        items = assistant.build(DATA, [m], [], "m", today=today)["queue"].items
        return [(p.payload.get("start") or p.title) for p in items if p.kind in ("calendar.hold", "mail.review")]

    def test_no_hold_before_the_mail_arrived_or_before_today(self):
        self.assertEqual(len(self.kinds("2020-01-06")), 1)
        self.assertIn("過ぎています", self.kinds("2020-01-06")[0])
        self.assertIn("過ぎています", self.kinds("2026-12-21", received="2026-12-21（月） 10:30")[0])  # 9時・10時の枠は、届いた時刻より前
        self.assertIn("T", self.kinds("2026-12-21")[0])
        self.assertIn("過ぎています", self.kinds("2026-12-21", today=date(2026, 12, 28))[0])
