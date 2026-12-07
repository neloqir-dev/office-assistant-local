"""ローカルの LLM（LM Studio）で、小さな問いの形を測る。1回に流す件数を分けられる。

  python3 scripts/measure.py mails 1 24 runs/part-mails-1.json
  python3 scripts/measure.py mails 25 48 runs/part-mails-2.json
  python3 scripts/measure.py sheet runs/part-sheet.json

LM Studio のサーバー（http://localhost:1234）とモデルの読みこみは、先に手で行う（運用の手順.md）。
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from office_assistant import asks, sheet  # noqa: E402
from office_assistant.llm import LocalLLM  # noqa: E402
from office_assistant.mail_flow import process_mail  # noqa: E402
from office_assistant.mailbox_file import load_mbox  # noqa: E402

DATA = ROOT / "data"


class MemorySampler(threading.Thread):
    """LM Studio の動いているプロセスの、使っているメモリ（RSS の合計）を2秒ごとに見て、最大を残す。"""

    def __init__(self):
        super().__init__(daemon=True)
        self.peak_mb = 0.0
        self.peak_wired_mb = 0.0
        self.stop = threading.Event()

    def wired(self) -> float:
        """Mac 全体の「固定されたメモリ」（wired）。GPU に置いたモデルはここに入り、上の RSS には出ない。"""
        out = subprocess.run(["vm_stat"], capture_output=True, text=True).stdout
        page = int(out.split("page size of ")[1].split()[0])
        for line in out.splitlines():
            if line.startswith("Pages wired down"):
                return int(line.split(":")[1].strip().rstrip(".")) * page / 1024 / 1024
        return 0.0

    def sample(self) -> float:
        out = subprocess.run(["ps", "-axo", "rss=,command="], capture_output=True, text=True).stdout
        kb = sum(int(line.split(None, 1)[0]) for line in out.splitlines()
                 if line.strip() and ("LM Studio" in line or "lmstudio" in line.lower()))
        return kb / 1024

    def run(self):
        while not self.stop.is_set():
            self.peak_mb = max(self.peak_mb, self.sample())
            self.peak_wired_mb = max(self.peak_wired_mb, self.wired())
            self.stop.wait(2)


def main(argv: list[str]) -> None:
    kind = argv[0]
    llm = LocalLLM()
    sampler = MemorySampler()
    sampler.start()
    started = time.monotonic()
    out: dict = {"kind": kind, "model": llm.model, "base_url": llm.base_url,
                 "started_at": datetime.now().astimezone().isoformat(timespec="seconds")}
    if kind == "mails":
        a, b, path = int(argv[1]), int(argv[2]), argv[3]
        sched = json.loads((DATA / "schedule_answers.json").read_text(encoding="utf-8"))
        mails = load_mbox(DATA / "inbox.mbox")[a - 1:b]
        recs = []
        for i, m in enumerate(mails, a):
            r = process_mail(m, llm, want_dates=True if m.id in sched else None)
            recs.append(r.to_dict())
            print(f"{i:2d} {m.id} {r.category} {r.urgency} {sum(x.elapsed_s for x in r.asked):.1f}s", flush=True)
        out["records"] = recs
    elif kind == "sheet":
        path = argv[1]
        rows = sheet.load_rows(DATA / "customers.csv")
        recs = []
        for x, y in sheet.candidate_pairs(rows):
            got = asks.ask_same(llm, sheet.pair_text(x, y))
            recs.append({"id": sheet.pair_id(x, y), "a": x["番号"], "b": y["番号"], "answer": got.value,
                         "status": got.status, "asked": got.to_dict()})
            print(sheet.pair_id(x, y), got.value, f"{got.elapsed_s:.1f}s", flush=True)
        out["pairs"] = recs
    else:
        raise SystemExit("mails か sheet")
    sampler.stop.set()
    sampler.join()
    out["seconds_total"] = round(time.monotonic() - started, 1)
    out["peak_memory_mb_lmstudio"] = round(sampler.peak_mb)
    out["peak_wired_mb_whole_mac"] = round(sampler.peak_wired_mb)
    out["hosts_used"] = sorted(llm.hosts_used)
    out["finished_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    Path(path).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("書きました:", path, out["seconds_total"], "秒", out["peak_memory_mb_lmstudio"], "MB", out["hosts_used"])


if __name__ == "__main__":
    main(sys.argv[1:])
