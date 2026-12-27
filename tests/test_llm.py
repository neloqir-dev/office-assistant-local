import json
import os
import re
import threading
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

from tests.helpers import ROOT
from office_assistant.llm import LLMError, LocalLLM, parse_openai_response


class LocalOnly(unittest.TestCase):
    def test_refuses_hosts_outside_this_pc(self):
        for url in ("https://api.openai.com/v1", "http://192.168.1.20:1234/v1", "http://example.com/v1",
                    "http://localhost.example.com/v1"):
            with self.assertRaises(LLMError, msg=url):
                LocalLLM(model="m", base_url=url)

    def test_accepts_localhost(self):
        for url in ("http://localhost:1234/v1", "http://127.0.0.1:1234/v1", "http://[::1]:1234/v1"):
            LocalLLM(model="m", base_url=url)

    def test_only_llm_py_talks_to_the_network(self):
        net = re.compile(r"^\s*(import|from)\s+(urllib|http|socket|requests|httpx|ssl|smtplib|imaplib)\b", re.M)
        hits = [p.name for p in (ROOT / "src" / "office_assistant").glob("*.py") if net.search(p.read_text(encoding="utf-8"))]
        self.assertEqual(hits, ["llm.py"])

    def test_no_external_ai_sdk_anywhere(self):
        for p in list((ROOT / "src").rglob("*.py")) + list((ROOT / "scripts").glob("*.py")):
            t = p.read_text(encoding="utf-8")
            self.assertNotRegex(t, r"import (anthropic|openai)|api\.anthropic\.com|api\.openai\.com", p.name)


class FakeLMStudio(BaseHTTPRequestHandler):
    bodies = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeLMStudio.bodies.append((self.path, body))
        out = {"model": body["model"], "choices": [{"message": {"content": '{"category":"苦情"}'}, "finish_reason": "stop"}],
               "usage": {"prompt_tokens": 50, "completion_tokens": 8}}
        data = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


class RoundTrip(unittest.TestCase):
    def test_talks_to_a_local_server_and_records_the_host(self):
        srv = HTTPServer(("127.0.0.1", 0), FakeLMStudio)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            llm = LocalLLM(model="zai-org/glm-4.6v-flash", base_url=f"http://127.0.0.1:{srv.server_port}/v1")
            r = llm.complete("sys", "user", {"type": "object"}, 48)
        finally:
            srv.shutdown()
            srv.server_close()
        self.assertEqual(r.text, '{"category":"苦情"}')
        self.assertEqual(r.stop_reason, "end_turn")
        self.assertEqual(llm.hosts_used, {"127.0.0.1"})
        path, body = FakeLMStudio.bodies[-1]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(body["max_tokens"], 48)
        self.assertEqual(body["temperature"], 0)
        self.assertEqual(body["response_format"]["type"], "json_schema")

    def test_proxy_settings_are_not_used(self):
        """会社の PC などにプロキシの設定があっても、メールの文はプロキシへ行かず、手元の AI に直接届く。"""
        class Proxy(FakeLMStudio):
            hits = []

            def do_POST(self):
                Proxy.hits.append(self.path)
                super().do_POST()

        ai, proxy = HTTPServer(("127.0.0.1", 0), FakeLMStudio), HTTPServer(("127.0.0.1", 0), Proxy)
        for s in (ai, proxy):
            threading.Thread(target=s.serve_forever, daemon=True).start()
        p = f"http://127.0.0.1:{proxy.server_port}"
        env = {k: v for k, v in os.environ.items() if not k.lower().endswith("_proxy")}
        env.update({"http_proxy": p, "https_proxy": p, "all_proxy": p})
        urllib.request.install_opener(None)  # 前のテストが覚えた設定を使わせない
        try:
            with mock.patch.dict(os.environ, env, clear=True):
                llm = LocalLLM(model="m", base_url=f"http://localhost:{ai.server_port}/v1")
                r = llm.complete("sys", "メールの文", {"type": "object"}, 48)
        finally:
            urllib.request.install_opener(None)
            for s in (ai, proxy):
                s.shutdown()
                s.server_close()
        self.assertEqual(Proxy.hits, [])
        self.assertEqual(r.text, '{"category":"苦情"}')
        path, body = FakeLMStudio.bodies[-1]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(body["messages"][1]["content"], "メールの文")

    def test_length_means_cut_off(self):
        r = parse_openai_response({"choices": [{"message": {"content": "{"}, "finish_reason": "length"}]}, "m")
        self.assertEqual(r.stop_reason, "max_tokens")
