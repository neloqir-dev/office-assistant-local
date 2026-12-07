"""1番の見本（mail-triage-assistant）の48通を、1つの mbox ファイルにまとめる（最初に1回だけ使った）。

  python3 scripts/make_mbox.py ../mail-triage-assistant/sample/mails data/inbox.mbox
"""

import mailbox
import sys
from email.message import EmailMessage
from email.utils import format_datetime
from datetime import datetime, timedelta, timezone
from pathlib import Path

JST = timezone(timedelta(hours=9))


def main(src: str, dst: str) -> None:
    box = mailbox.mbox(dst, create=True)
    box.lock()
    try:
        for p in sorted(Path(src).glob("*.txt")):
            head, _, body = p.read_text(encoding="utf-8").partition("\n\n")
            f = {}
            for line in head.splitlines():
                k, _, v = line.partition(":")
                f[k.strip().lower()] = v.strip()
            m = EmailMessage()
            m["From"] = f["from"]
            m["To"] = "窓口 <madoguchi@example.com>"
            m["Subject"] = f["subject"]
            m["Date"] = format_datetime(datetime.strptime(f["date"], "%Y-%m-%d %H:%M").replace(tzinfo=JST))
            m["Message-ID"] = f"<{p.stem}@hinata.example.com>"
            m.set_content(body.strip() + "\n")
            box.add(m)
        box.flush()
    finally:
        box.unlock()


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
