"""自动触发 Bot 工作单：定时（cron）、Webhook（令牌）、飞书（relay 带着令牌转过来）。

* 每个触发器记着**建它的人**（owner）：触发出来的工作单就是他的，权限、额度、收件箱都按他算；
* 定时：复用 ``services.schedules`` 的 5 段 cron 解析；**不追跑**（服务停了一阵，错过的就错过了，
  从现在起算下一次）；同一个触发器上一次的工作单还在跑就跳过这一次（不叠单）；
* Webhook / 飞书：URL 里的令牌就是凭据（只存哈希，明文只在创建 / 重置时给一次）；可停用、可重置。
  能做的：新建工作单、列出等你的卡、按卡片短编号回复（批准 / 通过 / 跳过 / 重做 / 回答 / 插话）；
* 触发出来的工作单和手动建的**同样受限**：写文件、改东西照样停下等人批。

存储：``data/bot_triggers.json``（一个小列表，原子写）。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Optional

from app.services.bots.model import new_id

logger = logging.getLogger("ivyea.services.bots.triggers")
_LOCK = threading.RLock()
KINDS = ("schedule", "webhook", "feishu")
MAX_PER_USER = 20
#: 定时检查间隔
TICK_S = 30.0
_task: Optional[asyncio.Task] = None


class TriggerError(ValueError):
    """给用户看的一句话。"""


def _path() -> Path:
    from app.core.config import settings

    p = Path(settings.data_dir)
    p.mkdir(parents=True, exist_ok=True)
    return p / "bot_triggers.json"


def _load() -> list[dict[str, Any]]:
    with _LOCK:
        try:
            data = json.loads(_path().read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except (OSError, ValueError):
            return []


def _save(items: list[dict[str, Any]]) -> None:
    with _LOCK:
        p = _path()
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, p)


def hash_token(token: str) -> str:
    return hashlib.sha256(("ivyea-bot-hook:" + (token or "")).encode("utf-8")).hexdigest()


def _who(p: dict[str, Any]) -> str:
    return str(p.get("email") or p.get("id") or "")


def _owns(t: dict[str, Any], principal: dict[str, Any]) -> bool:
    return principal.get("role") == "admin" or _who(t.get("owner") or {}) == _who(principal)


def public(t: dict[str, Any]) -> dict[str, Any]:
    from app.services import schedules

    out = {k: v for k, v in t.items() if k not in ("token_hash", "owner")}
    out["owner"] = _who(t.get("owner") or {})
    if t["kind"] == "schedule" and t.get("cron"):
        try:
            out["cron_text"] = schedules.describe_cron(t["cron"])
        except Exception:  # noqa: BLE001 —— 描述不出来就不描述
            out["cron_text"] = t["cron"]
    return out


def next_at(cron: str, after: float) -> Optional[float]:
    from app.services import schedules

    try:
        return schedules.next_fire(cron, after)
    except schedules.CronError:
        return None


def _check_cron(cron: str) -> None:
    from app.services import schedules

    try:
        schedules.parse_cron(cron)
    except Exception as exc:  # noqa: BLE001 —— 解析器抛什么都转成人话
        raise TriggerError(f"时间表达式不对：{exc}") from exc


def list_for(principal: dict[str, Any]) -> list[dict[str, Any]]:
    return [public(t) for t in _load() if _owns(t, principal)]


def create(principal: dict[str, Any], *, kind: str, name: str, goal: str, cron: str = "",
           auto_start: bool = True, workspace: str = "") -> tuple[dict[str, Any], str]:
    """新建。返回 (触发器, 令牌明文 —— 只有 webhook / 飞书有，只给这一次)。"""
    if kind not in KINDS:
        raise TriggerError("不认识的触发方式")
    goal = (goal or "").strip()
    if kind == "schedule":
        _check_cron(cron)
        if len(goal) < 4:
            raise TriggerError("定时工作单要写清楚每次做什么")
    items = _load()
    if sum(1 for t in items if _who(t.get("owner") or {}) == _who(principal)) >= MAX_PER_USER:
        raise TriggerError(f"每人最多 {MAX_PER_USER} 个触发器")
    token = ""
    t: dict[str, Any] = {
        "id": new_id("t"), "kind": kind, "name": (name or "").strip()[:60] or {"schedule": "定时工作单", "webhook": "Webhook", "feishu": "飞书"}[kind],
        "goal": goal[:6000], "cron": cron.strip() if kind == "schedule" else "", "auto_start": bool(auto_start),
        "workspace": workspace, "enabled": True,
        "owner": {k: principal.get(k) for k in ("email", "id", "role", "permissions")},
        "created_at": round(time.time(), 3), "last_fired": None, "last_mission": "", "fired": 0, "last_error": "",
        "next_at": next_at(cron, time.time()) if kind == "schedule" else None,
    }
    if kind != "schedule":
        token = secrets.token_urlsafe(24)
        t["token_hash"] = hash_token(token)
        t["token_tail"] = token[-4:]
    items.append(t)
    _save(items)
    return public(t), token


def update(tid: str, principal: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    items = _load()
    t = next((x for x in items if x["id"] == tid and _owns(x, principal)), None)
    if t is None:
        raise TriggerError("没有这个触发器")
    if "cron" in patch and t["kind"] == "schedule":
        _check_cron(patch["cron"])
        t["cron"] = patch["cron"].strip()
    for k in ("name", "goal"):
        if k in patch and patch[k] is not None:
            t[k] = str(patch[k]).strip()[:6000 if k == "goal" else 60]
    for k in ("enabled", "auto_start"):
        if k in patch and patch[k] is not None:
            t[k] = bool(patch[k])
    if t["kind"] == "schedule":
        t["next_at"] = next_at(t["cron"], time.time()) if t["enabled"] else None
    _save(items)
    return public(t)


def reset_token(tid: str, principal: dict[str, Any]) -> tuple[dict[str, Any], str]:
    items = _load()
    t = next((x for x in items if x["id"] == tid and _owns(x, principal)), None)
    if t is None or t["kind"] == "schedule":
        raise TriggerError("没有这个 Webhook")
    token = secrets.token_urlsafe(24)
    t["token_hash"] = hash_token(token)
    t["token_tail"] = token[-4:]
    _save(items)
    return public(t), token


def delete(tid: str, principal: dict[str, Any]) -> None:
    items = _load()
    keep = [x for x in items if not (x["id"] == tid and _owns(x, principal))]
    if len(keep) == len(items):
        raise TriggerError("没有这个触发器")
    _save(keep)


def by_token(token: str) -> Optional[dict[str, Any]]:
    if not token or len(token) < 16:
        return None
    h = hash_token(token)
    for t in _load():
        if t.get("token_hash") and secrets.compare_digest(t["token_hash"], h):
            return t
    return None


def _mark(tid: str, **kw: Any) -> None:
    items = _load()
    for t in items:
        if t["id"] == tid:
            t.update(kw)
    _save(items)


def current_owner(t: dict[str, Any]) -> dict[str, Any]:
    """建这个触发器的账号**现在**的身份（角色 / 权限从用户库现读）。

    触发器里存的 owner 是建它那一刻的快照：账号后来被停用、删掉或降成普通用户，照快照跑就等于
    越权（比如普通用户的定时单还能动本机代码仓库）。内置管理员没有用户库记录，原样用。
    停用 / 删掉抛 :class:`TriggerError`（给人看的一句话）。
    """
    from app.core import security, users

    owner = dict(t.get("owner") or {})
    uid = owner.get("id")
    if uid == security.ADMIN_ID:
        return owner
    u = users.get_by_id(int(uid)) if isinstance(uid, int) or str(uid or "").isdigit() else None
    if not u:
        raise TriggerError("建这个触发器的账号已经删了，它不再触发")
    if u.get("status") != "active":
        raise TriggerError("建这个触发器的账号已停用，它不再触发")
    return {"email": u.get("email") or owner.get("email"), "id": u["id"], "role": u.get("role") or "user",
            "permissions": list(u.get("permissions") or [])}


async def fire(t: dict[str, Any], extra: str = "") -> dict[str, Any]:
    """触发一次：用触发器的目标（+ 这次带来的内容）建工作单。返回工作单视图。

    按建它的账号**现在**的身份建（:func:`current_owner`），不按建触发器时存下的快照。"""
    from app.services.bots import service

    goal = t.get("goal") or ""
    if extra.strip():
        goal = (goal + "\n\n这次触发带来的内容：\n" + extra.strip()[:4000]).strip() if goal else extra.strip()[:6000]
    trig = {"kind": t["kind"], "id": t["id"], "name": t.get("name") or ""}
    try:
        owner = current_owner(t)
        m = await service.create(goal, owner, auto_start=bool(t.get("auto_start", True)),
                                 workspace=t.get("workspace") or "", trigger=trig)
    except Exception as exc:  # noqa: BLE001 —— 记在触发器上，页面能看到为什么没触发成
        _mark(t["id"], last_error=str(getattr(exc, "detail", exc))[:300], last_fired=round(time.time(), 3))
        raise
    _mark(t["id"], last_fired=round(time.time(), 3), last_mission=m["id"], fired=int(t.get("fired") or 0) + 1, last_error="")
    return m


def due(items: list[dict[str, Any]], now_ts: float) -> list[dict[str, Any]]:
    """该触发的定时触发器（纯函数）。"""
    return [t for t in items if t["kind"] == "schedule" and t.get("enabled") and t.get("next_at") and t["next_at"] <= now_ts]


async def tick(now_ts: Optional[float] = None) -> int:
    """检查一遍定时触发器。返回这次触发了几个。"""
    from app.services.bots import store

    now_ts = now_ts or time.time()
    fired = 0
    for t in due(_load(), now_ts):
        # 先把下一次排好（从现在起算 = 不追跑），再触发；触发失败也不会一直重试
        _mark(t["id"], next_at=next_at(t["cron"], now_ts + 1))
        prev = store.load(t.get("last_mission") or "") if t.get("last_mission") else None
        if prev and prev["status"] in ("planning", "running", "needs_you", "reporting"):
            _mark(t["id"], last_error="上一次的工作单还没做完，这次跳过")
            continue
        try:
            await fire(t)
            fired += 1
        except Exception:  # noqa: BLE001 —— 一个触发器失败不影响别的
            logger.warning("定时触发失败 %s", t["id"], exc_info=True)
    return fired


def resync(now_ts: Optional[float] = None) -> None:
    """进程刚起来：错过的定时一律不追，从现在起算下一次。"""
    now_ts = now_ts or time.time()
    items = _load()
    changed = False
    for t in items:
        if t["kind"] == "schedule" and t.get("enabled") and (not t.get("next_at") or t["next_at"] <= now_ts):
            t["next_at"] = next_at(t["cron"], now_ts)
            changed = True
    if changed:
        _save(items)


async def _loop() -> None:
    while True:
        try:
            await tick()
        except Exception:  # noqa: BLE001
            logger.exception("Bot 定时检查出错")
        await asyncio.sleep(TICK_S)


def start() -> None:
    global _task
    if _task and not _task.done():
        return
    resync()
    _task = asyncio.ensure_future(_loop())
