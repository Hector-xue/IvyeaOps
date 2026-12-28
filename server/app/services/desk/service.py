"""桌面任务的业务规则：派活（长轮询）、上报、R3 确认、取消、超时。路由只收参、鉴权、调这里。

几条规矩：
- **服务器只派登记过的任务类型**（``task_types.clean``），节点那边按本机白名单再查一遍。
- **确认超时 = 不同意**：R3 步骤（提交 / 发布 / 付款 / 删除……）等你点，到点没人点就按拒绝处理，绝不默认放行。
- **取消立即生效**：任务马上标成已取消；节点下一次上报时收到 ``cancel: true`` 自己停下（之后的上报一律被拒）。
- **超时不假装成功**：排队超过一天没人领、执行中半小时没动静，都标「超时」并在列表里写清楚。
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import time
from typing import Any, Dict, List, Optional

from app.services.data_gateway import sprite_wire
from app.services.desk import machine, store, task_types

logger = logging.getLogger("ivyea.services.desk")

ONLINE_WINDOW = 90.0          # 这么久没来领活就算离线（节点每 25 秒左右来一次）
QUEUE_TTL = 24 * 3600.0       # 排队这么久没节点领 → 超时
ACTIVE_IDLE = 30 * 60.0       # 执行中这么久没任何上报 → 超时
CONFIRM_TIMEOUT = 300.0       # R3 确认默认等 5 分钟，到点按拒绝
POLL_MAX = 25.0


class DeskError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


# ── 节点 ────────────────────────────────────────────────────────────────────

def online(node: Dict[str, Any], now: Optional[float] = None) -> bool:
    return bool(node.get("last_seen")) and (now or time.time()) - float(node["last_seen"]) <= ONLINE_WINDOW


def node_view(node: Dict[str, Any]) -> Dict[str, Any]:
    info = node.get("info") or {}
    return {"id": node["id"], "name": node["name"], "created_at": node["created_at"], "last_seen": node.get("last_seen"),
            "online": online(node), "locked": bool(info.get("locked")), "platform": info.get("platform") or "",
            "version": info.get("version") or "", "drivers": info.get("drivers") or [], "apps": info.get("apps") or [],
            "types": info.get("types") or [], "member_scopes": info.get("member_scopes") or [],
            "script_health": info.get("script_health") or {}}


@store.atomic
def hello(node: Dict[str, Any], info: Dict[str, Any]) -> Dict[str, Any]:
    """节点连上 / 重连：记下它的情况；它领了还没开跑的任务放回队列（领完就断了）；解锁了就把挂起的放回队列。"""
    previous = _active(node).get("info") or {}
    sweep()
    keep = {k: info.get(k) for k in ("platform", "version", "drivers", "locked", "apps", "types") if k in info}
    for k in ("drivers", "apps", "types"):
        if k in keep:
            keep[k] = [str(name)[:80] for name in keep[k][:50]]
    # An older hello can omit fields. Never turn an explicit restriction into a wildcard.
    for key in ("apps", "types"):
        if key in previous and key not in keep:
            keep[key] = []
    if previous.get("locked"):
        keep.setdefault("locked", True)
    keep["member_scopes"] = [v for v in info.get("member_scopes", [])[:64] if isinstance(v, str) and
                             re.fullmatch(r"(?:sellersprite:(?:asin|keyword|reverse|mining|rivals|category)|helium10:(?:asin|keyword)|lingxing:asin):[A-Z]{2}", v)]
    keep["script_health"] = {k: v for k, v in info.get("script_health", {}).items()
                             if k in {"active", "pending", "invalid", "failed"} and type(v) is int and 0 <= v < 100000}
    store.touch_node(node["id"], keep)
    for t in store.list_tasks(limit=-1, statuses=["queued", *machine.ACTIVE], node_id=node["id"]):
        if _stop_unlicensed(t, keep):
            continue
        if t["status"] in ("running", "waiting_confirm"):
            # Recheck before an old client can ask for another approval or return
            # a late result. A connectivity check can still run while locked.
            app = (t.get("params") or {}).get("app")
            locked = keep.get("locked") and (t["type"] != "desk.ping" or t["status"] == "waiting_confirm")
            if (locked or ("types" in keep and t["type"] not in keep["types"])
                    or (app and "apps" in keep and app not in keep["apps"])):
                _move(t, "cancel", cancel=1, finished_at=time.time(), error="重连时电脑锁屏或授权已变化，已停止")
        elif t["status"] == "dispatched":
            store.set_status(t["id"], "dispatched", machine.step("dispatched", "requeue"))
        elif t["status"] == "suspended" and not keep.get("locked") and previous.get("locked"):
            _resume(t)
    return {"node": node_view(store.get_node(node["id"]) or node), "catalog": task_types.catalog()}


def _active(node: Dict[str, Any]) -> Dict[str, Any]:
    live = store.get_node(node["id"])
    if not live or live.get("revoked_at") is not None:
        raise DeskError(401, "电脑已移除")
    return live


def _batch_active(task):
    # Batch identity is server-only. Legacy single-item assignments have no batch.
    if "_batch_run" not in task["params"]:
        return not sprite_wire.table(task)
    from app.services.data_gateway import sprite_batch
    return sprite_batch.active_task(task, nodes)


def _public_params(task):
    return {k: v for k, v in (task.get("params") or {}).items() if k != "_batch_run"}


def _member_denial(task, info):
    """A confirmation can outlast its own member assignment."""
    if not task["type"].startswith("member.") or machine.is_final(task["status"]):
        return None
    params = task.get("params") or {}
    kind = task["type"].split(".", 1)[1]
    scope = f"{kind}:{params.get('kind')}:{params.get('site')}"
    if type(params.get("expires")) is not int or params["expires"] <= time.time():
        return "expire", "会员查询已到期"
    if (info.get("locked") or task["type"] not in info.get("types", [])
            or scope not in info.get("member_scopes", []) or not _batch_active(task)):
        return "cancel", "电脑锁屏、批次已停止或会员查询范围已关闭"
    return None


def _stop_unlicensed(task, info):
    denial = _member_denial(task, info)
    if not denial:
        return False
    event, reason = denial
    _move(task, event, finished_at=time.time(), error=reason, **({"cancel": 1} if event == "cancel" else {}))
    return True


@store.atomic
def _claim(node):
    live = _active(node)
    if time.time() - (live["last_seen"] or 0) > 15:
        store.touch_node(node["id"])
    t = store.next_queued(node["id"], live.get("info") or {})
    if t and _stop_unlicensed(t, live.get("info") or {}):
        return None
    if t and store.set_status(t["id"], "queued", machine.step("queued", "dispatch"),
                              node_id=node["id"], dispatched_at=time.time(), error=None):
        return {"id": t["id"], "type": t["type"], "params": _public_params(t), "title": t["title"]}
    return None


async def poll(node: Dict[str, Any], wait: float = POLL_MAX) -> Optional[Dict[str, Any]]:
    deadline = time.monotonic() + max(0.0, min(wait, POLL_MAX))
    sweep()
    while True:
        task = _claim(node)
        if task or time.monotonic() >= deadline:
            return task
        await asyncio.sleep(min(1, max(0, deadline - time.monotonic())))


def _own(node: Dict[str, Any], task_id: str) -> Dict[str, Any]:
    _active(node)
    t = store.get_task(task_id)
    if not t or t.get("node_id") != node["id"]:
        raise DeskError(404, "没有这件任务（或不是派给这台电脑的）")
    return t


def _move(t: Dict[str, Any], event: str, **cols: Any) -> str:
    try:
        nxt = machine.step(t["status"], event)
    except machine.TransitionError as exc:
        raise DeskError(409, str(exc)) from None
    if not store.set_status(t["id"], t["status"], nxt, **cols):
        raise DeskError(409, "任务状态刚被改过，重新读一下")
    return nxt


@store.atomic
def report(node: Dict[str, Any], task_id: str, kind: str, body: Dict[str, Any]) -> Dict[str, Any]:
    """节点上报：start / step / confirm / suspend。回 ``cancel: true`` 时节点要立刻停。"""
    store.touch_node(node["id"])
    t = _own(node, task_id)
    if t["type"].startswith("member.") and _stop_unlicensed(t, _active(node).get("info") or {}):
        return {"cancel": True, "status": store.get_task(task_id)["status"]}
    if machine.is_final(t["status"]):
        return {"cancel": True, "status": t["status"]}
    out: Dict[str, Any] = {"cancel": bool(t.get("cancel"))}
    if kind == "start":
        _move(t, "start", started_at=time.time())
    elif t["status"] != "running":
        raise DeskError(409, "任务不在执行中")
    elif kind == "check":
        store.bump(task_id)
    elif kind == "sprite_progress":
        from app.services.data_gateway import sprite_batch
        try:
            sprite_batch.progress(t, body)
        except ValueError as exc:
            raise DeskError(422, "配对长表进度不符") from exc
        store.bump(task_id)
    elif kind == "sprite_rows":
        try:
            out["accepted"] = sprite_wire.receive(t, body)
        except ValueError as exc:
            raise DeskError(422, "配对长表分片不符") from exc
        store.bump(task_id)
    elif sprite_wire.table(t):
        raise DeskError(422, "长表只接受读取检查、结构化分片与终态")
    elif kind == "step":
        out["seq"] = store.add_step(task_id, _clip_step(body))
        store.bump(task_id)
    elif kind == "confirm":
        try:
            timeout = float(body.get("timeout_s", CONFIRM_TIMEOUT))
            if not math.isfinite(timeout):
                raise ValueError
        except (ValueError, TypeError):
            raise DeskError(400, "确认时间无效") from None
        out["confirm_id"] = store.add_confirm(task_id, _clip_step(body), max(30.0, min(timeout, 3600.0)))
        _move(t, "ask_confirm")
    elif kind == "suspend":
        why = str(body.get("reason") or "电脑暂时不可用")[:300]
        if _may_have_acted(task_id):
            _move(t, "finish_fail", finished_at=time.time(), error=why + "。已尝试操作，请核对后再派单")
        else:
            store.add_step(task_id, {"kind": "suspend", "note": why})
            _move(t, "suspend", error=why)
    else:
        raise DeskError(400, f"不认识的上报：{kind}")
    return out


def _clip_step(body: Dict[str, Any]) -> Dict[str, Any]:
    """步骤记录只留登记过的字段、限长：节点传上来的东西也不全信。"""
    keep = ("kind", "line", "action", "target", "value", "ok", "note", "risk", "times", "summary", "window", "shot")
    out = {k: body[k] for k in keep if isinstance(body.get(k), (str, bool)) or
           (k == "times" and isinstance(body.get(k), dict))}
    for k in ("line", "target", "value", "note", "summary", "window", "kind", "action", "risk"):
        if isinstance(out.get(k), str):
            out[k] = out[k][:1000]
    if isinstance(body.get("readback"), dict):
        out["readback"] = {str(k)[:80]: str(v)[:5000] for k, v in list(body["readback"].items())[:40]}
    if isinstance(out.get("times"), dict):
        out["times"] = {str(k)[:20]: v for k, v in list(out["times"].items())[:8] if isinstance(v, (int, float))}
    if isinstance(out.get("shot"), str) and len(out["shot"]) > 400_000:
        out.pop("shot")            # 单窗口截图（兜底档才有），太大的不存
    return out


@store.atomic
def _answer(node, task_id, cid):
    t = _own(node, task_id)
    c = store.get_confirm(cid)
    if not c or c["task_id"] != task_id:
        raise DeskError(404, "没有这条确认")
    if t["type"].startswith("member.") and _stop_unlicensed(t, _active(node).get("info") or {}):
        return {"decision": "expired", "cancel": True}
    if c["decision"] is None and time.time() >= c["deadline"]:
        _reject(c, "timeout", "system")
        return {"decision": "timeout", "cancel": True}
    # 一次许可只交付一次。等确认时断线、迟到或旧请求重放，均不准补做。
    if c["decision"] == "approve":
        from app.services.commerce.ad_scope import _approval_allowed
        last = store.history(task_id)[-1]
        if t["status"] != "waiting_confirm" or last["id"] != cid or time.time() >= c["deadline"]:
            return {"decision": "expired", "cancel": True}
        if not _approval_allowed(t):
            _move(t, "finish_fail", finished_at=time.time(), error="广告操作授权或工单已失效")
            return {"decision": "expired", "cancel": True}
        _move(t, "answered")
    return {"decision": c["decision"], "cancel": machine.is_final(t["status"])}


async def wait_confirm(node: Dict[str, Any], task_id: str, cid: str, wait: float = POLL_MAX) -> Dict[str, Any]:
    store.touch_node(node["id"])
    end = time.monotonic() + max(0.0, min(wait, POLL_MAX))
    while True:
        answer = _answer(node, task_id, cid)
        if answer["decision"] is not None or answer["cancel"] or time.monotonic() >= end:
            return answer
        await asyncio.sleep(min(1, max(0, end - time.monotonic())))


def _reject(c, decision, by):
    store.decide(c["id"], decision, by)
    t = store.get_task(c["task_id"])
    if t and t["status"] == "waiting_confirm":
        _move(t, "finish_fail", finished_at=time.time(), error="确认超时，已停止" if decision == "timeout" else "已拒绝此步骤")


@store.atomic
def finish(node: Dict[str, Any], task_id: str, ok: bool, result: Any = None, error: str = "") -> Dict[str, Any]:
    store.touch_node(node["id"])
    t = _own(node, task_id)
    if t["type"].startswith("member.") and _stop_unlicensed(t, _active(node).get("info") or {}):
        return {"status": store.get_task(task_id)["status"]}
    if machine.is_final(t["status"]):
        return {"status": t["status"]}
    if len(json.dumps(result, ensure_ascii=False).encode()) > 256_000:
        raise DeskError(413, "任务结果过大，请缩小读取范围")
    if ok and t["status"] != "running":
        raise DeskError(409, f"任务现在是「{t['status']}」，不能报成功")
    if sprite_wire.table(t):
        if ok:
            try:
                sprite_wire.verify(t, result)
            except ValueError as exc:
                raise DeskError(422, "配对长表回执不符") from exc
            error = ""
        else:
            result, error = None, "电脑未能完成本次长表，请在设备核对授权和容量"
    status = _move(t, "finish_ok" if ok else "finish_fail", finished_at=time.time(),
                   result=result if result is not None else None, error=(error or "")[:2000] or None)
    return {"status": status}


# ── 管理端 ──────────────────────────────────────────────────────────────────

@store.atomic
def create(type_key: str, params: Dict[str, Any], *, node_id: str = "", title: str = "", by: str = "",
           batch_run: str = "") -> Dict[str, Any]:
    try:
        clean = task_types.clean(type_key, params)
    except task_types.TaskTypeError as exc:
        raise DeskError(400, str(exc)) from None
    if node_id and not any(n["id"] == node_id for n in store.list_nodes()):
        raise DeskError(404, "没有这台电脑")
    if batch_run:
        if type_key != "member.sellersprite" or not re.fullmatch(r"[a-f0-9]{20}", batch_run):
            raise DeskError(400, "配对批次标识无效")
        clean["_batch_run"] = batch_run
    t = task_types.TYPES[type_key]
    task_id = store.add_task(type_key, clean, node_id=node_id, title=title or _title(t, clean), created_by=by)
    return task_view(store.get_task(task_id))


def _title(t: task_types.TaskType, params: Dict[str, Any]) -> str:
    app = task_types.APPS.get(str(params.get("app") or ""))
    bits = [t.label] + ([app.label] if app else []) + ([str(params["goal"])[:60]] if params.get("goal") else [])
    return " · ".join(bits)


@store.atomic
def cancel(task_id: str, by: str = "") -> Dict[str, Any]:
    t = store.get_task(task_id)
    if not t:
        raise DeskError(404, "没有这件任务")
    if not machine.is_final(t["status"]):
        _move(t, "cancel", cancel=1, finished_at=time.time(), error=f"{by or '有人'}取消了")
    return task_view(store.get_task(task_id))


@store.atomic
def decide(cid: str, approve: bool, by: str) -> Dict[str, Any]:
    c = store.get_confirm(cid)
    if not c:
        raise DeskError(404, "没有这条确认")
    if c["decision"] is not None:
        raise DeskError(409, f"已经处理过了（{c['decision']}）")
    if time.time() >= c["deadline"]:
        raise DeskError(409, "已经超时，按拒绝处理了")
    t = store.get_task(c["task_id"])
    if not t or t["status"] != "waiting_confirm":
        raise DeskError(409, "任务已经不在等待确认")
    if approve:
        from app.services.commerce.ad_scope import _approval_allowed
        if t["type"].startswith("member."):
            live = _active({"id": t["node_id"]})
            denial = _member_denial(t, live.get("info") or {})
            if denial:
                raise DeskError(409, denial[1])
        if not _approval_allowed(t):
            raise DeskError(409, "广告工单或授权已失效，请取消任务并重新核对")
        store.decide(cid, "approve", by)
    else:
        _reject(c, "reject", by)
    return {"ok": True, "decision": "approve" if approve else "reject"}


@store.atomic
def sweep(now: Optional[float] = None) -> int:
    """超时清理（领活 / 列表时顺带跑，不需要后台线程）。返回这次改了几件。"""
    now = now or time.time()
    n = 0
    for c in store.pending_confirms():
        if now >= c["deadline"]:
            _reject(c, "timeout", "system")
            n += 1
    for t in store.list_tasks(limit=-1, statuses=["queued", *machine.ACTIVE]):
        idle = now - float(t["updated_at"])
        if t["status"] == "waiting_confirm":
            history = store.history(t["id"])
            if history and now < history[-1]["deadline"]:
                continue
        if (t["status"] == "queued" and now - float(t["created_at"]) > QUEUE_TTL) or \
           (t["status"] in machine.ACTIVE and (idle > ACTIVE_IDLE or t["status"] == "waiting_confirm")):
            why = "排队超过一天没有电脑来领" if t["status"] == "queued" else "执行中半小时没有任何动静（电脑可能关了或断网）"
            if t["status"] == "waiting_confirm":
                why = "节点未在截止前领取确认，已停止"
            if store.set_status(t["id"], t["status"], machine.step(t["status"], "expire"), finished_at=now, error=why):
                n += 1
    return n


def _may_have_acted(task_id):
    return bool(store.history(task_id)) or any(
        s.get("kind") in ("intent", "act") for s in store.steps(task_id)
    )


def _resume(t):
    if _may_have_acted(t["id"]):
        raise DeskError(409, "已经尝试过操作，请先人工核对")
    _move(t, "resume", error=None)


@store.atomic
def resume(task_id: str):
    t = store.get_task(task_id)
    if not t:
        raise DeskError(404, "没有这件任务")
    _resume(t)
    return task_view(store.get_task(task_id))


def task_view(t: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not t:
        return {}
    keys = ("id", "node_id", "type", "params", "status", "title", "created_by", "created_at", "updated_at",
            "dispatched_at", "started_at", "finished_at", "result", "error")
    return {**{k: t.get(k) for k in keys}, "params": _public_params(t)}


def tasks(limit: int = 50) -> List[Dict[str, Any]]:
    sweep()
    return [task_view(t) for t in store.list_tasks(limit=limit)]


def detail(task_id: str) -> Dict[str, Any]:
    sweep()
    t = store.get_task(task_id)
    if not t:
        raise DeskError(404, "没有这件任务")
    confirms = [c for c in store.pending_confirms() if c["task_id"] == task_id]
    return {**task_view(t), "steps": store.steps(task_id), "pending_confirms": confirms, "confirm_history": store.history(task_id)}


def nodes() -> List[Dict[str, Any]]:
    return [node_view(n) for n in store.list_nodes()]


def inbox_items() -> List[Dict[str, Any]]:
    """等你确认的桌面步骤：处理掉（或超时）就自己消失。"""
    sweep()
    out = []
    for c in store.pending_confirms():
        body = c.get("body") or {}
        t = store.get_task(c["task_id"]) or {}
        out.append({
            "id": f"desk:{c['id']}", "kind": "desk_confirm", "level": "crit",
            "title": f"桌面操作员在等你确认：{body.get('summary') or body.get('action') or '一个关键步骤'}",
            "body": f"{t.get('title') or ''}（{int(max(0, c['deadline'] - time.time()) // 60)} 分钟内不处理按拒绝）",
            "ts": int(c["asked_at"] * 1000), "link": f"/hub-settings?desk={c['task_id']}#desk", "sticky": True,
        })
    for t in store.list_tasks(limit=50, statuses=["suspended", "expired", "failed"]):
        if time.time() - t["updated_at"] > 86400:
            continue
        status = {"suspended": "等待恢复", "expired": "已超时", "failed": "已停止"}[t["status"]]
        out.append({"id": f"desk-status:{t['id']}:{t['status']}", "kind": "desk_confirm", "level": "warn",
                    "title": f"桌面任务{status} · {t['title']}", "body": t.get("error") or "请查看任务回放",
                    "ts": int(t["updated_at"] * 1000), "link": f"/hub-settings?desk={t['id']}#desk",
                    "sticky": t["status"] == "suspended"})
    return out
