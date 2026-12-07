"""デモのページが読む記録（docs/data/record.js）を作る。AI は呼ばない（runs/ の記録を使う）。

  python3 scripts/build_demo.py
"""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from office_assistant import assistant  # noqa: E402
from office_assistant.approvals import Audit  # noqa: E402
from office_assistant.executor import Executor  # noqa: E402

DATA = ROOT / "data"
RUN = ROOT / "runs" / "glm-4.6v-flash-small-asks.json"
AT = "2026-12-08T08:30:00+09:00"


def main() -> None:
    run = json.loads(RUN.read_text(encoding="utf-8"))
    score = run["score"]
    b = assistant.build(DATA, run["records"], run["pairs"], score["model"], at=AT, audit=Audit())
    q, state = b["queue"], b["state"]
    proposals = q.to_list()
    for p in proposals:
        trial = Executor(copy.deepcopy(state))
        try:
            p["preview_result"] = trial.run(p["kind"], p["payload"])
        except ValueError as e:
            p["preview_result"] = "実行できません：" + str(e)
    record = {
        "model": score["model"],
        "measured_on": score["measured_on"],
        "score": {k: v for k, v in score.items() if not k.endswith("detail") and k != "misses"},
        "perms": b["perms"].to_dict(),
        "proposals": proposals,
        "audit": b["audit"].entries,
        "sync_report": b["sync_report"],
        "calendar": [{"uid": e.uid, "start": e.start.isoformat(), "end": e.end.isoformat(), "summary": e.summary,
                      "status": e.status, "all_day": e.all_day} for e in state.calendar],
    }
    js = "// scripts/build_demo.py で作ったもの。手で直さない。\nwindow.OFFICE_RECORD = " + json.dumps(record, ensure_ascii=False, indent=1) + ";\n"
    (ROOT / "docs" / "data" / "record.js").write_text(js, encoding="utf-8")
    print("承認待ち", len(proposals), "件", {k: sum(p["kind"] == k for p in proposals) for k in sorted({p["kind"] for p in proposals})})


if __name__ == "__main__":
    main()
