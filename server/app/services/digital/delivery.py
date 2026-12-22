"""发布与投放的回执衔接。只读平台作业记录，启用请求走原有复核和人工确认。"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from app.core.errors import ServiceError
from app.services import lingxing_operate as tickets
from app.services.commerce import ad_history
from . import evidence, flow


def _current_listing(w, actor):
    order = evidence.listing(w, actor)
    if not order:
        raise ServiceError(409, "未能读取原刊登工单，请检查该商品是否仍可售")
    p = evidence.product(order)
    original = w["product"]
    if p["order"] != original["order"] or not p["verified"] or p["sid"] != original["sid"]:
        raise ServiceError(409, "原刊登状态或商品已变化，请先核对可售状态与工单")
    return p


def check_campaigns(w, actor):
    _current_listing(w, actor)
    campaigns = evidence.campaigns(w, actor)
    if campaigns != w["campaigns"] or len({v["campaign"] for v in campaigns if v["campaign"]}) != 4:
        raise ServiceError(409, "广告回执已变化，请逐项核对，未创建启用工单")
    return campaigns


def pending(m):
    sid = m["workflow"]["product"]["sid"]
    source = "launch:" + m["id"]
    out = {}
    for t in tickets.list_tickets(limit=200, source=source):
        intent = t.get("intent") or {}
        if (
            intent.get("op_type") == "campaign_budget"
            and str(intent.get("sid")) == sid
            and (intent.get("change") or {}).get("state") == "enabled"
        ):
            out.setdefault(str(intent["target_id"]), {"id": t["id"], "status": t["status"]})
    return out


async def propose(m, confirmation):
    w = m["workflow"]
    p = w["product"]
    if confirmation != p["sku"] or not p["sid"].isdigit() or int(p["sid"]) <= 0:
        raise ServiceError(409, "请核对商品 SKU 和店铺数字 SID")
    campaigns = check_campaigns(w, m["owner"]["email"])
    if evidence.first_delivery(evidence.report_rows(w)):
        raise ServiceError(409, "已出现投放数据，请刷新工作单")
    known = pending(m)
    for c in campaigns:
        if c["campaign"] in known:
            continue
        await tickets.create_manual_ticket(
            {
                "op_type": "campaign_budget",
                "sid": int(p["sid"]),
                "target_id": c["campaign"],
                "target_name": c["name"],
                "new_state": "enabled",
                "cur_state": "paused",
                "cur_value": c["budget"],
                "currency": c["currency"],
                "rationale": "新品上市，核实当前预算与商品后由本人决定是否启用",
            },
            source="launch:" + m["id"],
        )
    w["tickets"] = pending(m)


def _track(m):
    w = m["workflow"]
    sid = w["product"]["sid"]
    cfg = ad_history.settings(sid)
    w["tracking"] = {k: cfg[k] for k in ("active", "permitted", "synced", "error")}
    if w["phase"] == "activate" or w.get("tickets"):
        w["tickets"] = pending(m)
    rows = evidence.report_rows(w)
    start = evidence.first_delivery(rows)
    if w["phase"] == "activate":
        if not start:
            action = (
                "启用工单已生成，请在店铺工单中逐项核对。"
                if len(w["tickets"]) == 4
                else "活动初始暂停，核实预算后可申请启用。"
            )
            flow.wait(m, action + ("等待实际点击或花费入账。" if cfg["active"] else "请开启本店日报对账。"))
            return
        w["start_day"] = start
        flow.complete(m, f"首笔点击或花费出现在 {start} 的活动日报", "日报")
    if start and start < w["start_day"]:
        # 迟到的报表可能提前首日。重算两个窗口，不把缺失的日报当零。
        w["start_day"] = start
    for window in (14, 30):
        result = evidence.recap(w["start_day"], window, rows, w["campaigns"])
        if not result:
            due = date.fromisoformat(w["start_day"]) + timedelta(days=window)
            if not cfg["active"] or cfg["error"]:
                flow.wait(m, "本店日报对账未启用或有异常，先检查数据源和店铺设置")
            else:
                flow.wait(m, f"按店铺规则逐日对账，预计 {due} UTC 生成第 {window} 天复盘", human=False)
            return
        if result["end"] not in rows and str(ad_history.today() - timedelta(days=1)) == result["end"]:
            flow.wait(m, f"等待 {result['end']} 的活动日报，延迟超过一天将标注缺数", human=False)
            return
        prev = w["recaps"].get(str(window))
        if not prev or prev["start"] != result["start"] or (
            result["rows"] >= prev["rows"] and len(result["absent"]) <= len(prev["absent"])
        ):
            w["recaps"][str(window)] = result
        actual = w["recaps"][str(window)]
        line = f"已取得 {actual['rows']} / {actual['expected_rows']} 份活动日报" + (
            "，数据不全" if actual["partial"] else ""
        )
        if w["phase"] == f"day{window}":
            flow.complete(m, line, "对账程序")
        elif prev != actual:
            c = next(c for c in m["cards"] if c["step"] == f"day{window}")
            c["summary"] = line
            c["reviews"].append({"pass": True, "reason": line, "by": "补齐日报", "at": flow.model.now(), "fix": ""})


def refresh_recaps(m):
    """结束后的补报只重读本机日报。保留已完成状态、原完成时间和全部确认。"""
    w = m["workflow"]
    if w["phase"] != "done" or m["status"] != "done" or set(w["recaps"]) != {"14", "30"}:
        raise ServiceError(409, "没有可更新的复盘")
    _track(m)
    flow.conclude(m, m["finished_at"])


def advance(m):
    w = m["workflow"]
    actor = m["owner"]["email"]
    if w["phase"] in ("publish", "verify"):
        order = evidence.listing(w, actor)
        if not order:
            flow.wait(m, "请在刊登页审核图片、补齐属性和库存，预校验通过后本人确认发布")
            return
        p = w["product"] = evidence.product(order)
        if w["phase"] == "publish":
            flow.complete(m, f"已提交 {p['site']} · {p['sku']}，等待回查", actor)
        if not p["verified"]:
            pending_read = p["status"] in ("sending", "queued", "accepted", "processing")
            flow.wait(
                m,
                "等待执行与平台回查"
                if pending_read
                else "请在刊登页核对可售状态、前台可见和缺失字段。人工实查需要登记依据",
                human=not pending_read,
            )
            return
        who = "平台回查" if p["verified"] == "platform" else "本人实查"
        flow.complete(m, f"{p['sku']} · 已核实可售且可搜索", who)
    if w["phase"] == "ads":
        _current_listing(w, actor)
        batch = w["campaigns"] = evidence.campaigns(w, actor)
        count = len({v["campaign"] for v in batch if v["campaign"]})
        if count < 4:
            flow.wait(m, f"请确认起步预算与结构，创建暂停的广告活动。已核对 {count} / 4 个独立活动 ID")
            return
        w["earliest"] = str(datetime.fromtimestamp(min(v["created"] for v in batch), timezone.utc).date())
        flow.complete(m, "四个起步活动已核对，启用另行确认", "广告工单")
    if w["phase"] in ("activate", "day14", "day30"):
        _track(m)
