"""FastAPI の口のテスト。uvicorn を 127.0.0.1 の空いたポートに立て、標準の urllib で呼ぶ。終わったら止める。

FastAPI が入っていない Python（.venv の外）では飛ばす。
"""

import http.client
import json
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from tests.helpers import ROOT

try:
    import uvicorn
    from office_assistant import __main__ as cli
    from office_assistant import web
except ImportError:  # pragma: no cover
    uvicorn = None


@unittest.skipIf(uvicorn is None, "FastAPI が入っていない（.venv/bin/python で動かす）")
class Web(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.old_state = cli.STATE
        cli.STATE = Path(cls.tmp.name)
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        cls.port = s.getsockname()[1]
        s.close()
        cls.server = uvicorn.Server(uvicorn.Config(web.app, host="127.0.0.1", port=cls.port, log_level="error"))
        cls.thread = threading.Thread(target=cls.server.run, daemon=True)
        cls.thread.start()
        for _ in range(100):
            if cls.server.started:
                break
            time.sleep(0.05)

    @classmethod
    def tearDownClass(cls):
        cls.server.should_exit = True
        cls.thread.join(5)
        cli.STATE = cls.old_state
        cls.tmp.cleanup()

    def call(self, path, user=None, method="GET", body=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json", **({"X-User": user} if user else {})})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                raw = r.read().decode()
                return r.status, json.loads(raw) if r.headers.get_content_type() == "application/json" else raw
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read().decode())

    def test_1_page_and_info(self):
        code, page = self.call("/")
        self.assertEqual(code, 200)
        self.assertIn("社内だけで動く事務アシスタント", page)
        code, js = self.call("/data/record.js")
        self.assertNotIn("OFFICE_RECORD", js)
        code, info = self.call("/api/info")
        self.assertEqual(info["model"], "zai-org/glm-4.6v-flash")
        self.assertTrue((cli.STATE / "queue.json").exists())

    def test_2_who_sees_what(self):
        self.assertEqual(self.call("/api/proposals")[0], 401)
        _, tanaka = self.call("/api/proposals", "tanaka")
        self.assertEqual({p["resource"] for p in tanaka}, {"calendar:yoyaku"})
        _, ogawa = self.call("/api/proposals", "ogawa")
        self.assertIn("mail:madoguchi", {p["resource"] for p in ogawa})

    def test_3_approve_reject_and_rights(self):
        _, items = self.call("/api/proposals", "sasaki")
        label = next(p for p in items if p["kind"] == "mail.label" and p["status"] == "承認待ち")
        merge = next(p for p in items if p["kind"] == "sheet.merge" and p["status"] == "承認待ち")
        code, err = self.call(f"/api/proposals/{label['id']}/approve", "tanaka", "POST")
        self.assertEqual(code, 403)
        code, err = self.call(f"/api/proposals/{merge['id']}/approve", "ogawa", "POST")
        self.assertEqual(code, 403)
        self.assertIn("できません", err["error"])
        code, done = self.call(f"/api/proposals/{label['id']}/approve", "ogawa", "POST")
        self.assertEqual((code, done["status"], done["decided_by"]), (200, "実行済み", "ogawa"))
        code, _ = self.call(f"/api/proposals/{label['id']}/reject", "ogawa", "POST")
        self.assertEqual(code, 409)
        self.assertEqual(self.call("/api/proposals/p999/approve", "ogawa", "POST")[0], 404)
        labels = json.loads((cli.STATE / "files" / "mail_labels.json").read_text(encoding="utf-8"))
        self.assertIn(label["title"].split("「")[0], labels)

    def test_4_audit_and_permissions(self):
        code, _ = self.call("/api/permissions", "ogawa", "POST", {"user": "ogawa", "resource": "sheet:customers", "level": "承認"})
        self.assertEqual(code, 403)
        code, _ = self.call("/api/permissions", "sasaki", "POST", {"user": "ogawa", "resource": "sheet:customers", "level": "承認"})
        self.assertEqual(code, 200)
        _, mine = self.call("/api/audit", "ogawa")
        self.assertTrue(all(e["actor"] in ("ogawa", "同期のプログラム") for e in mine))
        _, everything = self.call("/api/audit", "sasaki")
        self.assertIn("権限を変えた", [e["action"] for e in everything])
        code, _ = self.call("/api/permissions", "sasaki", "POST", {"user": "ogawa", "resource": "sheet:customers", "level": None})
        self.assertEqual(code, 200)

    def test_6_other_host_names_are_refused(self):
        for host, want in (("evil.example", 400), (f"localhost:{self.port}", 200)):
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
            c.request("GET", "/api/proposals", headers={"Host": host, "X-User": "sasaki"})
            self.assertEqual(c.getresponse().status, want, host)
            c.close()

    def test_5_listens_only_on_this_pc(self):
        src = (ROOT / "src" / "office_assistant" / "web.py").read_text(encoding="utf-8")
        self.assertIn('host="127.0.0.1"', src)
        self.assertNotIn("0.0.0.0\"", src.replace('0.0.0.0 などにはしない', ''))
