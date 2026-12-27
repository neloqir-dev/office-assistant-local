"""画面のための口（FastAPI）。この PC の中（127.0.0.1）だけで動かす。

  .venv/bin/python -m office_assistant.web            → http://127.0.0.1:8765/

- 中身は CLI と同じ state/ のファイル（承認待ち・実行の結果・権限の表・操作の記録）を読み書きする
- AI は呼ばない。案を並べるのは CLI の propose（ローカル LLM か、測った記録から）
- だれが操作しているかは、画面で選んだ人（X-User）をそのまま使う。**ログインは無い**（見本のため。README）
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import __main__ as cli
from .approvals import Audit, Proposal
from .files import locked
from .permissions import LEVELS, PermissionDenied, Permissions

DOCS = cli.ROOT / "docs"
RUN = cli.ROOT / "runs" / "glm-4.6v-flash-small-asks.json"
STATIC = {"style.css": "text/css", "app.js": "text/javascript"}

app = FastAPI(title="社内だけで動く事務アシスタント（見本）", docs_url=None, redoc_url=None, openapi_url=None)
# この PC の名前で呼ばれた時だけ答える（悪いサイトが名前をすりかえて、ブラウザごしに中身を読むのを防ぐ）
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])


def ensure_queue() -> None:
    """承認待ちがまだ無ければ、測った記録から並べる（AI は呼ばない）。"""
    with locked(cli.STATE):
        if not (cli.STATE / "queue.json").exists():
            cli.cmd_propose(type("A", (), {"record": str(RUN)})())


def who(x_user: str | None, perms: Permissions) -> str:
    if not x_user or x_user not in perms.users:
        raise HTTPException(401, "操作する人を選んでください")
    return x_user


def proposal_json(p: Proposal) -> dict:
    from .approvals import ACTIONS
    return {"id": p.id, "kind": p.kind, "resource": p.resource, "action_name": ACTIONS[p.kind][1], "origin": p.origin,
            "title": p.title, "evidence": p.evidence, "notes": p.notes, "status": p.status, "result": p.result,
            "decided_by": p.decided_by, "decided_at": p.decided_at}


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(DOCS / "index.html", media_type="text/html")


@app.get("/{name}", include_in_schema=False)
def static(name: str):
    if name not in STATIC:
        raise HTTPException(404)
    return FileResponse(DOCS / name, media_type=STATIC[name])


@app.get("/data/record.js", include_in_schema=False)
def no_record():
    # 同じ画面を「API につなぐ」形で動かすため、記録の再生は読ませない
    return PlainTextResponse("// API につないで動かしています（記録の再生は使いません）\n", media_type="text/javascript")


@app.get("/api/info")
def info():
    ensure_queue()
    with locked(cli.STATE):
        perms = Permissions.load(cli.perms_path())
    score = json.loads(RUN.read_text(encoding="utf-8"))["score"] if RUN.exists() else None
    return {"users": perms.users, "resources": perms.resources, "grants": perms.grants, "levels": list(LEVELS),
            "score": {k: v for k, v in score.items() if not k.endswith("detail") and k != "misses"} if score else None,
            "model": score["model"] if score else "", "measured_on": score["measured_on"] if score else ""}


@app.get("/api/proposals")
def proposals(x_user: str | None = Header(default=None)):
    ensure_queue()
    with locked(cli.STATE):
        q, _ = cli.open_queue()
    user = who(x_user, q.perms)
    return [proposal_json(p) for p in q.visible_to(user)]


def decide(pid: str, x_user: str | None, approve: bool):
    ensure_queue()
    with locked(cli.STATE):  # 読んでから書き終わるまで、ほかの承認を待たせる
        q, state = cli.open_queue()
        user = who(x_user, q.perms)
        try:
            p = (q.approve if approve else q.reject)(pid, user, at=cli.now())
        except KeyError:
            raise HTTPException(404, "その案はありません")
        except PermissionDenied as e:
            raise HTTPException(403, str(e))
        except ValueError as e:
            raise HTTPException(409, str(e))
        cli.save_queue(q, state)
    return proposal_json(p)


@app.post("/api/proposals/{pid}/approve")
def approve(pid: str, x_user: str | None = Header(default=None)):
    return decide(pid, x_user, True)


@app.post("/api/proposals/{pid}/reject")
def reject(pid: str, x_user: str | None = Header(default=None)):
    return decide(pid, x_user, False)


@app.get("/api/audit")
def audit(x_user: str | None = Header(default=None)):
    """管理者はすべて。ほかの人は、自分の操作と同期の記録だけ。"""
    with locked(cli.STATE):
        perms = Permissions.load(cli.perms_path())
        user = who(x_user, perms)
        path = cli.STATE / "audit.jsonl"
        rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()] if path.exists() else []
    if not perms.users[user].get("admin"):
        rows = [r for r in rows if r["actor"] in (user, "同期のプログラム")]
    return list(reversed(rows))


class Grant(BaseModel):
    user: str
    resource: str
    level: str | None = None


@app.post("/api/permissions")
def grant(g: Grant, x_user: str | None = Header(default=None)):
    with locked(cli.STATE):
        perms = Permissions.load(cli.perms_path())
        by = who(x_user, perms)
        try:
            perms.grant(by, g.user, g.resource, g.level, audit=Audit(cli.STATE / "audit.jsonl"), at=cli.now())
        except PermissionDenied as e:
            raise HTTPException(403, str(e))
        except ValueError as e:
            raise HTTPException(422, str(e))
        cli.save_perms(perms)
    return {"grants": perms.grants}


@app.exception_handler(HTTPException)
def http_error(_, e: HTTPException):
    return JSONResponse({"error": e.detail}, status_code=e.status_code)


def main() -> None:
    import uvicorn
    port = int(os.environ.get("OFFICE_PORT", "8765"))
    # この PC の中だけで受ける。0.0.0.0 などにはしない（同じネットワークのほかの PC から開けないように）
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()
