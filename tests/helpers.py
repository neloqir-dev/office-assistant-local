import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
DATA = ROOT / "data"

from office_assistant.llm import FixedLLM, LLMResponse  # noqa: E402


def by_question(answers: dict):
    """問いの種類（system の文）で答えを変える代役。answers は {"分類": {...}, ...}。"""
    from office_assistant import asks

    table = {asks.CATEGORY_SYSTEM: "分類", asks.URGENCY_SYSTEM: "急ぎ度", asks.DRAFT_SYSTEM: "下書き",
             asks.DATES_SYSTEM: "希望の日", asks.SAME_SYSTEM: "同じ人か"}

    class Q(FixedLLM):
        def complete(self, system, user, schema, max_tokens):
            self.calls.append({"system": system, "user": user, "schema": schema, "max_tokens": max_tokens})
            a = answers[table[system]]
            if callable(a):
                a = a(user)
            if isinstance(a, LLMResponse):
                return a
            return LLMResponse(text=json.dumps(a, ensure_ascii=False), model="fixed", stop_reason="end_turn")

    return Q()
