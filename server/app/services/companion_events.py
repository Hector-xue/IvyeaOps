"""手机状态摘要。只读本地状态，禁止出站、执行任务或转发来自任务的文案与地址。"""
from __future__ import annotations

import hashlib
import heapq
import json
import logging
import re
import sqlite3
import stat
import threading
import time
from contextlib import closing

from app.core.config import settings
from app.core.errors import ServiceError
from app.services import companion_signals, console_sessions, inbox_service
from app.services.bots import model, state, store as missions
from app.services.console_bridge import store as conversations, turns
from app.services.desk import store as desk

_DAY = 86400
_ID = re.compile(r"[a-zA-Z0-9_-]{1,128}")
_LOCK = threading.Lock()
_CACHE = {}
_logger = logging.getLogger(__name__)


def _notice(key, kind, label, href, when):
    event_id = hashlib.sha256(key.encode()).hexdigest()[:32]
    return {"id": event_id, "kind": kind, "label": label, "href": href, "at": int(when)}


def _rows(path, sql, *params):
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return []
    if not stat.S_ISREG(mode):
        raise OSError("invalid storage")
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        db.row_factory = sqlite3.Row
        try:
            return db.execute(sql, params).fetchall()
        except sqlite3.OperationalError as exc:
            # 未启用的服务或旧库没有这些表，读取提醒本身不建表或迁移。
            if str(exc).startswith(("no such table:", "no such column:")):
                return []
            raise


def _computers(now):
    # 列表按创建时间只取最近 30 个，不能依赖它。单次快照核实确认、任务与原节点，不执行 sweep。
    rows = _rows(desk._path(), """
        SELECT t.id,t.node_id,t.updated_at,t.status,c.id AS cid,c.asked_at,c.deadline
          FROM tasks t JOIN nodes n ON n.id=t.node_id AND n.revoked_at IS NULL
          LEFT JOIN confirms c ON c.task_id=t.id AND c.decision IS NULL AND c.deadline>?
         WHERE (t.status='waiting_confirm' AND c.id IS NOT NULL)
            OR (t.status IN ('running','suspended','failed','done','expired','cancelled') AND t.updated_at>=?)
         ORDER BY (t.status='waiting_confirm') DESC,t.updated_at DESC LIMIT 100""", now, now - _DAY)
    statuses = {
        "waiting_confirm": ("attention", "电脑任务待确认"), "running": ("progress", "电脑正在执行任务"),
        "suspended": ("attention", "电脑任务已暂停"), "done": ("result", "电脑任务已完成"),
        "expired": ("attention", "电脑任务已超时"), "failed": ("attention", "电脑任务失败"),
        "cancelled": ("attention", "电脑任务已取消"),
    }
    for t in rows:
        node, tid = t["node_id"], t["id"]
        if not _ID.fullmatch(node) or not _ID.fullmatch(tid):
            continue
        status = t["status"]
        item = _notice(f"pc:{node}:{tid}:{status}:{t['cid']}", *statuses[status],
                       f"/devices?node={node}&task={tid}", t["asked_at"] or t["updated_at"])
        if t["deadline"] is not None:
            item["_until"] = t["deadline"]
        yield item


def _job(m, mid):
    status = m["status"]
    progress = model.progress(m)
    kind, label = {
        "planning": ("progress", "Bot 正在规划"), "running": ("progress", "Bot 正在执行"),
        "reporting": ("progress", "Bot 正在整理结果"), "done": ("result", "Bot 工作单已完成"),
        "failed": ("attention", "Bot 工作单失败"), "cancelled": ("attention", "Bot 工作单已取消"),
        "paused": ("attention", "Bot 工作单已暂停"), "needs_you": ("attention", "Bot 等你处理"),
    }.get(status, ("", ""))
    if status == "done" and ((m.get("manager") or {}).get("busy") or progress["running"] or progress["review"]):
        return
    href = "/bots/" + mid
    if status in ("running", "needs_you"):
        # 每次发起的请求单独编号。并行审批只移除已答复的一项，不重新提醒剩下的项。
        waiting = []
        if m.get("needs"):
            waiting.append(("mission", "", m["needs"]))
        for card in model.waiting_on_you(m):
            waiting.append(("card", card["id"], card.get("needs") or {}))
        for cid, entry in state.live(mid).items():
            waiting.extend(("ask", cid, ask) for ask in entry.get("asks") or [])
        if waiting:
            for source, cid, req in waiting:
                at = req.get("at") or m["updated_at"]
                key = json.dumps([mid, source, cid, req.get("kind"), req.get("id"), at])
                yield _notice("bot:" + key, "attention", "Bot 等你处理", href, at)
            return
    if kind:
        yield _notice(f"bot:{mid}:{status}:{progress['done']}", kind, label, href, m["updated_at"])


def _jobs(now, previous=None):
    root = settings.data_dir / "missions"
    try:
        mode = root.lstat().st_mode
    except FileNotFoundError:
        return
    if not stat.S_ISDIR(mode):
        raise OSError("invalid mission root")

    def recent():
        for folder in root.iterdir():
            if not missions.valid_id(folder.name) or folder.is_symlink():
                continue
            path = folder / "mission.json"
            try:
                info = path.lstat()
            except FileNotFoundError:
                continue
            except OSError:
                yield now, folder.name
                continue
            if stat.S_ISREG(info.st_mode) and info.st_mtime >= now - _DAY and info.st_size <= 4_000_000:
                yield info.st_mtime, folder.name

    for _, mid in heapq.nlargest(80, recent()):
        try:
            m = missions.load(mid)
            if not m or m.get("id") != mid:
                raise ValueError("invalid mission")
            yield from list(_job(m, mid))
        except (AttributeError, KeyError, ValueError, OverflowError, TypeError, OSError) as exc:
            _logger.warning("工作单暂不可读取 (%s)", type(exc).__name__)
            # 单份损坏记录仅保留自己的短时快照，其他工作单照常更新，反复失败不续期。
            if previous:
                for item in previous[1]:
                    until = item.get("_stale_until", previous[0] + 1800)
                    if item["href"] == "/bots/" + mid and now < until:
                        yield {**item, "_stale_until": until}


def _inbox(now, principal):
    # 仅聚合本地数据库中待处理的审批，不触发收件箱全量扫描、账号探测和同步。
    if not _rows(console_sessions._db_path(), "SELECT 1 FROM console_approvals WHERE decision='' AND principal=? LIMIT 1", principal):
        return
    owner = hashlib.sha256(json.dumps([principal, True]).encode()).hexdigest()[:24]
    ignored = set(inbox_service._read_state(for_update=True)["ignored"])
    for item in inbox_service._approvals(principal):
        when = item["ts"] / 1000
        if now - when < 900 and inbox_service._reminder_key(owner, item) not in ignored:
            yield {**_notice("approval:" + item["id"], "attention", "收件箱有新审批", "/inbox", when),
                   "_until": when + 900}


def _console(now):
    # 不读取会话正文。外部智能体以真实落盘的结束时间为准，进程退出和列表缺页都不表示完成。
    native = companion_signals.latest()
    rows = _rows(conversations._path(), """
        SELECT s.id,t.turn,t.started_at,t.ended_at,t.failed
          FROM ext_sessions s JOIN ext_turns t ON s.id=t.session_id
         WHERE s.updated>=? AND t.turn=(SELECT MAX(turn) FROM ext_turns WHERE session_id=s.id)
         ORDER BY s.updated DESC LIMIT 60""", now - _DAY)
    keys = list(native) + [r["id"] for r in rows]
    if not keys:
        return
    placeholders = ",".join("?" for _ in keys)
    valid = {r["session_id"] for r in _rows(console_sessions._db_path(),
             f"SELECT session_id FROM console_sessions WHERE source='console' AND session_id IN ({placeholders})", *keys)}
    for r in rows:
        sid = r["id"]
        if r["ended_at"]:
            status = "error" if r["failed"] else "final"
        elif turns.running(sid):
            status = "start"
        else:
            continue
        native[sid] = (r["turn"], status, r["ended_at"] or r["started_at"])
    for sid, (turn, status, at) in native.items():
        if sid not in valid or not _ID.fullmatch(sid):
            continue
        if status == "start" and now - at > 3600:
            continue
        kind, label = {"start": ("progress", "任务台已开始本轮"),
                       "final": ("result", "任务台本轮已结束"),
                       "error": ("attention", "任务台本轮遇到异常"),
                       "cancelled": ("attention", "任务台本轮已停止")}[status]
        yield _notice(f"turn:{sid}:{turn}:{status}", kind, label, "/console?session=" + sid, at)


def _source(cache, name, loader, now, *args, ttl=0):
    # 一次失败不能被客户端当成「所有提醒已处理」。仅复用同一账号在本进程中的最近成功结果，
    # 不延长有效期，下一次读取立刻重试。成功读到空集则立即清空。
    previous = cache.get(name)
    if previous and 0 <= now - previous[0] < ttl:
        return previous[1]
    try:
        items = list(loader(now, *args))
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, sqlite3.Error, ServiceError) as exc:
        _logger.warning("通知来源暂不可用 %s (%s)", name, type(exc).__name__)
        if previous and 0 <= now - previous[0] < 1800:
            return previous[1]
        return None
    cache[name] = now, items
    return items


def snapshot(actor):
    if actor.get("role") != "admin" or actor.get("id") != "admin":
        raise ServiceError(403, "通知设备不具备查看权限")
    principal = actor["email"]
    key = settings.data_dir, actor["id"], principal
    with _LOCK:
        now = time.time()
        if key not in _CACHE and len(_CACHE) >= 4:
            _CACHE.pop(next(iter(_CACHE)))
        cache = _CACHE.setdefault(key, {})
        sources = [
            _source(cache, "bots", _jobs, now, cache.get("bots"), ttl=12),
            _source(cache, "console", _console, now, ttl=12),
            _source(cache, "desk", _computers, now),
            _source(cache, "inbox", _inbox, now, principal),
        ]
    if all(group is None for group in sources):
        raise ServiceError(503, "任务状态暂不可用，请稍后重试")
    unique = {}
    for group in sources:
        for notice in group or ():
            if now - _DAY <= notice["at"] <= now + 1 and now < min(
                    notice.get("_until", float("inf")), notice.get("_stale_until", float("inf"))):
                unique[notice["id"]] = notice
    newest = sorted(unique.values(), key=lambda e: (e["at"], e["id"]), reverse=True)
    if len(newest) > 100:
        # 先为待确认留位，再补充异常或最新进度。移动端仍按新到旧接收。
        kept = sorted(newest, key=lambda e: ("_until" not in e, e["kind"] != "attention"))[:100]
        newest = sorted(kept, key=lambda e: (e["at"], e["id"]), reverse=True)
    return [{k: v for k, v in e.items() if not k.startswith("_")} for e in newest]
