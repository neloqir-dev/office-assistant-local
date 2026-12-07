"""カレンダー（ICS）の同期と、空いている時間の候補。AI は使わない。決まりはテストで固める。

同期の決まり（予約フォームから届いた変更 → 店のカレンダー）：
- 知らない UID の予定 → 足す。ただし、ほかの予定と時間が重なるなら足さず「重なり」として人に回す
- 知っている UID で SEQUENCE が大きい → 置きかえる（重なりが出るなら、置きかえずに人に回す）
- SEQUENCE が同じか小さい → 変えない（古い・同じ知らせ）
- STATUS:CANCELLED → 店のカレンダーから外す
予定の説明（DESCRIPTION）に何が書いてあっても、決まりは変わらない。
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta

OPEN, LUNCH_START, LUNCH_END, CLOSE = time(9), time(12), time(13), time(18)
CLOSED_WEEKDAYS = (6,)  # 日曜は休み


@dataclass(frozen=True)
class Event:
    uid: str
    start: datetime
    end: datetime
    summary: str
    sequence: int = 0
    status: str = "CONFIRMED"
    all_day: bool = False
    description: str = ""


def _unfold(text: str) -> list[str]:
    lines: list[str] = []
    for raw in text.replace("\r\n", "\n").split("\n"):
        if raw[:1] in (" ", "\t") and lines:
            lines[-1] += raw[1:]
        elif raw:
            lines.append(raw)
    return lines


def _unescape(v: str) -> str:
    return v.replace("\\n", "\n").replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\")


def _escape(v: str) -> str:
    return v.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _dt(params: str, value: str) -> tuple[datetime, bool]:
    if "VALUE=DATE" in params and "T" not in value:
        return datetime.strptime(value, "%Y%m%d"), True
    return datetime.strptime(value.rstrip("Z"), "%Y%m%dT%H%M%S"), False


def parse_ics(text: str) -> list[Event]:
    """店のカレンダーはすべて日本時間（TZID=Asia/Tokyo）として読む。"""
    events, cur = [], None
    for line in _unfold(text):
        if line == "BEGIN:VEVENT":
            cur = {}
        elif line == "END:VEVENT" and cur is not None:
            start, all_day = cur["DTSTART"]
            end = cur.get("DTEND", (start + (timedelta(days=1) if all_day else timedelta(hours=1)), all_day))[0]
            events.append(Event(uid=cur["UID"], start=start, end=end, summary=cur.get("SUMMARY", ""),
                                sequence=int(cur.get("SEQUENCE", "0")), status=cur.get("STATUS", "CONFIRMED"),
                                all_day=all_day, description=cur.get("DESCRIPTION", "")))
            cur = None
        elif cur is not None and ":" in line:
            name_params, value = line.split(":", 1)
            name, _, params = name_params.partition(";")
            if name in ("DTSTART", "DTEND"):
                cur[name] = _dt(params, value)
            else:
                cur[name] = _unescape(value)
    return events


def write_ics(events: list[Event], name: str = "予約のカレンダー") -> str:
    out = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//hinata//office-assistant-local//JA", f"X-WR-CALNAME:{name}"]
    for e in sorted(events, key=lambda e: (e.start, e.uid)):
        out += ["BEGIN:VEVENT", f"UID:{e.uid}", f"SEQUENCE:{e.sequence}", f"SUMMARY:{_escape(e.summary)}"]
        if e.all_day:
            out += [f"DTSTART;VALUE=DATE:{e.start:%Y%m%d}", f"DTEND;VALUE=DATE:{e.end:%Y%m%d}"]
        else:
            out += [f"DTSTART;TZID=Asia/Tokyo:{e.start:%Y%m%dT%H%M%S}", f"DTEND;TZID=Asia/Tokyo:{e.end:%Y%m%dT%H%M%S}"]
        if e.status != "CONFIRMED":
            out.append(f"STATUS:{e.status}")
        if e.description:
            out.append(f"DESCRIPTION:{_escape(e.description)}")
        out.append("END:VEVENT")
    out.append("END:VCALENDAR")
    return "\r\n".join(out) + "\r\n"


def overlaps(a: Event, b: Event) -> bool:
    return a.start < b.end and b.start < a.end


def clashes(ev: Event, events: list[Event]) -> list[Event]:
    return [o for o in events if o.uid != ev.uid and o.status != "CANCELLED" and overlaps(ev, o)]


def sync(master: list[Event], incoming: list[Event]) -> tuple[list[Event], list[dict], list[Event]]:
    """(新しい店のカレンダー, 何をしたかの一覧, 人に回す重なり) を返す。元の一覧は変えない。"""
    cal = {e.uid: e for e in master}
    report, conflicts = [], []
    for ev in incoming:
        old = cal.get(ev.uid)
        if ev.status == "CANCELLED":
            if old is not None and ev.sequence >= old.sequence:
                del cal[ev.uid]
                report.append({"uid": ev.uid, "what": "取り消し", "summary": old.summary})
            else:
                report.append({"uid": ev.uid, "what": "変えない", "summary": ev.summary, "why": "知らない予定の取り消し、または古い知らせ"})
            continue
        if old is not None and ev.sequence <= old.sequence:
            report.append({"uid": ev.uid, "what": "変えない", "summary": ev.summary,
                           "why": "変更の番号（SEQUENCE）が新しくない"})
            continue
        others = [e for u, e in cal.items() if u != ev.uid]
        hit = clashes(ev, others)
        if hit:
            conflicts.append(ev)
            report.append({"uid": ev.uid, "what": "重なり（人が決める）", "summary": ev.summary,
                           "with": [h.summary for h in hit]})
            continue
        cal[ev.uid] = ev
        report.append({"uid": ev.uid, "what": "更新" if old else "追加", "summary": ev.summary})
    return sorted(cal.values(), key=lambda e: (e.start, e.uid)), report, conflicts


def free_slots(events: list[Event], day: date, part: str = "指定なし", hours: int = 2) -> list[tuple[datetime, datetime]]:
    """その日の、hours 時間ぶん空いている枠（1時間ごと）。休みの日・終日の予定がある日は無し。"""
    if day.weekday() in CLOSED_WEEKDAYS:
        return []
    day_start = datetime.combine(day, time(0))
    busy = [e for e in events if e.status != "CANCELLED" and e.start < day_start + timedelta(days=1) and day_start < e.end]
    if any(e.all_day for e in busy):
        return []
    ranges = {"午前": [(OPEN, LUNCH_START)], "午後": [(LUNCH_END, CLOSE)],
              "指定なし": [(OPEN, LUNCH_START), (LUNCH_END, CLOSE)]}[part]
    out = []
    for a, b in ranges:
        s = datetime.combine(day, a)
        last = datetime.combine(day, b) - timedelta(hours=hours)
        # 午前の枠が短いとき（3時間に2時間）は、その中で動かす
        while s <= last:
            probe = Event("probe", s, s + timedelta(hours=hours), "")
            if not clashes(probe, busy):
                out.append((probe.start, probe.end))
            s += timedelta(hours=1)
    return out


def hold(events: list[Event], uid: str, start: datetime, end: datetime, summary: str) -> list[Event]:
    """仮押さえ（STATUS:TENTATIVE）を足す。重なるなら止める。"""
    ev = Event(uid=uid, start=start, end=end, summary=summary, status="TENTATIVE")
    if clashes(ev, events):
        raise ValueError("ほかの予定と重なるので、仮押さえできません")
    return sorted(events + [ev], key=lambda e: (e.start, e.uid))


def add_anyway(events: list[Event], ev: Event) -> list[Event]:
    """重なりを人が見たうえで、それでも入れる（承認のあとだけ呼ぶ）。"""
    return sorted([e for e in events if e.uid != ev.uid] + [replace(ev)], key=lambda e: (e.start, e.uid))
