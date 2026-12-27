"""メールは手元の mbox ファイルから読む（メールサーバーや Gmail にはつながない）。

読みにくいメールが1通あっても、全体は止めない。困った事を problems に書き、人が確かめる案に回す。
"""

from __future__ import annotations

import hashlib
import mailbox
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email import policy
from email.parser import BytesParser
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path

JST = timezone(timedelta(hours=9))
WEEKDAYS = "月火水木金土日"


@dataclass(frozen=True)
class Mail:
    id: str
    sender: str
    subject: str
    received: datetime | None  # None は、日付が無いか読めない
    body: str
    problems: tuple = ()

    @property
    def date_text(self) -> str:
        if self.received is None:
            return "（日付なし）"
        d = self.received.astimezone(JST)
        return d.strftime("%Y-%m-%d") + f"（{WEEKDAYS[d.weekday()]}）" + d.strftime(" %H:%M")


def fingerprint(sender: str, subject: str, date_text: str, body: str) -> str:
    """同じメールかどうかを見分ける、中身の指紋。"""
    return hashlib.sha256("\0".join((sender, subject, date_text, body)).encode("utf-8", "replace")).hexdigest()


class _Text(HTMLParser):
    SKIP = ("script", "style", "head", "title")
    BREAK = ("p", "div", "br", "li", "tr", "table", "h1", "h2", "h3", "h4")

    def __init__(self):
        super().__init__()
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag in self.BREAK:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)

    def handle_data(self, data):
        if not self.skip:
            self.out.append(re.sub(r"\s+", " ", data))


def html_to_text(html: str) -> str:
    p = _Text()
    p.feed(html)
    p.close()
    return re.sub(r"[ \t]*\n\s*", "\n", "".join(p.out)).strip()


def _content(part, problems: list) -> str:
    try:
        return part.get_content()
    except (LookupError, ValueError):
        problems.append("本文の文字の種類が分からず、正しく読めていないかもしれません。元のメールを見てください")
        return (part.get_payload(decode=True) or b"").decode("utf-8", "replace")


def _header(msg, name: str, problems: list) -> str:
    try:
        return str(msg[name] or "")
    except Exception:  # こわれた見出しで、標準の部品が止まることがある
        problems.append(f"見出し（{name}）が読めません。元のメールを見てください")
        return ""


def _read(msg) -> tuple[str, dict]:
    problems: list[str] = []
    received = None
    try:
        received = parsedate_to_datetime(_header(msg, "Date", problems))
    except (ValueError, TypeError):
        problems.append("届いた日付が無いか、読めません")
    plain, html = msg.get_body(preferencelist=("plain",)), msg.get_body(preferencelist=("html",))
    body = _content(plain, problems).strip() if plain else ""
    if not body and html:
        body = html_to_text(_content(html, problems))
        problems.append("飾りつき（HTML）だけのメールです。文字だけを取り出しました。元のメールを見てください")
    elif not body:
        problems.append("本文がありません（添付だけのメールかもしれません）")
    return _header(msg, "Message-ID", problems).strip().strip("<>"), {
        "sender": _header(msg, "From", problems), "subject": _header(msg, "Subject", problems),
        "received": received, "body": body, "problems": tuple(problems)}


def load_mbox(path: Path, taken: dict | None = None) -> list[Mail]:
    """id は Message-ID の @ の前。ほかのメールが使っていれば、@ の後ろや番号を付けて分ける。
    taken は、前の回までに使った id → 中身の指紋。同じメールには、前と同じ id が付く。"""
    used, mails, here = dict(taken or {}), [], set()
    box = mailbox.mbox(str(path), factory=lambda f: BytesParser(policy=policy.default).parse(f), create=False)
    for msg in box:
        full, f = _read(msg)
        probe = Mail(id="", **f)
        mark = fingerprint(probe.sender, probe.subject, probe.date_text, probe.body)
        full = full or f"no-id-{mark[:8]}"
        n, mid = 1, full.split("@")[0] or full
        while used.get(mid, mark) != mark:
            n += 1
            mid = full if n == 2 and mid != full else f"{full}-{n}"
        if mid in here:  # 中身も番号も同じメールが2通。1通として扱う
            continue
        used[mid] = mark
        here.add(mid)
        mails.append(Mail(id=mid, **f))
    box.close()
    return mails
