"""工作单落盘：``data_dir/missions/<id>/``

* ``mission.json``      整个工作单（卡片、汇报、预算）—— 每次变化整份原子重写（小，几十 KB）
* ``events.jsonl``      动态流水（谁在什么时候干了什么），只追加；页面按 seq 增量取
* ``cards/<cid>/``      这张卡的工作目录：执行者在这里干活，产出就落在这里

存在共享数据目录而不是 ``user_data_dir()``：调度在后台跑，没有请求上下文，按用户分目录会找不到；
归属靠 ``owner`` 字段，列表按它过滤（管理员看全部）。

并发：调度和路由都在同一个事件循环里，再加一把线程锁兜住同步路由（FastAPI 的 def 路由跑在线程池）。
"""
from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from typing import Any, Iterator, Optional

from app.services.bots.model import now

_LOCK = threading.RLock()
_ID = re.compile(r"^[a-z][0-9a-f]{10}$")
#: 动态流水最多留这么多条（再多就从头截掉一半）
EVENTS_CAP = 4000


def root() -> Path:
    from app.core.config import settings
    p = Path(settings.data_dir) / "missions"
    p.mkdir(parents=True, exist_ok=True)
    return p


def valid_id(mid: str) -> bool:
    return bool(_ID.match(mid or ""))


def mission_dir(mid: str) -> Path:
    if not valid_id(mid):
        raise ValueError("工作单编号不对")
    return root() / mid


def code_dir(mid: str) -> Path:
    """受管实例的 Git 副本可能带有链接，必须留在封存数据卷之外。"""
    local = mission_dir(mid)
    if os.getenv("IVYEA_OPS_MANAGED_ENV") != "1":
        return local
    from app.core.config import settings
    parent = Path.home() / ".ivyea-bot-worktrees"
    folder = parent / mid
    if (not parent.is_absolute() or (folder / "wt").resolve() != folder / "wt"
            or parent.is_relative_to(Path(settings.data_dir).resolve())):
        raise ValueError("代码副本目录不安全")
    parent.mkdir(mode=0o700, exist_ok=True)
    if parent.stat().st_uid != os.getuid() or parent.stat().st_mode & 0o077:
        raise ValueError("请使用专用账户的私有代码副本目录")
    return folder


def card_dir(mid: str, cid: str) -> Path:
    if not valid_id(cid):
        raise ValueError("任务卡编号不对")
    d = mission_dir(mid) / "cards" / cid
    d.mkdir(parents=True, exist_ok=True)
    return d


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def save(mission: dict[str, Any]) -> None:
    with _LOCK:
        mission["updated_at"] = now()
        _write_json(mission_dir(mission["id"]) / "mission.json", mission)


def load(mid: str) -> Optional[dict[str, Any]]:
    if not valid_id(mid):
        return None
    p = root() / mid / "mission.json"
    with _LOCK:
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None


def all_missions() -> Iterator[dict[str, Any]]:
    for d in sorted(root().iterdir(), key=lambda p: p.name):
        if d.is_dir() and valid_id(d.name):
            m = load(d.name)
            if m:
                yield m


def delete(mid: str) -> bool:
    import shutil
    d = mission_dir(mid)
    if not d.exists():
        return False
    with _LOCK:
        shutil.rmtree(d, ignore_errors=True)
    return True


# ── 动态流水 ─────────────────────────────────────────────────────────────────

_seq: dict[str, int] = {}


def _last_seq(mid: str) -> int:
    if mid in _seq:
        return _seq[mid]
    n = 0
    p = mission_dir(mid) / "events.jsonl"
    if p.exists():
        with p.open(encoding="utf-8") as f:
            for line in f:
                try:
                    n = max(n, int(json.loads(line).get("seq") or 0))
                except ValueError:
                    continue
    _seq[mid] = n
    return n


def append_event(mid: str, kind: str, text: str, *, card: str = "", **extra: Any) -> dict[str, Any]:
    with _LOCK:
        seq = _last_seq(mid) + 1
        _seq[mid] = seq
        ev = {"seq": seq, "ts": now(), "kind": kind, "text": str(text)[:2000], **({"card": card} if card else {}), **extra}
        p = mission_dir(mid) / "events.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps(ev, ensure_ascii=False) + "\n")
        if seq % 500 == 0:
            _trim(p)
    return ev


def _trim(p: Path) -> None:
    lines = p.read_text(encoding="utf-8").splitlines()
    if len(lines) > EVENTS_CAP:
        p.write_text("\n".join(lines[-EVENTS_CAP // 2:]) + "\n", encoding="utf-8")


def events(mid: str, after: int = 0, limit: int = 500, card: str = "") -> list[dict[str, Any]]:
    p = mission_dir(mid) / "events.jsonl"
    if not p.exists():
        return []
    out: list[dict[str, Any]] = []
    with _LOCK, p.open(encoding="utf-8") as f:
        for line in f:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("seq", 0) <= after or (card and ev.get("card") != card):
                continue
            out.append(ev)
    return out[-limit:]


def last_seq(mid: str) -> int:
    with _LOCK:
        return _last_seq(mid)


# ── 产出文件 ─────────────────────────────────────────────────────────────────

#: 执行时写给自己看的、不算产出的文件
_HIDDEN = re.compile(r"^(\.|__pycache__$|node_modules$)")


def list_outputs(mid: str, cid: str) -> list[dict[str, Any]]:
    """这张卡目录里的文件（相对路径）。最多 200 个，按修改时间倒序。"""
    from app.services import file_preview
    base = card_dir(mid, cid)
    out = []
    for p in base.rglob("*"):
        rel = p.relative_to(base)
        if any(_HIDDEN.match(part) for part in rel.parts) or not p.is_file():
            continue
        st = p.stat()
        out.append({"name": p.name, "rel": rel.as_posix(), "kind": file_preview.kind_of(p.name),
                    "size": st.st_size, "mtime": round(st.st_mtime, 3)})
    out.sort(key=lambda x: -x["mtime"])
    return out[:200]


def output_path(mid: str, cid: str, rel: str) -> Path:
    """产出文件的真实路径。**只认卡片目录里面的**：``..`` / 绝对路径 / 软链指出去的一律拒。"""
    base = card_dir(mid, cid).resolve()
    p = (base / rel).resolve()
    if base != p and base not in p.parents:
        raise ValueError("文件不在这张卡的目录里")
    if not p.is_file():
        raise FileNotFoundError(rel)
    return p
