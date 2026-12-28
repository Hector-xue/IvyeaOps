"""广告调整工单的通道适配。复核前选定通道，执行和回滚不自动切换。"""
from __future__ import annotations

import asyncio
import math
import time

from app.core.errors import ServiceError
from app.services import lingxing_openapi as erp, lingxing_service as gw
from app.services.desk import service as desk

from . import ad_contract as op, channels, ledger

ADD = {"add_keyword", "negate_keyword"}
FORM_FIELDS = {"bid": "bid", "daily_budget": "budget", "defaultBid": "bid"}


def _erp_reason(sid):
    if not gw.is_master_enabled() or not erp.is_configured():
        return "未启用或尚未配置领星"
    if erp.connection_state().get("ok") is False:
        return "领星连接异常"
    return channels.health("erp", sid)


def _desktop_reason(intent):
    from .startup import LOCALES
    d = intent.get("desktop") or {}
    if not intent.get("change") or set(intent["change"]) - FORM_FIELDS.keys():
        return "网页只支持复核后调整单个竞价或预算"
    if not d.get("shop") or d.get("site") not in LOCALES:
        return "请指定网页上的店铺名、站点和已配对的电脑"
    return channels.desktop(d.get("node_id"), "ads_console")


def select(intent):
    sid = str(intent["sid"])
    target, why = channels.official(channels.amazon(), sid, ads=True,
                                    country=intent.get("desktop", {}).get("site", ""))
    route = channels.choose("ads.change", {"ads": why, "erp": _erp_reason(sid), "desk": _desktop_reason(intent)})
    if route["channel"] == "ads":
        route["target"] = target
    return route


def _params(intent):
    if intent["op_type"] in ADD:
        return {k: intent[k] for k in ("op_type", "campaign_id", "ad_group_id", "keyword_text", "match_type", "bid")
                if intent.get(k) is not None}
    return {k: intent[k] for k in ("op_type", "target_id", "before", "change")}


def _check_target(intent):
    route = intent.get("delivery") or {}
    channel = route.get("channel")
    if channel == "ads":
        target, why = channels.official(channels.amazon(), str(intent["sid"]), ads=True)
        if why or target != route["target"]:
            raise gw.LingXingError(why or "广告档案已变更，请重新提单")
    elif channel == "erp":
        why = _erp_reason(str(intent["sid"]))
        if why:
            raise gw.LingXingError(why)
    elif channel == "desk":
        why = _desktop_reason(intent)
        if why:
            raise gw.LingXingError(why)
    else:
        raise gw.LingXingError("没有锁定可用的执行通道，请重新提单")


async def snapshot(intent, read_erp):
    """网页先使用人填写的原值，节点操作前必须逐个在页面核实。"""
    route = intent.get("delivery")
    if route is None:  # 老工单仅可预览原来的领星接口，不允许猜测执行通道
        return await read_erp(intent)
    await asyncio.to_thread(_check_target, intent)
    if intent["op_type"] in ADD:
        return {}
    if route["channel"] == "ads":
        try:
            data = await asyncio.to_thread(channels.call, "ads.snapshot", route["target"],
                                           {"op_type": intent["op_type"], "target_id": intent["target_id"]})
        except ServiceError as exc:
            raise gw.LingXingError(str(exc)) from None
    elif route["channel"] == "desk":
        data = intent.get("before") or {}
    else:
        data = await read_erp(intent)
    try:
        values = {k: str(v).lower() if k == "state" else float(v) for k, v in data.items() if v is not None}
        if any(k not in values or (values[k] not in {"enabled", "paused"} if k == "state"
                                   else not math.isfinite(values[k]) or values[k] <= 0)
               for k in intent["change"]):
            raise ValueError
        if values.get("state") == "archived":
            raise ValueError
    except (TypeError, ValueError, KeyError):
        raise gw.LingXingError("无法核对可回滚的原值，请检查对象和当前状态") from None
    return values


def compare(intent, actual, rollback=False):
    expected = intent.get("change" if rollback else "before") or {}
    check = set(intent.get("change") or ())
    desired = intent.get("before" if rollback else "change") or {}
    if intent.get("op_type") == "campaign_budget" and "state" in check and desired.get("state") == "enabled":
        # 即使请求只改状态，也必须确认会按哪一个日预算花费。
        budget = expected.get("daily_budget", intent["before"].get("daily_budget"))
        if (type(budget) not in (int, float) or not math.isfinite(budget) or budget <= 0
                or actual.get("daily_budget") != budget):
            raise gw.LingXingError("活动日预算缺失或已变化，不能启用，请重新核对")
    if intent.get("before", {}).get("state"):
        check.add("state")
    for key in check:
        value = expected.get(key, intent["before"].get(key))
        if actual.get(key) != value or value is None:
            raise gw.LingXingError("广告原值或状态已变化，请重新核对后提单")


def _desktop(ticket):
    intent = ticket["intent"]
    d = intent["desktop"]
    packet = {"template": "ads.change", "sid": str(intent["sid"]), "shop": d["shop"], "site": d["site"],
              "target_id": str(intent["target_id"]), "expires": time.time() + 1800,
              "before": {FORM_FIELDS[k]: str(intent["before"][k]) for k in intent["change"]},
              "fields": {FORM_FIELDS[k]: str(v) for k, v in intent["change"].items()}}
    try:
        task = desk.create("desk.form", {"app": "ads_console", "packet": ledger.dump(packet)},
                           title=f"调整广告 · {d['shop']} · {intent['target_id']}", node_id=d["node_id"],
                           by=ticket["decided_by"])
    except desk.DeskError as exc:
        raise gw.LingXingError(str(exc)) from None
    return {"task_id": task["id"], "channel": "desk", "submitted": False}


def request(ticket, rollback=False):
    """只有已冻结的意图和平台回执能进入实际请求。"""
    intent = ticket["intent"]
    delivery = intent.get("delivery", {})
    kind = delivery.get("channel")
    spec = op.OP_TYPES[intent["op_type"]]
    if kind == "desk":
        if rollback:
            raise gw.LingXingError("网页调整需先核对平台，再按原值另建工单")
        return "desk.form", _params(intent)
    if kind not in {"erp", "ads"}:
        raise gw.LingXingError("旧工单缺少已复核的执行通道，请重新提单")
    p = _params(intent)
    if rollback:
        snapshot = ticket["snapshot"]
        if spec["category"] == "add":
            ids = snapshot.get("target_ids") or []
            if not ids or len(ids) != 1:
                raise gw.LingXingError("没有唯一可核对的新增词编号")
            if kind == "erp":
                if not spec.get("reversible"):
                    raise gw.LingXingError("领星不支持此项回滚，请人工核对")
                return spec["archive_route"], {"sid": int(intent["sid"]), "targetIds": ids}
            p["undo_id"] = ids[0]
        else:
            p.update(rollback=True, change={k: snapshot[k] for k in intent["change"]}, before=intent["change"])
            if intent["op_type"] == "campaign_budget" and p["change"].get("state") == "enabled":
                p["before"] = {"daily_budget": snapshot.get("daily_budget"), **intent["change"]}
    if kind == "ads":
        return "ads.change", p
    return spec["route"], op.build_body({**intent, **p})


async def execute(ticket, route, body, rollback=False):
    intent = ticket["intent"]
    delivery = intent["delivery"]
    if delivery["channel"] == "desk":
        return _desktop(ticket)
    if delivery["channel"] == "ads":
        try:
            return await asyncio.to_thread(channels.call, route, delivery["target"], body, actor=ticket["decided_by"],
                                           ticket=ticket["id"] + (":undo" if rollback else ""))
        except ServiceError as exc:
            raise gw.LingXingError(str(exc)) from None
    try:
        result = await gw.call_openapi(route, body, method="POST", caller="operate-rollback" if rollback else "operate",
                                       allow_write=True)
    except gw.LingXingError as exc:
        channels.record("erp", intent["sid"], error=str(exc))
        raise
    channels.record("erp", intent["sid"])
    return result


def _erp_receipt(ticket, result, rollback):
    # A successful transport/envelope does not prove a particular write.
    error = "领星未返回唯一且匹配的成功记录，请先在平台核账"
    data = result.get("data") if isinstance(result, dict) else None
    if (not isinstance(data, dict) or result.get("success", True) is not True
            or str(result.get("code", 200)) not in ("0", "1", "200")):
        raise gw.LingXingError(error)
    lists = [data[k] for k in ("success", "successKeywords", "successTargets") if k in data]
    if len(lists) != 1 or not isinstance(lists[0], list) or len(lists[0]) != 1:
        raise gw.LingXingError(error)
    row = lists[0][0]
    if (not isinstance(row, dict) or row.get("success", True) is not True
            or any(part.get(k) for part in (result, data, row) for k in (
                "errors", "error", "failed", "fail", "failure", "failures", "results",
                "failedKeywords", "failedTargets", "errorList", "_account_errors"))):
        raise gw.LingXingError(error)
    intent = ticket["intent"]
    spec = op.OP_TYPES[intent["op_type"]]
    if spec["category"] == "add":
        ids = [row[k] for k in ("keywordId", "targetId") if k in row]
        expected = ticket["snapshot"]["target_ids"][0] if rollback else None
    else:
        ids = [row.get(spec["id_field"])]
        expected = intent["target_id"]
    if (len(ids) != 1 or not str(ids[0]).isascii() or not str(ids[0]).isdigit()
            or not str(ids[0]).strip("0") or (expected is not None and str(ids[0]) != str(expected))):
        raise gw.LingXingError(error)
    return str(ids[0])


def receipt(ticket, result, rollback=False):
    intent = ticket["intent"]
    kind = intent["delivery"]["channel"]
    ticket["result"] = {"rollback": result, "prev": ticket.get("result")} if rollback else result
    if kind == "desk":
        if not isinstance(result, dict) or not result.get("task_id") or result.get("submitted") is not False:
            raise gw.LingXingError("未收到有效派单回执，请先核对")
        return "desktop_pending"
    if kind == "erp":
        target = _erp_receipt(ticket, result, rollback)
    elif kind == "ads":
        rows = result.get("receipts") or []
        if result.get("complete") is not True or len(rows) != 1 or not rows[0].get("id"):
            raise gw.LingXingError(result.get("error") or "平台回执不完整，请先核对广告记录")
        if intent["op_type"] not in ADD and str(rows[0]["id"]) != str(intent["target_id"]):
            raise gw.LingXingError("回执对象和工单不一致，需要人工核实")
        target = str(rows[0]["id"])
    else:
        raise gw.LingXingError("回执通道未知，请先核对")
    if not rollback and intent["op_type"] in ADD:
        ticket["snapshot"] = {"target_ids": [target], "add": True}
    return "rolled_back" if rollback else "executed"


def desktop_receipt(ticket):
    tid = ticket["result"]["task_id"]
    try:
        task = desk.detail(tid)
    except desk.DeskError:
        return {"status": "uncertain", "error": "派单回执不可用，请核对平台与配对电脑"}
    if task["status"] not in {"done", "failed", "expired", "cancelled"}:
        return None
    raw = task.get("result")
    submitted = isinstance(raw, dict) and raw.get("submitted") is True
    attempted = any(s.get("kind") in ("intent", "act") and s.get("action") == "click" for s in task["steps"])
    # An old or disconnected client can finish without sending a final result.
    unknown = (task.get("started_at") is not None or task["status"] == "done") and (
        not isinstance(raw, dict) or raw.get("submitted") is not False)
    error = str(task.get("error") or "")
    if any(x in error for x in ("验证码", "登录失效", "风控", "账号警告")):
        channels.record("desk", ticket["intent"]["desktop"]["node_id"], error=error, risk=True)
    uncertain = submitted or attempted or unknown
    return {"status": "uncertain" if uncertain else "failed",
            "error": "可能已提交，请去控制台核对。" if uncertain else error or "网页未提交",
            "result": {**ticket["result"], "submitted": submitted, "desktop": task["status"], "readback": raw}}
