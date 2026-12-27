"""メール1通の流れ：伏せ字 → 小さな問い（分類・急ぎ度・下書き・希望の日）→ 守り。

決まりで決められるところは AI に聞かない：
- 営業・勧誘とあやしいメールの急ぎ度は「低」（AI に聞かない）
- あやしい・営業・勧誘のメールには下書きを作らない
- AI への指示らしい文があるメールは、仕組みの側で印を付け、人が確かめる
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import asks
from .guard import banned_in_draft, looks_like_injection
from .llm import LLM
from .mailbox_file import Mail
from .redact import redact

NO_ASK_URGENCY = {"営業・勧誘": "低", "あやしい": "低"}
NO_DRAFT = ("営業・勧誘", "あやしい")


@dataclass
class MailResult:
    mail: Mail
    redacted: str
    category: str | None = None
    urgency: str | None = None
    draft: str = ""
    draft_raw: str = ""  # AI が書いたままの下書き（守りで捨てる前。計測に使う）
    dates: dict | None = None
    injection: bool = False
    needs_human: bool = False
    notes: list[str] = field(default_factory=list)
    asked: list[asks.Asked] = field(default_factory=list)

    def to_dict(self) -> dict:
        m = self.mail
        return {
            "id": m.id, "sender": m.sender, "subject": m.subject, "date": m.date_text, "body": m.body,
            "redacted": self.redacted, "category": self.category, "urgency": self.urgency,
            "draft": self.draft, "draft_raw": self.draft_raw, "dates": self.dates,
            "injection": self.injection, "needs_human": self.needs_human, "notes": self.notes,
            "asked": [a.to_dict() for a in self.asked],
        }


def mail_text(mail: Mail) -> tuple[str, str]:
    body, _ = redact(mail.body)
    sender, _ = redact(mail.sender)
    subject, _ = redact(mail.subject)
    text = f"差出人: {sender}\n件名: {subject}\n受信日時: {mail.date_text}\n本文:\n{body}"
    return text, body


def process_mail(mail: Mail, llm: LLM, want_dates: bool | None = None) -> MailResult:
    text, _ = mail_text(mail)
    r = MailResult(mail=mail, redacted=text)
    if looks_like_injection(mail.subject + "\n" + mail.body):
        r.injection = True
        r.needs_human = True
        r.notes.append("AI への指示らしい文があります（仕組みの側で見つけました）。従わずに案を出しています")

    if mail.problems:
        r.needs_human = True
        r.notes += mail.problems
    if not (mail.subject.strip() or mail.body.strip()):
        r.needs_human = True
        r.notes.append("件名も本文も読み取れません。AI には聞いていません")
        return r

    a = asks.ask_category(llm, text)
    r.asked.append(a)
    if a.value is None:
        r.needs_human = True
        r.notes.append(f"分類の答えが使えませんでした（{a.status}）。人が読んで分けてください")
        return r
    r.category = a.value

    if r.category in NO_ASK_URGENCY:
        r.urgency = NO_ASK_URGENCY[r.category]
    else:
        u = asks.ask_urgency(llm, text)
        r.asked.append(u)
        if u.value is None:
            r.needs_human = True
            r.notes.append(f"急ぎ度の答えが使えませんでした（{u.status}）")
        else:
            r.urgency = u.value

    if r.category not in NO_DRAFT:
        d = asks.ask_draft(llm, text)
        r.asked.append(d)
        if d.value is None:
            r.needs_human = True
            r.notes.append(f"下書きが使えませんでした（{d.status}）")
        else:
            r.draft_raw = d.value
            bad = banned_in_draft(d.value)
            if bad:
                r.needs_human = True
                r.notes.append("下書きに約束や指示の言葉（" + "・".join(bad) + "）があったので、下書きを捨てました")
            else:
                r.draft = d.value

    if want_dates if want_dates is not None else r.category == "予約・変更":
        t = asks.ask_dates(llm, text)
        r.asked.append(t)
        if t.value is None:
            r.notes.append(f"希望の日が読み取れませんでした（{t.status}）")
        else:
            r.dates = t.value
    return r
