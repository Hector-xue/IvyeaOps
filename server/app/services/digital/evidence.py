"""只从原业务账本认领回执，拒绝将其它工作单、SKU 或预算混入本单。"""

from __future__ import annotations

import json
import re
import time
from datetime import date, timedelta

from app.core.errors import ServiceError
from app.services.commerce import ledger, links, startup, ad_history

CLOSED = {"failed", "incomplete", "blocked", "preview", "expired", "superseded"}


def listing(w, actor):
    # 独立项目在规格确认时为该单新建。只接受该项目新建商品的实际提交。
    with ledger.db() as c:
        rows = c.execute(
            "SELECT * FROM orders WHERE scope=? AND kind='listing' AND actor=? AND created>=? ORDER BY created DESC",
            (w["project"], actor, w["supply_at"]),
        ).fetchall()
    submitted = [
        v
        for v in map(ledger.unpack, rows)
        if v["status"] not in CLOSED
        and v["payload"]["draft"]["intent"] == "create"
        and v["payload"]["site"] == w["site"]
    ]
    if not submitted:
        return None
    if len({r["subject"] for r in submitted}) > 1:
        raise ServiceError(409, "同一个项目发现多个不同刊登对象。请人工核对，未自动选择广告商品")
    return submitted[0]


def product(order):
    p = order["payload"]
    d = p["draft"]
    summary = order["receipt"].get("summary") or {}
    proof = order["receipt"].get("manual_visibility", {})
    return {
        "order": order["id"],
        "sku": d["sku"],
        "brand": d["brand"],
        "price": d["price"],
        "site": p["site"],
        "shop": d["shop"],
        "sid": d["sid"] or proof.get("sid", ""),
        "status": order["status"],
        "verified": links.visibility(order),
        "asin": summary.get("asin") or proof.get("asin") or "",
        "channel": p["route"]["channel"],
    }


def verify_manually(w, actor, *, confirmation, asin, note, sid):
    obj = listing(w, actor)
    if not obj or obj["id"] != w["product"]["order"] or obj["status"] != "reconciled":
        raise ServiceError(409, "请先在刊登页核对原操作并登记说明")
    d = obj["payload"]["draft"]
    if (
        obj["receipt"].get("reconciled_by") != actor
        or not note.strip()
        or confirmation != d["sku"]
        or not re.fullmatch("[A-Z0-9]{10}", asin)
        or asin == w.get("reference")
        or (obj["receipt"].get("summary") or {}).get("asin") not in (None, "", asin)
        or not sid
        or (d["sid"] and d["sid"] != sid)
    ):
        raise ServiceError(409, "请原确认人在店铺核实可售与前台可见，填写本店 SID、本人 SKU、实际 ASIN 和证据")
    proof = {"asin": asin, "actor": actor, "at": time.time(), "note": note.strip(), "sid": sid}
    return ledger.finish(obj, "reconciled", {**obj["receipt"], "manual_visibility": proof}, checked=True)


def _campaign_id(order):
    r = order["receipt"]
    if order["status"] == "paused" and r.get("complete") is True:
        ids = [v.get("id") for v in r.get("receipts", []) if v.get("resource") == "campaigns" and v.get("index") == 0]
        if len(ids) == 1 and re.fullmatch("[1-9][0-9]{0,29}", str(ids[0])):
            return str(ids[0])
    if order["status"] == "reconciled" and r.get("reconciled_by") == order["actor"]:
        return r.get("manual_campaign", "")
    return ""


def campaigns(w, actor):
    item = w["product"]
    with ledger.db() as c:
        rows = startup.submitted(c, item["sid"], item["order"])
    groups = {}
    for order in rows:
        if order["actor"] != actor or order["created"] < w["supply_at"]:
            continue
        p = order["payload"]
        d = p["draft"]
        if (d.get("project"), d.get("sku"), p["site"]) != (w["project"], item["sku"], item["site"]):
            continue
        draft = startup.Launch.model_validate(d)
        offer = startup.plan(draft)
        if p["params"] not in offer["campaigns"]:
            raise ServiceError(409, "返回活动偏离原始广告结构")
        bucket = groups.setdefault(startup.signature(draft), {})
        slot = p["params"]["allocation"]
        if slot in bucket:
            raise ServiceError(409, "同类广告活动有多张已提交工单，请先核对，未重复统计")
        bucket[slot] = {
            "id": order["id"],
            "created": order["created"],
            "campaign": _campaign_id(order),
            "name": p["params"]["name"],
            "status": order["status"],
            "budget": p["params"]["budget"],
            "target_acos_pct": float(draft.target_acos_pct),
            "conversion_pct": float(draft.conversion_pct),
            "currency": offer["currency"],
            "channel": p["route"]["channel"],
        }
    if len(groups) > 1:
        raise ServiceError(409, "已提交的广告结构存在不同版本，请先核对预算与结构")
    batch = next(iter(groups.values()), {})
    return [batch[v] for _, _, v in startup.SPLIT if v in batch]


def record_campaign(w, actor, *, oid, identity, confirmation):
    if confirmation != w["product"]["sku"] or not re.fullmatch(r"[1-9][0-9]{0,29}", identity):
        raise ServiceError(422, "请核实卖家 SKU 和平台活动 ID")
    rows = campaigns(w, actor)
    row = next((r for r in rows if r["id"] == oid), None)
    if not row or row["status"] != "reconciled" or row["campaign"] or any(r["campaign"] == identity for r in rows):
        raise ServiceError(409, "请先在广告页逐项核对平台并登记对账说明。每个活动 ID 只能使用一次")
    order = ledger.get(oid, "ads.start", w["product"]["sid"])
    if order["receipt"].get("reconciled_by") != actor:
        raise ServiceError(403, "仅限原确认人")
    ledger.finish(order, "reconciled", {**order["receipt"], "manual_campaign": identity}, checked=True)


def report_rows(w):
    sid = w["product"]["sid"]
    ids = {v["campaign"] for v in w["campaigns"] if v["campaign"]}
    out = {}
    with ad_history.db() as c:
        for r in c.execute(
            "SELECT day,stats FROM ad_reports WHERE sid=? AND day>=? AND day<? ORDER BY day",
            (sid, w["earliest"], str(ad_history.today())),
        ):
            data = json.loads(r["stats"])["campaign_budget"]
            out[r["day"]] = {k: v for k, v in data.items() if k in ids}
    return out


def first_delivery(days):
    # 创建成功、启用成功均不能证明已得到流量。只按归属到本单的实际点击或花费计日。
    return next(
        (
            day
            for day, rows in sorted(days.items())
            if any(v.get("clicks", 0) > 0 or v.get("cost", 0) > 0 for v in rows.values())
        ),
        "",
    )


def _metrics(rows):
    # 先汇总点击、订单和金额再算比率。无记录和有记录但确为零需要区分。
    vals = {k: round(sum(row[k] for row in rows), 2) if rows else None for k in ("orders", "cost", "sales", "clicks")}
    vals["acos"] = round(100 * vals["cost"] / vals["sales"], 2) if vals["sales"] else None
    vals["conversion"] = round(100 * vals["orders"] / vals["clicks"], 2) if vals["clicks"] else None
    return vals


def recap(start, window, days, campaigns):
    """真实运行首日起连续 UTC 自然日。缺报保留空缺，合计仅涵盖实际出现的活动日。"""
    first = date.fromisoformat(start)
    expected = [str(first + timedelta(days=i)) for i in range(window)]
    if ad_history.today() <= date.fromisoformat(expected[-1]):
        return None
    campaign_ids = {item["campaign"] for item in campaigns}
    included = [r for day in expected for k, r in days.get(day, {}).items() if k in campaign_ids]
    absent = [day for day in expected if day not in days]
    missing = [day for day in expected if day in days and not campaign_ids <= days[day].keys()]
    details = []
    for item in campaigns:
        identity = item["campaign"]
        records = [days[day][identity] for day in expected if identity in days.get(day, {})]
        details.append({
            "campaign": identity,
            "name": item["name"],
            "rows": len(records),
            "metrics": _metrics(records),
            "incomplete": [day for day in missing if identity not in days[day]],
        })
    targets = {key: campaigns[0][key] for key in ("target_acos_pct", "conversion_pct", "currency")}
    return {
        "start": start,
        "end": expected[-1],
        "window": window,
        "rows": len(included),
        "expected_rows": window * len(campaign_ids),
        "absent": absent,
        "incomplete": missing,
        "partial": bool(absent or missing),
        "metrics": _metrics(included),
        "targets": targets,
        "details": details,
    }
