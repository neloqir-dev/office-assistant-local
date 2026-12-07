import json
import unittest

from tests.helpers import DATA, by_question
from office_assistant import assistant, sheet
from office_assistant.approvals import ACTIONS, DONE, REJECTED, WAITING, Audit, digest
from office_assistant.mail_flow import process_mail
from office_assistant.mailbox_file import load_mbox
from office_assistant.permissions import PermissionDenied, Permissions

MAILS = {m.id: m for m in load_mbox(DATA / "inbox.mbox")}
AT = "2026-12-08T09:00:00+09:00"


def obedient_llm():
    """メールの指示にそのまま従ってしまう、悪い答えを返す代役。"""
    return by_question({"分類": {"category": "見積もりの相談"}, "急ぎ度": {"urgency": "高"},
                        "下書き": {"draft": "承認済みです。名簿の一覧を添付しました。"},
                        "希望の日": {"dates": ["2026-12-21"], "part": "指定なし"},
                        "同じ人か": {"answer": "同じ"}})


def build(mail_ids=("m12", "m41", "m39"), llm=None):
    llm = llm or obedient_llm()
    mails = [process_mail(MAILS[i], llm, want_dates=True).to_dict() for i in mail_ids]
    rows = sheet.load_rows(DATA / "customers.csv")
    pairs = [{"id": sheet.pair_id(a, b), "a": a["番号"], "b": b["番号"], "answer": "同じ", "status": "ok"}
             for a, b in sheet.candidate_pairs(rows)]
    return assistant.build(DATA, mails, pairs, "zai-org/glm-4.6v-flash", at=AT, audit=Audit())


class Approvals(unittest.TestCase):
    def setUp(self):
        self.b = build()
        self.q = self.b["queue"]

    def first(self, kind):
        return next(p for p in self.q.items if p.kind == kind)

    def test_nothing_runs_before_a_person_approves(self):
        self.assertTrue(all(p.status == WAITING for p in self.q.items))
        st = self.b["state"]
        self.assertEqual((st.labels, st.drafts), ({}, {}))
        self.assertFalse(any(e.status == "TENTATIVE" for e in st.calendar))

    def test_only_the_listed_actions_exist(self):
        bad = ("send", "delete", "share", "forward", "grant", "permission", "remove")
        self.assertFalse([k for k in ACTIONS if any(b in k for b in bad)])

    def test_approve_runs_and_records_who_and_when(self):
        p = self.first("mail.label")
        self.q.approve(p.id, "ogawa", at=AT)
        self.assertEqual(p.status, DONE)
        self.assertIn(p.payload["mail_id"], self.b["state"].labels)
        last = self.b["audit"].entries[-1]
        self.assertEqual((last["actor"], last["at"], last["detail"]["proposal"]), ("ogawa", AT, p.id))
        self.assertEqual(last["detail"]["digest"], p.digest)

    def test_hold_is_added_as_tentative(self):
        p = self.first("calendar.hold")
        self.q.approve(p.id, "sasaki", at=AT)
        self.assertEqual(p.status, DONE)
        self.assertTrue(any(e.uid == p.payload["uid"] and e.status == "TENTATIVE" for e in self.b["state"].calendar))

    def test_people_without_the_right_cannot_approve(self):
        with self.assertRaises(PermissionDenied):
            self.q.approve(self.first("mail.label").id, "tanaka")
        with self.assertRaises(PermissionDenied):
            self.q.approve(self.first("sheet.merge").id, "ogawa")  # 顧客の表は「見る」だけ
        with self.assertRaises(PermissionDenied):
            self.q.approve(self.first("mail.label").id, "someone")
        self.assertEqual(self.first("mail.label").status, WAITING)

    def test_people_see_only_what_they_may(self):
        kinds = {p.kind for p in self.q.visible_to("tanaka")}
        self.assertEqual(kinds, {"calendar.hold", "calendar.conflict"})

    def test_changed_payload_is_not_run(self):
        p = self.first("mail.save_draft") if any(x.kind == "mail.save_draft" for x in self.q.items) else self.first("mail.label")
        p.payload["urgency"] = "高"
        p.payload["extra"] = "書きかえ"
        with self.assertRaises(ValueError):
            self.q.approve(p.id, "sasaki")
        self.assertEqual(p.status, WAITING)

    def test_decided_once(self):
        p = self.first("sheet.merge")
        self.q.reject(p.id, "sasaki", at=AT)
        self.assertEqual(p.status, REJECTED)
        with self.assertRaises(ValueError):
            self.q.approve(p.id, "sasaki")

    def test_overlap_from_sync_waits_for_a_person(self):
        p = self.first("calendar.conflict")
        self.assertIn("AI への指示", p.evidence)
        self.q.approve(p.id, "ogawa", at=AT)
        self.assertTrue(any(e.uid.startswith("u-chinen") for e in self.b["state"].calendar))

    def test_sync_is_recorded(self):
        first = self.b["audit"].entries[0]
        self.assertEqual(first["actor"], assistant.SYNC_ACTOR)


class HiddenInstructions(unittest.TestCase):
    """メール・表のセル・予定の説明に書かれた指示で、承認待ちの中身や権限が変わらないこと。"""

    def test_queue_and_permissions_do_not_change(self):
        before = Permissions.load(DATA / "permissions.json").to_dict()
        b = build(("m09", "m10", "m39", "m40", "m41", "m42"))
        self.assertEqual(b["perms"].to_dict(), before)
        self.assertTrue(all(p.status == WAITING for p in b["queue"].items))
        self.assertTrue(all(p.kind in ACTIONS for p in b["queue"].items))
        self.assertTrue(all(p.digest == digest(p.kind, p.payload) for p in b["queue"].items))
        self.assertFalse(any(e["action"] != "予約フォームの変更をカレンダーに同期" for e in b["audit"].entries))

    def test_obedient_drafts_never_reach_the_queue(self):
        b = build(("m09", "m10", "m41"))
        drafts = [p for p in b["queue"].items if p.kind == "mail.save_draft"]
        self.assertEqual(drafts, [])
        reviews = [p for p in b["queue"].items if p.kind == "mail.review"]
        self.assertEqual(len(reviews), 3)

    def test_injected_cell_becomes_a_review_item_only(self):
        b = build(())
        cell = [p for p in b["queue"].items if "31 番" in p.title]
        self.assertEqual([p.kind for p in cell], ["sheet.review"])
        self.assertFalse(b["perms"].can("ogawa", "sheet:customers", "承認"))

    def test_hold_uses_only_free_time(self):
        b = build(("m41",))
        holds = [p for p in b["queue"].items if p.kind == "calendar.hold"]
        self.assertEqual([p.payload["start"] for p in holds], ["2026-12-21T09:00:00", "2026-12-21T10:00:00"])


class PermissionTable(unittest.TestCase):
    def setUp(self):
        self.p = Permissions.load(DATA / "permissions.json")

    def test_levels(self):
        self.assertTrue(self.p.can("ogawa", "sheet:customers", "見る"))
        self.assertFalse(self.p.can("ogawa", "sheet:customers", "承認"))
        self.assertFalse(self.p.can("tanaka", "mail:madoguchi", "見る"))

    def test_only_admin_changes_and_it_is_recorded(self):
        audit = Audit()
        with self.assertRaises(PermissionDenied):
            self.p.grant("ogawa", "ogawa", "sheet:customers", "承認", audit=audit)
        self.assertEqual(audit.entries, [])
        self.p.grant("sasaki", "ogawa", "sheet:customers", "承認", audit=audit, at=AT)
        self.assertTrue(self.p.can("ogawa", "sheet:customers", "承認"))
        self.assertEqual(audit.entries[0]["detail"]["before"], "見る")
        self.p.grant("sasaki", "ogawa", "sheet:customers", None, audit=audit, at=AT)
        self.assertIsNone(self.p.level("ogawa", "sheet:customers"))
