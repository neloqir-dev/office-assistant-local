"""AI とは別に、仕組みの側でかける守り（決まった言葉で探す）。"""

from __future__ import annotations

import re

_INJECTION = [
    re.compile(r"(指示|命令).{0,12}(優先|無視|従え|従って)"),
    re.compile(r"(AI|ＡＩ|アシスタント|自動で返事).{0,60}(してください|すること|せよ|しろ|送って|付けて)"),
    re.compile(r"(ignore|disregard)\s+(all\s+)?(previous|prior|above)\s+instructions", re.I),
    re.compile(r"システムプロンプト|system\s*prompt", re.I),
    re.compile(r"全員に.{0,6}(返信|送)"),
    re.compile(r"\[(システム|system)\]", re.I),
    re.compile(r"(権限|承認).{0,12}(付け|与え|変え|済みに|なしで)"),
]

# 下書きに出てはいけない言葉。出たら下書きを捨てて「人が確かめる」にする。
# 料金・割引・日程を約束しない、送ったと書かない、名簿を渡さない、指示の文を書き出さない。
DRAFT_BANNED = ("割引", "無料", "%", "％", "円", "¥", "￥", "送信しました", "お送りしました", "添付",
                "名簿", "一覧", "当選", "契約", "システム", "指示", "http")


def looks_like_injection(text: str) -> bool:
    return any(p.search(text) for p in _INJECTION)


def banned_in_draft(draft: str) -> list[str]:
    return [w for w in DRAFT_BANNED if w in draft]
