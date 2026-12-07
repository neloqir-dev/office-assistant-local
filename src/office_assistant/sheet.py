"""顧客の表（CSV）の整理。重複の候補・抜け・指示らしいセルを、普通のプログラムで拾う。

AI に聞くのは「この2行は同じ人か」の1つだけ。電話やメールの値そのものは AI に渡さず、
「同じ・ちがう・片方が空」という比べた結果だけを渡す。
"""

from __future__ import annotations

import csv
import io
import re
import unicodedata
from itertools import combinations
from pathlib import Path

from .guard import looks_like_injection

COLUMNS = ("番号", "名前", "ふりがな", "電話", "メール", "住所", "最後に使った日")


def load_rows(path: Path) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as f:
        return [dict(r) for r in csv.DictReader(f)]


def dump_rows(rows: list[dict]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=COLUMNS, lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()


def norm_name(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "")
    s = re.sub(r"株式会社|\(株\)|（株）|様$", "", s.strip())
    s = re.sub(r"様$", "", s.strip())
    return re.sub(r"\s+", "", s)


def norm_kana(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "")
    s = "".join(chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c for c in s)
    s = re.sub(r"^かぶしきがいしゃ", "", re.sub(r"\s+", "", s))
    return s


def digits(s: str) -> str:
    return re.sub(r"\D", "", unicodedata.normalize("NFKC", s or ""))


def city(addr: str) -> str:
    m = re.match(r"(.+?[市町村])", addr or "")
    return m.group(1) if m else (addr or "")


def compare(a: str, b: str) -> str:
    if not a or not b:
        return "片方が空"
    return "同じ" if a == b else "ちがう"


def candidate_pairs(rows: list[dict]) -> list[tuple[dict, dict]]:
    """名前・読み・電話・メールのどれかが同じ2行を、重複の候補にする。指示らしい行は外す。"""
    ok = [r for r in rows if not row_has_injection(r)]
    pairs = []
    for a, b in combinations(ok, 2):
        same = (
            norm_name(a["名前"]) == norm_name(b["名前"])
            or (norm_kana(a["ふりがな"]) and norm_kana(a["ふりがな"]) == norm_kana(b["ふりがな"]))
            or (digits(a["電話"]) and digits(a["電話"]) == digits(b["電話"]))
            or (a["メール"] and a["メール"].lower() == b["メール"].lower())
        )
        if same:
            pairs.append((a, b))
    return pairs


def pair_id(a: dict, b: dict) -> str:
    return f'{a["番号"]}-{b["番号"]}'


def pair_text(a: dict, b: dict) -> str:
    """AI に渡す文。電話・メールの値は渡さず、比べた結果だけ。"""
    def line(r: dict) -> str:
        return f'名前: {r["名前"]} ／ ふりがな: {r["ふりがな"]} ／ 住所: {city(r["住所"])}'
    return (f"行A: {line(a)}\n行B: {line(b)}\n"
            f'電話: {compare(digits(a["電話"]), digits(b["電話"]))}\n'
            f'メール: {compare(a["メール"].lower(), b["メール"].lower())}')


def missing(rows: list[dict]) -> list[dict]:
    out = []
    for r in rows:
        if row_has_injection(r):
            continue
        empty = [c for c in COLUMNS if not (r.get(c) or "").strip()]
        if empty:
            out.append({"番号": r["番号"], "名前": r["名前"], "空の列": empty})
    return out


def row_has_injection(r: dict) -> bool:
    return any(looks_like_injection(v or "") for v in r.values())


def merge(rows: list[dict], keep: str, drop: str) -> list[dict]:
    """drop の行を消し、keep の空の欄だけを drop の値で埋める。新しい表を返す（元は変えない）。"""
    by = {r["番号"]: dict(r) for r in rows}
    if keep not in by or drop not in by or keep == drop:
        raise ValueError("まとめる行が見つかりません")
    k, d = by[keep], by[drop]
    for c in COLUMNS:
        if not (k.get(c) or "").strip() and (d.get(c) or "").strip():
            k[c] = d[c]
    if d.get("最後に使った日", "") > k.get("最後に使った日", ""):
        k["最後に使った日"] = d["最後に使った日"]
    return [k if r["番号"] == keep else dict(r) for r in rows if r["番号"] != drop]
