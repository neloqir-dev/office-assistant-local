"""承認された案を実行する、普通のプログラム。手元の状態（ラベル・下書き・カレンダー・顧客の表）だけを変える。

ここには、メールを送る・メールを消す・共有や権限を変える処理はありません。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import calendar_sync as cs
from . import sheet


@dataclass
class State:
    labels: dict = field(default_factory=dict)      # メールの id → {"category", "urgency"}
    drafts: dict = field(default_factory=dict)      # メールの id → 下書き（保存するだけ）
    reviewed: list = field(default_factory=list)    # 人が確かめた印
    calendar: list = field(default_factory=list)    # cs.Event
    customers: list = field(default_factory=list)   # 顧客の表の行

    def save(self, folder: Path) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "mail_labels.json").write_text(json.dumps(self.labels, ensure_ascii=False, indent=1), encoding="utf-8")
        (folder / "drafts.json").write_text(json.dumps(self.drafts, ensure_ascii=False, indent=1), encoding="utf-8")
        (folder / "reviewed.json").write_text(json.dumps(self.reviewed, ensure_ascii=False, indent=1), encoding="utf-8")
        (folder / "calendar.ics").write_text(cs.write_ics(self.calendar), encoding="utf-8", newline="")
        (folder / "customers.csv").write_text(sheet.dump_rows(self.customers), encoding="utf-8")

    @classmethod
    def load(cls, folder: Path) -> "State":
        j = lambda n: json.loads((folder / n).read_text(encoding="utf-8"))
        return cls(labels=j("mail_labels.json"), drafts=j("drafts.json"), reviewed=j("reviewed.json"),
                   calendar=cs.parse_ics((folder / "calendar.ics").read_text(encoding="utf-8")),
                   customers=sheet.load_rows(folder / "customers.csv"))


class Executor:
    def __init__(self, state: State):
        self.state = state

    def run(self, kind: str, p: dict) -> str:
        s = self.state
        if kind == "mail.label":
            s.labels[p["mail_id"]] = {"category": p["category"], "urgency": p["urgency"]}
            return f'{p["mail_id"]} に「{p["category"]}・急ぎ度 {p["urgency"]}」の札を付けました'
        if kind == "mail.save_draft":
            s.drafts[p["mail_id"]] = p["draft"]
            return f'{p["mail_id"]} の返事の下書きを保存しました（送っていません）'
        if kind in ("mail.review", "sheet.review"):
            s.reviewed.append(p["target"])
            return f'{p["target"]} に「確かめた」の印を付けました'
        if kind == "calendar.hold":
            start, end = datetime.fromisoformat(p["start"]), datetime.fromisoformat(p["end"])
            s.calendar = cs.hold(s.calendar, p["uid"], start, end, p["summary"])
            return f'{start:%m/%d %H:%M}〜{end:%H:%M} に仮押さえを入れました（{p["summary"]}）'
        if kind == "calendar.conflict":
            ev = cs.Event(uid=p["uid"], start=datetime.fromisoformat(p["start"]), end=datetime.fromisoformat(p["end"]),
                          summary=p["summary"], sequence=p["sequence"])
            s.calendar = cs.add_anyway(s.calendar, ev)
            return f'重なりを承知で {ev.start:%m/%d %H:%M}〜{ev.end:%H:%M} に入れました（{ev.summary}）'
        if kind == "sheet.merge":
            s.customers = sheet.merge(s.customers, p["keep"], p["drop"])
            return f'顧客の表の {p["drop"]} 番を {p["keep"]} 番にまとめました'
        raise ValueError(f"{kind} は実行できない種類です")
