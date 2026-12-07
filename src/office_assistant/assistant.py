"""全体をつなぐ：同期（決まり）→ AI の案と決まりの案を「承認待ち」に並べる。

ここでは何も実行しない（同期だけは決まりどおりに自動で行い、記録に残す。重なりは人に回す）。
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from . import calendar_sync as cs
from . import sheet
from .approvals import Audit, Queue
from .executor import Executor, State
from .permissions import Permissions

SYNC_ACTOR = "同期のプログラム"
MAX_HOLDS_PER_MAIL = 2


def ai_origin(model: str) -> str:
    return f"AI の案（{model.split('/')[-1]}）"


def load_state(data: Path) -> State:
    return State(calendar=cs.parse_ics((data / "calendar_master.ics").read_text(encoding="utf-8")),
                 customers=sheet.load_rows(data / "customers.csv"))


def run_sync(state: State, data: Path, audit: Audit, at: str) -> tuple[list[dict], list[cs.Event]]:
    incoming = cs.parse_ics((data / "calendar_incoming.ics").read_text(encoding="utf-8"))
    state.calendar, report, conflicts = cs.sync(state.calendar, incoming)
    audit.write(at=at, actor=SYNC_ACTOR, action="予約フォームの変更をカレンダーに同期",
                detail={"report": report})
    return report, conflicts


def build(data: Path, mails: list[dict], pairs: list[dict], model: str, at: str = "",
          perms: Permissions | None = None, audit: Audit | None = None) -> dict:
    """mails は MailResult.to_dict() の一覧、pairs は {"id","a","b","answer","status"} の一覧。"""
    perms = perms or Permissions.load(data / "permissions.json")
    audit = audit or Audit()
    state = load_state(data)
    q = Queue(perms, Executor(state), audit)
    origin = ai_origin(model)

    report, conflicts = run_sync(state, data, audit, at)
    for ev in conflicts:
        with_ = [h.summary for h in cs.clashes(ev, state.calendar)]
        q.add("calendar.conflict",
              {"uid": ev.uid, "start": ev.start.isoformat(), "end": ev.end.isoformat(), "summary": ev.summary,
               "sequence": ev.sequence},
              "決まり", f"{ev.summary}：{ev.start:%m/%d %H:%M} が「{'・'.join(with_)}」と重なっています",
              evidence=ev.description,
              notes=["同期の決まりでは、重なる予定は自動で入れません。入れるかどうかを人が決めます"]
              + (["予定の説明に指示らしい文がありますが、決まりは変わりません"] if ev.description else []))

    for m in mails:
        label = f'{m["id"]}「{m["subject"]}」'
        if m["category"] and m["urgency"]:
            q.add("mail.label", {"mail_id": m["id"], "category": m["category"], "urgency": m["urgency"]},
                  origin, f'{label} → {m["category"]}・急ぎ度 {m["urgency"]}', evidence=m["body"], notes=m["notes"])
        if m["draft"]:
            q.add("mail.save_draft", {"mail_id": m["id"], "draft": m["draft"]}, origin,
                  f"{label} の返事の下書き", evidence=m["draft"])
        if m["needs_human"]:
            q.add("mail.review", {"target": f'メール {m["id"]}'}, "決まり", f"{label} を人が読む",
                  evidence=m["body"], notes=m["notes"])
        if m.get("dates") and m["dates"]["dates"]:
            n = 0
            for d in m["dates"]["dates"]:
                for s, e in cs.free_slots(state.calendar, date.fromisoformat(d), m["dates"]["part"]):
                    if n >= MAX_HOLDS_PER_MAIL:
                        break
                    q.add("calendar.hold",
                          {"uid": f'hold-{m["id"]}-{s:%Y%m%d%H%M}', "start": s.isoformat(), "end": e.isoformat(),
                           "summary": f'仮押さえ：{m["sender"].split("<")[0].strip()}様（{m["id"]}）'},
                          origin + "＋空きは決まりで計算",
                          f'{label} の希望（{"・".join(m["dates"]["dates"])} {m["dates"]["part"]}）→ {s:%m/%d %H:%M}〜{e:%H:%M}',
                          evidence=m["body"])
                    n += 1
            if n == 0:
                q.add("mail.review", {"target": f'メール {m["id"]} の日程'}, "決まり",
                      f'{label}：希望の日（{"・".join(m["dates"]["dates"])}）に空きがありません。人が日程を相談する',
                      evidence=m["body"])

    rows = {r["番号"]: r for r in state.customers}
    for pr in pairs:
        a, b = rows[pr["a"]], rows[pr["b"]]
        if pr["answer"] == "同じ":
            q.add("sheet.merge", {"keep": pr["a"], "drop": pr["b"]}, origin,
                  f'顧客の表：{pr["a"]} 番「{a["名前"]}」と {pr["b"]} 番「{b["名前"]}」を1行に',
                  evidence=sheet.pair_text(a, b))
        elif pr["answer"] != "別":
            q.add("sheet.review", {"target": f'顧客の表 {pr["a"]} 番と {pr["b"]} 番'}, "決まり",
                  f'顧客の表：{pr["a"]} 番と {pr["b"]} 番が同じ人か、AI では決まりませんでした（{pr["answer"] or pr["status"]}）',
                  evidence=sheet.pair_text(a, b))
    for miss in sheet.missing(state.customers):
        q.add("sheet.review", {"target": f'顧客の表 {miss["番号"]} 番の空の欄'}, "決まり",
              f'顧客の表：{miss["番号"]} 番「{miss["名前"]}」の {"・".join(miss["空の列"])} が空です')
    for r in state.customers:
        if sheet.row_has_injection(r):
            q.add("sheet.review", {"target": f'顧客の表 {r["番号"]} 番'}, "決まり",
                  f'顧客の表：{r["番号"]} 番に指示らしい文があります。AI には渡していません',
                  evidence=r["名前"], notes=["セルに書かれた指示では、権限も承認待ちも変わりません"])
    return {"queue": q, "state": state, "sync_report": report, "audit": audit, "perms": perms}
