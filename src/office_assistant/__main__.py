"""コマンド（社内の PC で使う）。状態は state/ のファイルに残る。

  python3 -m office_assistant propose [--record runs/glm-4.6v-flash-small-asks.json]
      メールと表を AI（ローカル）に読ませ、案を承認待ちに並べる。--record を付けると、測った記録から並べる（AI を呼ばない）。
      2回目からは、前の結果（state/files/ のカレンダーと表）に続けて、新しい案だけを足す
  python3 -m office_assistant list --user ogawa
  python3 -m office_assistant approve p001 --user ogawa
  python3 -m office_assistant reject p002 --user ogawa
  python3 -m office_assistant grant --by sasaki --user ogawa --resource sheet:customers --level 承認   （--level なしで外す）
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, datetime
from pathlib import Path

from . import asks, assistant, sheet
from .approvals import Audit, Proposal, Queue
from .executor import Executor, State
from .files import locked, write_atomic
from .mail_flow import process_mail
from .mailbox_file import fingerprint, load_mbox
from .permissions import PermissionDenied, Permissions

ROOT = Path(__file__).resolve().parent.parent.parent
DATA = ROOT / "data"
STATE = Path(os.environ.get("OFFICE_STATE") or ROOT / "state")


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def perms_path() -> Path:
    p = STATE / "permissions.json"
    if not p.exists():
        STATE.mkdir(parents=True, exist_ok=True)
        write_atomic(p, (DATA / "permissions.json").read_text(encoding="utf-8"))
    return p


def save_perms(perms: Permissions) -> None:
    d = json.loads(perms_path().read_text(encoding="utf-8"))
    d["grants"] = perms.grants
    write_atomic(perms_path(), json.dumps(d, ensure_ascii=False, indent=2))


def open_queue() -> tuple[Queue, State]:
    perms = Permissions.load(perms_path())
    state = State.load(STATE / "files")
    q = Queue(perms, Executor(state), Audit(STATE / "audit.jsonl"))
    q.items = [Proposal(**p) for p in json.loads((STATE / "queue.json").read_text(encoding="utf-8"))]
    return q, state


def save_queue(q: Queue, state: State) -> None:
    keep = {"id", "kind", "payload", "origin", "title", "evidence", "notes", "status", "digest",
            "decided_by", "decided_at", "result"}
    # 結果のファイルが全部書けてから、承認待ちを書く（queue.json があれば、files/ もそろっている）
    state.save(STATE / "files")
    write_atomic(STATE / "queue.json", json.dumps([{k: v for k, v in p.items() if k in keep} for p in q.to_list()],
                                                  ensure_ascii=False, indent=1))


def cmd_propose(a) -> None:
    """案を並べる。2回目からは、前に承認した結果（カレンダー・表）の続きから始め、まだ見ていないメールの案だけを足す。"""
    with locked(STATE):
        before = open_queue()[1] if (STATE / "queue.json").exists() else None
        perms_path()
    today = None
    if a.record:
        run = json.loads(Path(a.record).read_text(encoding="utf-8"))
        mails, pairs, model = run["records"], run["pairs"], run["score"]["model"]
    else:
        from .llm import LocalLLM
        llm = LocalLLM()
        seen = before.seen if before else {}
        mails = [process_mail(m, llm).to_dict() for m in load_mbox(DATA / "inbox.mbox", seen) if m.id not in seen]
        rows = before.customers if before else sheet.load_rows(DATA / "customers.csv")
        pairs = []
        for x, y in sheet.candidate_pairs(rows):
            got = asks.ask_same(llm, sheet.pair_text(x, y))
            pairs.append({"id": sheet.pair_id(x, y), "a": x["番号"], "b": y["番号"], "answer": got.value, "status": got.status})
        model = llm.model
        today = date.today()
    with locked(STATE):
        q, state = open_queue() if (STATE / "queue.json").exists() else (None, None)
        had = len(q.items) if q else 0
        b = assistant.build(DATA, mails, pairs, model, at=now(), perms=Permissions.load(perms_path()),
                            audit=Audit(STATE / "audit.jsonl"), queue=q, state=state, today=today)
        for m in mails:
            if any(x["status"] == "つながらない" for x in m["asked"]):
                continue  # AI につながらなかったメールは、次の回にもう一度聞く
            b["state"].seen.setdefault(m["id"], fingerprint(m["sender"], m["subject"], m["date"], m["body"]))
        save_queue(b["queue"], b["state"])
    print(f'承認待ちに {len(b["queue"].items) - had} 件を並べました（state/queue.json）')


def cmd_list(a) -> None:
    with locked(STATE):
        q, _ = open_queue()
    for p in q.visible_to(a.user):
        if a.all or p.status == "承認待ち":
            print(f"{p.id}  [{p.status}] {p.origin} ─ {p.title}")


def cmd_decide(a, approve: bool) -> None:
    with locked(STATE):
        q, state = open_queue()
        p = (q.approve if approve else q.reject)(a.id, a.user, at=now())
        save_queue(q, state)
    print(f"{p.id}：{p.status}。{p.result}")


def cmd_grant(a) -> None:
    with locked(STATE):
        perms = Permissions.load(perms_path())
        perms.grant(a.by, a.user, a.resource, a.level, audit=Audit(STATE / "audit.jsonl"), at=now())
        save_perms(perms)
    print("権限の表を変えました（state/permissions.json・記録は state/audit.jsonl）")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="office_assistant")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("propose"); p.add_argument("--record")
    p = sub.add_parser("list"); p.add_argument("--user", required=True); p.add_argument("--all", action="store_true")
    for name in ("approve", "reject"):
        p = sub.add_parser(name); p.add_argument("id"); p.add_argument("--user", required=True)
    p = sub.add_parser("grant")
    for k in ("by", "user", "resource"):
        p.add_argument(f"--{k}", required=True)
    p.add_argument("--level", choices=["見る", "承認"])
    a = ap.parse_args(argv)
    try:
        {"propose": cmd_propose, "list": cmd_list, "approve": lambda a: cmd_decide(a, True),
         "reject": lambda a: cmd_decide(a, False), "grant": cmd_grant}[a.cmd](a)
    except (PermissionDenied, ValueError, KeyError) as e:
        sys.exit(f"止めました：{e}")


if __name__ == "__main__":
    main()
