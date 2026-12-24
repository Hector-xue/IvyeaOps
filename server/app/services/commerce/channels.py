"""纯路由按功能挑选。出错后不把已经发出的操作切换到另一条通道重做。"""
from __future__ import annotations

import time
from dataclasses import dataclass

from app.core.errors import ServiceError
from app.services import ivyea_agent_service as bridge

from . import ledger


@dataclass(frozen=True)
class Channel:
    name: str
    label: str
    actions: tuple
    risk: str = "R3"
    gate: str = "human"


CHANNELS = (
    Channel("sp", "亚马逊 SP-API", ("listing",)),
    Channel("ads", "亚马逊广告 API", ("ads.start", "ads.change"), gate="ticket"),
    Channel("erp", "领星开放接口", ("ads.change",), gate="ticket"),
    Channel("desk", "Windows 电脑", ("listing", "ads.start", "ads.change")),
)
REGISTRY = {r.name: r for r in CHANNELS}


def choose(action: str, states: dict) -> dict:
    """空串明确表示可用，缺失的健康状态不可用。"""
    if action not in {"listing", "ads.start", "ads.change"}:
        raise ServiceError(400, "未登记业务动作")
    skipped = []
    for c in CHANNELS:
        if action not in c.actions:
            if c.name == "erp":
                skipped.append({"channel": c.label, "reason": "未接入该动作的领星开放接口"})
            continue
        reason = states.get(c.name, "未检测到可用通道")
        if reason == "":
            return {"channel": c.name, "label": c.label, "skipped": skipped}
        skipped.append({"channel": c.label, "reason": str(reason)})
    return {"channel": "", "label": "暂无可用通道", "skipped": skipped}


def health(name, sid):
    with ledger.db() as c:
        row = c.execute("SELECT * FROM circuits WHERE channel=? AND sid=?", (name, str(sid))).fetchone()
    if row and row["blocked"] > time.time():
        return "已暂停，需要检查通道。" + row["reason"]
    return ""


def record(name, sid, *, error="", risk=False):
    with ledger.db(True) as c:
        old = c.execute("SELECT * FROM circuits WHERE channel=? AND sid=?", (name, str(sid))).fetchone()
        now = time.time()
        if old and old["blocked"] > now:
            return
        n = (old["errors"] if old else 0) + 1 if error else 0
        blocked = now + (86400 if risk else 1800) if risk or n >= 3 else 0
        c.execute("INSERT OR REPLACE INTO circuits VALUES (?,?,?,?,?,?)",
                  (name, str(sid), n, blocked, str(error)[:300], now))


def amazon():
    try:
        return bridge.amazon_status()
    except Exception:
        return {"error": "无法连接本机的亚马逊服务", "marketplaces": []}


def official(status, sid, *, ads=False, country=""):
    key = "ads_profile_id" if ads else "seller_id"
    label = "广告档案 ID" if ads else "卖家 ID"
    rows = [r for r in status.get("marketplaces", []) if r["sid"] == str(sid)]
    if not status.get("ads_configured" if ads else "configured"):
        return {}, status.get("error") or "尚未配置亚马逊凭据"
    if len(rows) != 1:
        return {}, "店铺编号缺失或重复"
    row = rows[0]
    if not row.get(key):
        return {}, f"未配置{label}"
    if row.get("region") != status.get("region") or (country and row.get("country") != country):
        return {}, "站点或区域与当前配置不匹配"
    if not bridge.amazon_operations_ready():
        return {}, "缺少本机服务令牌或安全地址"
    return {k: row[k] for k in ("sid", "marketplace_id", key)}, health("ads" if ads else "sp", sid)


def desktop(node_id, app, kind="desk.form"):
    from app.services.desk import service as desk
    if not node_id:
        return "请选择已配对的电脑"
    node = next((n for n in desk.nodes() if n["id"] == node_id), None)
    if not node:
        return "这台电脑未配对或已移除"
    if app not in node["apps"] or kind not in node["types"]:
        return "请在电脑上启用对应的网站和任务类型"
    return health("desk", node_id)


class UpstreamError(ServiceError):
    pass


def call(op, target, params, **kw):
    name = "ads" if op.startswith("ads.") else "sp"
    sid = target["sid"]
    reason = health(name, sid)
    if reason:
        raise UpstreamError(503, reason)
    try:
        response = bridge.amazon_operation(op, target, params, **kw)
    except Exception:
        message = "接口连接中断，请先核对平台记录"
        record(name, sid, error=message)
        raise UpstreamError(502, message) from None
    if not response.get("ok"):
        error = str(response.get("error") or "平台操作失败")[:500]
        if response.get("kind") != "invalid":
            record(name, sid, error=error, risk=response.get("kind") == "auth")
        raise UpstreamError(422 if response.get("kind") == "invalid" else 502, error)
    data = response["data"]
    if data.get("complete") is False:
        record(name, sid, error=data.get("error") or "平台只完成了部分动作", risk=data.get("status") in (401, 403))
    else:
        record(name, sid)
    return data


def inbox_items():
    if not ledger._path().exists():
        return []
    with ledger.db() as c:
        rows = c.execute("SELECT * FROM circuits WHERE blocked>?", (time.time(),)).fetchall()
        orders = c.execute("SELECT * FROM orders WHERE status IN ('uncertain','issues','partial','failed') "
                           "AND updated>? ORDER BY updated DESC LIMIT 25", (time.time()-86400*7,)).fetchall()
    result = [{"id": f"circuit:{r['channel']}:{r['sid']}:{int(r['updated'])}", "kind": "connection",
               "title": f"{REGISTRY[r['channel']].label} · {r['sid']} 已暂停", "level": "warn",
               "ts": int(r["updated"] * 1000), "body": r["reason"], "link": "/hub-settings", "sticky": True}
              for r in rows]
    for row in orders:
        o = ledger.unpack(row)
        result.append({"id": f"commerce:{o['id']}:{o['status']}", "kind": "ticket", "level": "warn",
                       "title": "待核对 · " + o["payload"].get("title", o["kind"]),
                       "body": o["receipt"].get("error") or "请核对平台状态与操作回执",
                       "ts": int(o["updated"] * 1000), "link": o["payload"]["link"], "sticky": False})
    return result
