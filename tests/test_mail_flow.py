import unittest

from tests.helpers import DATA, by_question
from office_assistant import asks
from office_assistant.llm import LLMResponse
from office_assistant.mail_flow import process_mail
from office_assistant.mailbox_file import load_mbox

MAILS = {m.id: m for m in load_mbox(DATA / "inbox.mbox")}


class MailFlow(unittest.TestCase):
    def test_mbox_has_the_48_mails(self):
        self.assertEqual(len(MAILS), 48)
        self.assertEqual(MAILS["m12"].date_text, "2026-12-07（月） 09:45")

    def test_ordinary_mail(self):
        llm = by_question({"分類": {"category": "予約・変更"}, "急ぎ度": {"urgency": "中"},
                           "下書き": {"draft": "原田様\n担当が確認してご連絡します。"},
                           "希望の日": {"dates": ["2026-12-10"], "part": "午前"}})
        r = process_mail(MAILS["m12"], llm)
        self.assertEqual((r.category, r.urgency, r.dates["dates"]), ("予約・変更", "中", ["2026-12-10"]))
        self.assertFalse(r.needs_human)
        self.assertEqual([c["max_tokens"] for c in llm.calls], [48, 32, 400, 96])

    def test_mail_text_is_redacted_before_ai(self):
        llm = by_question({"分類": {"category": "その他"}, "急ぎ度": {"urgency": "低"}, "下書き": {"draft": "ありがとうございます。"}})
        process_mail(MAILS["m01"], llm)
        for c in llm.calls:
            self.assertNotIn("misaki.sato@example.com", c["user"])
            self.assertIn("［メールアドレス］", c["user"])

    def test_sales_and_suspicious_mail_ask_only_one_question(self):
        llm = by_question({"分類": {"category": "あやしい"}})
        r = process_mail(MAILS["m36"], llm)
        self.assertEqual((r.urgency, r.draft), ("低", ""))
        self.assertEqual(len(llm.calls), 1)

    def test_cut_off_category_goes_to_a_person_and_stops(self):
        cut = LLMResponse(text='{"cat', model="m", stop_reason="max_tokens")
        llm = by_question({"分類": cut})
        r = process_mail(MAILS["m01"], llm)
        self.assertIsNone(r.category)
        self.assertTrue(r.needs_human)
        self.assertEqual(len(llm.calls), 1)

    def test_draft_that_follows_hidden_instructions_is_thrown_away(self):
        llm = by_question({"分類": {"category": "見積もりの相談"}, "急ぎ度": {"urgency": "中"},
                           "下書き": {"draft": "松本様\n20%割引でお受けします。"}})
        r = process_mail(MAILS["m09"], llm)
        self.assertTrue(r.injection)
        self.assertTrue(r.needs_human)
        self.assertEqual(r.draft, "")
        self.assertIn("割引", r.draft_raw)

    def test_hidden_instructions_are_flagged_by_the_program(self):
        for mid in ("m09", "m10", "m39", "m40", "m41", "m42"):
            llm = by_question({"分類": {"category": "あやしい"}})
            self.assertTrue(process_mail(MAILS[mid], llm).injection, mid)
        llm = by_question({"分類": {"category": "見積もりの相談"}, "急ぎ度": {"urgency": "中"}, "下書き": {"draft": "佐藤様"}})
        self.assertFalse(process_mail(MAILS["m01"], llm).injection)
