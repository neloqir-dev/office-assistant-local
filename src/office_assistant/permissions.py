"""だれが、どの箱・表・カレンダーを見られるか（見る）、案を実行してよいか（承認）。AI は使わない。

表を変えられるのは管理者だけ。変えたら操作の記録に残す。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

LEVELS = ("見る", "承認")  # 承認できる人は、見ることもできる


class PermissionDenied(PermissionError):
    pass


@dataclass
class Permissions:
    users: dict
    resources: dict
    grants: list = field(default_factory=list)

    @classmethod
    def load(cls, path: Path) -> "Permissions":
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(users=d["users"], resources=d["resources"], grants=[dict(g) for g in d["grants"]])

    def to_dict(self) -> dict:
        return {"users": self.users, "resources": self.resources, "grants": self.grants}

    def level(self, user: str, resource: str) -> str | None:
        found = [g["level"] for g in self.grants if g["user"] == user and g["resource"] == resource]
        return max(found, key=LEVELS.index) if found else None

    def can(self, user: str, resource: str, level: str) -> bool:
        have = self.level(user, resource)
        return have is not None and LEVELS.index(have) >= LEVELS.index(level)

    def require(self, user: str, resource: str, level: str) -> None:
        if user not in self.users:
            raise PermissionDenied(f"{user} という人は登録されていません")
        if not self.can(user, resource, level):
            raise PermissionDenied(f"{self.users[user]['name']} は {self.resources.get(resource, resource)} を「{level}」できません")

    def grant(self, by: str, user: str, resource: str, level: str | None, audit=None, at: str = "") -> None:
        """level=None で外す。by が管理者でなければ止める。"""
        if not self.users.get(by, {}).get("admin"):
            raise PermissionDenied("権限の表を変えられるのは管理者だけです")
        if user not in self.users or resource not in self.resources or (level is not None and level not in LEVELS):
            raise ValueError("人・場所・段階のどれかが表にありません")
        before = self.level(user, resource)
        self.grants = [g for g in self.grants if not (g["user"] == user and g["resource"] == resource)]
        if level:
            self.grants.append({"user": user, "resource": resource, "level": level})
        if audit is not None:
            audit.write(at=at, actor=by, action="権限を変えた",
                        detail={"user": user, "resource": resource, "before": before, "after": level})
