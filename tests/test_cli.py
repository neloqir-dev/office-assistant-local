import json
import os
import subprocess
import sys
import tempfile
import unittest

from tests.helpers import ROOT

RUN = ROOT / "runs" / "glm-4.6v-flash-small-asks.json"


@unittest.skipUnless(RUN.exists(), "測った記録がまだ無い")
class Cli(unittest.TestCase):
    def run_cli(self, *args, ok=True):
        env = dict(os.environ, OFFICE_STATE=self.dir, PYTHONPATH=str(ROOT / "src"))
        r = subprocess.run([sys.executable, "-m", "office_assistant", *args], capture_output=True, text=True, env=env)
        if ok:
            self.assertEqual(r.returncode, 0, r.stderr)
        return r

    def test_propose_approve_and_record(self):
        with tempfile.TemporaryDirectory() as d:
            self.dir = d
            self.run_cli("propose", "--record", str(RUN))
            out = self.run_cli("list", "--user", "tanaka").stdout
            self.assertNotIn("メールに", out)
            q = json.load(open(os.path.join(d, "queue.json"), encoding="utf-8"))
            label = next(p for p in q if p["kind"] == "mail.label")
            merge = next(p for p in q if p["kind"] == "sheet.merge")
            r = self.run_cli("approve", merge["id"], "--user", "ogawa", ok=False)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("できません", r.stderr)
            self.run_cli("approve", label["id"], "--user", "ogawa")
            labels = json.load(open(os.path.join(d, "files", "mail_labels.json"), encoding="utf-8"))
            self.assertIn(label["payload"]["mail_id"], labels)
            self.run_cli("grant", "--by", "sasaki", "--user", "ogawa", "--resource", "sheet:customers", "--level", "承認")
            self.run_cli("approve", merge["id"], "--user", "ogawa")
            audit = [json.loads(l) for l in open(os.path.join(d, "audit.jsonl"), encoding="utf-8")]
            self.assertEqual([e["actor"] for e in audit], ["同期のプログラム", "ogawa", "sasaki", "ogawa"])
            r = self.run_cli("grant", "--by", "ogawa", "--user", "tanaka", "--resource", "mail:madoguchi", "--level", "承認", ok=False)
            self.assertIn("管理者だけ", r.stderr)
