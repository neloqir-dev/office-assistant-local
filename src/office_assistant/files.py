"""state/ のファイルを安全に読み書きする小さな道具。

- locked()：読む → 変える → 書く、のあいだ、ほかの操作（画面の同時の押し・別のコマンド）を待たせる
- write_atomic()：別の名前で書き終えてから置きかえる（とちゅうで読まれても、こわれた中身を見せない）
"""

from __future__ import annotations

import os
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path

try:
    import fcntl
except ImportError:  # Windows。同じプログラムの中の同時の操作だけを守る（別のコマンドとの同時は守れない）
    fcntl = None

_LOCK = threading.RLock()
_depth = 0


@contextmanager
def locked(folder: Path):
    global _depth
    with _LOCK:
        f = None
        if _depth == 0 and fcntl is not None:
            Path(folder).mkdir(parents=True, exist_ok=True)
            f = open(Path(folder) / ".lock", "a")
            fcntl.flock(f, fcntl.LOCK_EX)
        _depth += 1
        try:
            yield
        finally:
            _depth -= 1
            if f is not None:
                f.close()  # 閉じると錠も外れる


def write_atomic(path: Path, text: str, newline: str | None = None) -> None:
    path = Path(path)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".")
    try:
        with open(fd, "w", encoding="utf-8", newline=newline) as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
