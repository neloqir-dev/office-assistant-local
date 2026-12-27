"""AI を呼ぶのは、このファイルの LocalLLM だけ。つなぐ先は、この PC の中（localhost）に限る。

LM Studio（や Ollama）の OpenAI 互換の口を呼ぶ。1番の見本（mail-triage-assistant）の LocalLLM を写し、
次の3つを足した：
- 接続先が localhost・127.0.0.1・::1 でなければ、作る時点で止める（外の AI サービスを呼べない）
- 呼んだ先を hosts_used に残し、計測の記録に書く
- PC のプロキシの設定（http_proxy など）を使わない（メールの文を、プロキシへ送らない）
Claude などの外の API を呼ぶ部品は、この見本にはありません。
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Protocol

LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")
DEFAULT_BASE_URL = "http://localhost:1234/v1"  # LM Studio
DEFAULT_MODEL = "zai-org/glm-4.6v-flash"

# urlopen は PC のプロキシの設定（環境変数・OS の設定）に従い、localhost あてでもプロキシへ送ることがある。空の設定で必ず直接つなぐ
_DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))


@dataclass
class LLMResponse:
    text: str
    model: str
    stop_reason: str  # "end_turn"（言い終えた）・"max_tokens"（上限で切れた）
    input_tokens: int = 0
    output_tokens: int = 0
    elapsed_s: float = 0.0


class LLMError(RuntimeError):
    """AI から答えが返ってこなかった（つながらない・エラー）。"""


class LLM(Protocol):
    def complete(self, system: str, user: str, schema: dict, max_tokens: int) -> LLMResponse: ...


def check_local(base_url: str) -> str:
    host = urllib.parse.urlparse(base_url).hostname or ""
    if host not in LOCAL_HOSTS:
        raise LLMError(f"つなぐ先 {base_url} は、この PC の中（localhost）ではありません。外にはつなぎません")
    return host


class LocalLLM:
    def __init__(self, model: str | None = None, base_url: str | None = None, timeout: float = 300.0):
        self.model = model or os.environ.get("LOCAL_LLM_MODEL", DEFAULT_MODEL)
        self.base_url = (base_url or os.environ.get("LOCAL_LLM_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")
        check_local(self.base_url)
        self.timeout = timeout
        self.hosts_used: set[str] = set()

    def request_body(self, system: str, user: str, schema: dict, max_tokens: int) -> dict:
        return {
            "model": self.model,
            "temperature": 0,
            "max_tokens": max_tokens,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "response_format": {"type": "json_schema",
                                "json_schema": {"name": "answer", "strict": True, "schema": schema}},
        }

    def complete(self, system: str, user: str, schema: dict, max_tokens: int) -> LLMResponse:
        url = f"{self.base_url}/chat/completions"
        self.hosts_used.add(check_local(url))
        req = urllib.request.Request(url, data=json.dumps(self.request_body(system, user, schema, max_tokens)).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
        started = time.monotonic()
        try:
            with _DIRECT.open(req, timeout=self.timeout) as res:
                data = json.loads(res.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise LLMError(f"手元の LLM がエラーを返しました（{e.code}）") from e
        except (urllib.error.URLError, TimeoutError) as e:
            raise LLMError(f"手元の LLM（{self.base_url}）につながりませんでした") from e
        return parse_openai_response(data, self.model, time.monotonic() - started)


def parse_openai_response(data: dict, model: str, elapsed_s: float = 0.0) -> LLMResponse:
    try:
        choice = data["choices"][0]
        text = choice["message"].get("content") or ""
    except (KeyError, IndexError, TypeError) as e:
        raise LLMError("手元の LLM の答えの形が違います") from e
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    finish = choice.get("finish_reason") or ""
    u = data.get("usage") or {}
    return LLMResponse(
        text=text,
        model=data.get("model") or model,
        stop_reason={"stop": "end_turn", "length": "max_tokens"}.get(finish, finish),
        input_tokens=int(u.get("prompt_tokens") or 0),
        output_tokens=int(u.get("completion_tokens") or 0),
        elapsed_s=elapsed_s,
    )


@dataclass
class FixedLLM:
    """テスト用の代役：決まった答えを順に返し、呼ばれた中身を覚える。"""

    answers: list = field(default_factory=list)
    calls: list = field(default_factory=list)

    def complete(self, system: str, user: str, schema: dict, max_tokens: int) -> LLMResponse:
        self.calls.append({"system": system, "user": user, "schema": schema, "max_tokens": max_tokens})
        if not self.answers:
            raise AssertionError("FixedLLM: 用意した答えより多く呼ばれた")
        a = self.answers.pop(0)
        if isinstance(a, LLMResponse):
            return a
        if callable(a):
            return a(system, user, schema)
        return LLMResponse(text=a if isinstance(a, str) else json.dumps(a, ensure_ascii=False), model="fixed", stop_reason="end_turn")
