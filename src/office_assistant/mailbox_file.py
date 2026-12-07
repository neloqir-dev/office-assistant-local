"""メールは手元の mbox ファイルから読む（メールサーバーや Gmail にはつながない）。"""

from __future__ import annotations

import mailbox
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email import policy
from email.parser import BytesParser
from email.utils import parsedate_to_datetime
from pathlib import Path

JST = timezone(timedelta(hours=9))
WEEKDAYS = "月火水木金土日"


@dataclass(frozen=True)
class Mail:
    id: str
    sender: str
    subject: str
    received: datetime
    body: str

    @property
    def date_text(self) -> str:
        d = self.received.astimezone(JST)
        return d.strftime("%Y-%m-%d") + f"（{WEEKDAYS[d.weekday()]}）" + d.strftime(" %H:%M")


def load_mbox(path: Path) -> list[Mail]:
    box = mailbox.mbox(str(path), factory=lambda f: BytesParser(policy=policy.default).parse(f), create=False)
    mails = []
    for msg in box:
        mid = str(msg["Message-ID"]).strip("<>").split("@")[0]
        body = msg.get_body(preferencelist=("plain",))
        mails.append(Mail(
            id=mid,
            sender=str(msg["From"]),
            subject=str(msg["Subject"]),
            received=parsedate_to_datetime(str(msg["Date"])),
            body=(body.get_content() if body else "").strip(),
        ))
    return mails
