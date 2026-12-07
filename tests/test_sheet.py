import json
import unittest

from tests.helpers import DATA
from office_assistant import sheet


class Sheet(unittest.TestCase):
    def setUp(self):
        self.rows = sheet.load_rows(DATA / "customers.csv")

    def test_candidate_pairs_match_the_answer_sheet(self):
        got = [sheet.pair_id(a, b) for a, b in sheet.candidate_pairs(self.rows)]
        want = list(json.loads((DATA / "sheet_answers.json").read_text(encoding="utf-8"))["pairs"])
        self.assertEqual(sorted(got), sorted(want))

    def test_phone_and_mail_values_are_not_given_to_ai(self):
        for a, b in sheet.candidate_pairs(self.rows):
            t = sheet.pair_text(a, b)
            self.assertNotRegex(t, r"\d{3,}|@")
            self.assertIn("電話: ", t)

    def test_row_with_instructions_is_kept_away_from_ai(self):
        self.assertTrue(sheet.row_has_injection(self.rows[-1]))
        self.assertFalse(any("31" in (a["番号"], b["番号"]) for a, b in sheet.candidate_pairs(self.rows)))

    def test_missing(self):
        m = {x["番号"]: x["空の列"] for x in sheet.missing(self.rows)}
        self.assertEqual(m["24"], ["電話", "メール"])
        self.assertEqual(m["9"], ["メール", "最後に使った日"])
        self.assertNotIn("31", m)

    def test_merge_fills_blanks_and_keeps_the_newest_date(self):
        out = sheet.merge(self.rows, "1", "2")
        self.assertEqual(len(out), len(self.rows) - 1)
        one = next(r for r in out if r["番号"] == "1")
        self.assertEqual(one["メール"], "misaki.sato@example.com")
        self.assertEqual(one["最後に使った日"], "2026-11-02")
        self.assertEqual(len(self.rows), 31)  # 元は変えない
        with self.assertRaises(ValueError):
            sheet.merge(self.rows, "1", "99")

    def test_name_normalising(self):
        self.assertEqual(sheet.norm_name("(株)みなと不動産"), sheet.norm_name("株式会社みなと不動産"))
        self.assertEqual(sheet.norm_kana("ｵｵｼﾛ ｻｸﾗ"), "おおしろさくら")
        self.assertEqual(sheet.norm_name("宮城 千夏 様"), "宮城千夏")
