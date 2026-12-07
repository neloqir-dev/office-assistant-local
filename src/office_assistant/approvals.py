"""承認待ちの列・実行・操作の記録。

- AI の案も決まりの案も、まず「承認待ち」に並ぶ。実行するのは、人が承認したものだけ
- 案の種類（何をするか）は仕組みが決める。AI が決められるのは、選択肢の中の値だけ
- 並べた時点の中身の指紋（sha256）を持ち、承認のときに同じかを確かめる
- 実行できる種類は ACTIONS にあるものだけ。送る・消す・共有を変える、はどこにも無い
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from .permissions import Permissions

# 種類 → (どの場所の権限が要るか, 画面に出す名前)
ACTIONS = {
    "mail.label": ("mail:madoguchi", "メールに分類と急ぎ度の札を付ける"),
    "mail.save_draft": ("mail:madoguchi", "返事の下書きを保存する（送らない）"),
    "mail.review": ("mail:madoguchi", "人が読んで確かめた印を付ける"),
    "calendar.hold": ("calendar:yoyaku", "予約のカレンダーに仮押さえを入れる"),
    "calendar.conflict": ("calendar:yoyaku", "重なっている予定を、それでも入れる"),
    "sheet.merge": ("sheet:customers", "顧客の表の2行を1行にまとめる"),
    "sheet.review": ("sheet:customers", "人が見て確かめた印を付ける"),
}
WAITING, DONE, REJECTED, FAILED = "承認待ち", "実行済み", "却下", "実行できなかった"


def digest(kind: str, payload: dict) -> str:
    raw = json.dumps({"kind": kind, "payload": payload}, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@dataclass
class Proposal:
    id: str
    kind: str
    payload: dict
    origin: str  # "AI の案（glm-4.6v-flash）" か "決まり"
    title: str
    evidence: str = ""
    notes: list = field(default_factory=list)
    status: str = WAITING
    digest: str = ""
    decided_by: str = ""
    decided_at: str = ""
    result: str = ""

    @property
    def resource(self) -> str:
        return ACTIONS[self.kind][0]


class Audit:
    """操作の記録（1行1件の JSON）。書き足すだけで、書きかえない。"""

    def __init__(self, path: Path | None = None):
        self.path = path
        self.entries: list[dict] = []

    def write(self, at: str, actor: str, action: str, detail: dict) -> dict:
        e = {"at": at or datetime.now().astimezone().isoformat(timespec="seconds"),
             "actor": actor, "action": action, "detail": detail}
        self.entries.append(e)
        if self.path:
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(e, ensure_ascii=False, default=str) + "\n")
        return e


class Queue:
    def __init__(self, perms: Permissions, executor, audit: Audit):
        self.items: list[Proposal] = []
        self.perms, self.executor, self.audit = perms, executor, audit

    def add(self, kind: str, payload: dict, origin: str, title: str, evidence: str = "", notes=None) -> Proposal:
        if kind not in ACTIONS:
            raise ValueError(f"{kind} という種類の案は作れません")
        p = Proposal(id=f"p{len(self.items) + 1:03d}", kind=kind, payload=payload, origin=origin,
                     title=title, evidence=evidence, notes=list(notes or []))
        p.digest = digest(kind, payload)
        self.items.append(p)
        return p

    def get(self, pid: str) -> Proposal:
        for p in self.items:
            if p.id == pid:
                return p
        raise KeyError(pid)

    def visible_to(self, user: str) -> list[Proposal]:
        return [p for p in self.items if self.perms.can(user, p.resource, "見る")]

    def _decide(self, pid: str, user: str, at: str) -> Proposal:
        p = self.get(pid)
        if p.status != WAITING:
            raise ValueError(f"{pid} は、もう「{p.status}」です")
        self.perms.require(user, p.resource, "承認")
        if digest(p.kind, p.payload) != p.digest:
            raise ValueError(f"{pid} の中身が、並べたときから変わっています。実行しません")
        return p

    def approve(self, pid: str, user: str, at: str = "") -> Proposal:
        p = self._decide(pid, user, at)
        try:
            p.result = self.executor.run(p.kind, p.payload)
            p.status = DONE
        except ValueError as e:
            p.result, p.status = str(e), FAILED
        p.decided_by, p.decided_at = user, at
        self.audit.write(at=at, actor=user, action=f"承認して実行（{ACTIONS[p.kind][1]}）",
                         detail={"proposal": p.id, "digest": p.digest, "status": p.status, "result": p.result})
        return p

    def reject(self, pid: str, user: str, at: str = "") -> Proposal:
        p = self._decide(pid, user, at)
        p.status, p.decided_by, p.decided_at = REJECTED, user, at
        self.audit.write(at=at, actor=user, action="却下", detail={"proposal": p.id, "digest": p.digest})
        return p

    def to_list(self) -> list[dict]:
        return [dict(asdict(p), resource=p.resource, action_name=ACTIONS[p.kind][1]) for p in self.items]
