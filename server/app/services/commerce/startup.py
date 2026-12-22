"""Sponsored Products 新品结构。每个活动独立确认，失败不补发。"""
from __future__ import annotations

from decimal import Decimal, ROUND_DOWN
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field

from app.core.errors import ServiceError
from app.services import lingxing_service as gw
from app.services.desk import service as desk
from app.services.listing.publishing import LOCALES

from . import channels, forms, ledger, links
from .ad_scope import _guard, _scope

SPLIT = (("自动", "AUTO", 40), ("手动精准", "EXACT", 30), ("手动词组", "PHRASE", 20), ("品牌防御", "EXACT", 10))


class Launch(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)
    sid: str = Field(min_length=1, max_length=100)
    site: str = Field(pattern="^[A-Z]{2}$")
    shop: str = Field("", max_length=100)
    node_id: str = Field("", max_length=60)
    sku: str = Field(max_length=40, min_length=1)
    brand: str = Field(min_length=1, max_length=80)
    keywords: list[str] = Field(min_length=1, max_length=100)
    price: Decimal = Field(gt=0, decimal_places=2, max_digits=10)
    daily: Decimal = Field(gt=0, decimal_places=2, max_digits=10)
    target_acos_pct: Decimal = Field(gt=0, le=100, decimal_places=3)
    conversion_pct: Decimal = Field(gt=0, le=100, decimal_places=3)
    project: Optional[str] = Field(None, max_length=64)
    listing_order: Optional[str] = Field(None, max_length=64)


def plan(d: Launch):
    if d.site not in LOCALES:
        raise ServiceError(422, "不支持的站点")
    currency = LOCALES[d.site][1]
    unit = Decimal("1") if currency == "JPY" else Decimal("0.01")
    if d.daily % unit or d.price % unit:
        raise ServiceError(422, "请按站点货币的最小单位输入金额")
    keywords = {w.casefold(): w for w in d.keywords if w and w.casefold() != d.brand.casefold()}
    if not keywords or any(len(w) > 80 or not w.isprintable() for w in keywords.values()):
        raise ServiceError(422, "请填写至少一个非品牌关键词，每个词最多 80 字")
    if not d.brand.isprintable() or not d.sku.isprintable():
        raise ServiceError(422, "品牌或 SKU 不能包括控制字符")
    raw_bid = d.price * d.target_acos_pct * d.conversion_pct / 10000
    bid = raw_bid.quantize(unit, rounding=ROUND_DOWN)
    if bid < unit:
        raise ServiceError(422, "测算出价低于最小金额单位，请核对售价、ACOS 与转化率")
    amounts = [(d.daily * pct / 100).quantize(unit, rounding=ROUND_DOWN) for _, _, pct in SPLIT]
    amounts[0] += d.daily - sum(amounts)
    if min(amounts) < unit:
        raise ServiceError(422, "预算不足以分成四个活动")
    campaigns = []
    for i, (label, match, pct) in enumerate(SPLIT):
        terms = [] if match == "AUTO" else [d.brand] if i == 3 else list(keywords.values())
        campaigns.append({"name": f"{d.sku} · SP · {label}", "match": match, "sku": d.sku,
                          "budget": float(amounts[i]), "bid": float(bid), "keywords": terms,
                          "allocation": pct, "state": "PAUSED"})
    return {"currency": currency, "daily": float(d.daily), "raw_bid": float(raw_bid),
            "bid": float(bid), "campaigns": campaigns}


def submitted(c, sid, listing_order):
    if not listing_order:
        return []
    rows = c.execute("SELECT * FROM orders WHERE kind='ads.start' AND scope=? "
                     "AND status NOT IN ('failed','incomplete','blocked','preview','expired','superseded') "
                     "ORDER BY created DESC", (sid,))
    return [entry for entry in map(ledger.unpack, rows)
            if entry["payload"]["draft"].get("listing_order")==listing_order]


def options(sid="", listing_order=""):
    if listing_order:
        with ledger.db() as c:
            history = submitted(c, sid, listing_order)
    else:
        history = ledger.recent("ads.start", sid, 12) if sid else []
    st = channels.amazon()
    return {"markets": [dict(r, reason=channels.official(st, r["sid"], ads=True)[1])
                        for r in st.get("marketplaces", [])], "nodes": desk.nodes(), "scope": _scope(),
            "sites": list(LOCALES), "active": gw.is_operate_active(),
            "history": history}


def signature(d):
    # 仅比较经济决策与商品，数字书写形式、重连电脑后的通道参数不改变预算结构。
    return ledger.digest([d.site, d.sid, d.sku, d.brand, d.listing_order, d.project,
                          float(d.target_acos_pct), float(d.conversion_pct), plan(d)])


def _same_batch(conn, d, item=None):
    if not d.listing_order:
        return
    previous = submitted(conn, d.sid, d.listing_order)
    for other in previous:
        payload = other["payload"]
        if signature(Launch.model_validate(payload["draft"])) != signature(d):
            raise ServiceError(409, "该刊登的广告已部分提交，不能混用另一份预算或结构。请按原工单继续")
        if item and payload["params"]["allocation"] == item["allocation"]:
            raise ServiceError(409, "此活动已经提交，请核对原回执")
    return {entry["payload"]["params"]["allocation"]: entry for entry in previous}


def _guard_batch(conn, order):
    p = order["payload"]
    if p["draft"].get("listing_order"):
        draft = Launch.model_validate(p["draft"])
        links.check_launch(draft, order["actor"], conn=conn)
        _same_batch(conn, draft, p["params"])


def preview(d: Launch, actor):
    links.check_launch(d, actor)
    offer = plan(d)
    already = {}
    if d.listing_order:
        with ledger.db() as c:
            already = _same_batch(c, d)
    blockers = _guard(d.sid, offer["bid"])
    target, reason = channels.official(channels.amazon(), d.sid, ads=True, country=d.site)
    route = channels.choose("ads.start", {"ads": reason, "desk": channels.desktop(d.node_id, "ads_console")})
    if not route["channel"]:
        blockers.append("请配置可用的广告档案或支持表单的 Windows 电脑")
    if route["channel"] == "desk" and not d.shop:
        blockers.append("桌面通道需要填写网页显示的店铺名")
    orders = []
    for item in offer["campaigns"]:
        if item["allocation"] in already:
            orders.append(already[item["allocation"]])
            continue
        payload = {"title": item["name"], "confirm_text": d.sku, "site": d.site,
                   "route": route, "target": target if route["channel"] == "ads" else {},
                   "node_id": d.node_id, "app": "ads_console", "params": item, "blockers": blockers,
                   "draft": d.model_dump(mode="json"), "link": "/store?tab=ads&seg=launch"}
        if route["channel"] == "desk":
            fields = {"sku": d.sku, "campaign": item["name"], "group": item["name"], "match": item["match"],
                      "state": "PAUSED", "budget": str(item["budget"]), "bid": str(item["bid"])}
            if item["keywords"]:
                fields["keywords"] = "\n".join(item["keywords"])
            payload["packet"] = {"template": "ads.create", "sid": d.sid, "shop": d.shop, "site": d.site, "sku": d.sku,
                                 "fields": fields}
        subject = ledger.digest([d.sid, d.site, item["name"]])
        orders.append(ledger.save("ads.start", d.sid, actor, subject, payload, not blockers))
    return {**offer, "orders": orders}


def submit(sid, oid, actor, confirmation):
    order = ledger.get(oid, "ads.start", sid)
    p = order["payload"]
    if p["draft"].get("listing_order"):
        links.check_launch(Launch.model_validate(p["draft"]), actor)
    reasons = _guard(sid, p["params"]["bid"])
    if reasons:
        raise ServiceError(409, "。".join(reasons))
    official = p["route"]["channel"] == "ads"
    if official:
        target, why = channels.official(channels.amazon(), sid, ads=True, country=p["site"])
        if why or target != p["target"]:
            raise ServiceError(409, why or "店铺或广告档案已变化")
    order = ledger.claim(oid, "ads.start", sid, actor, confirmation, guard=_guard_batch)
    try:
        if not official:
            return forms.send(order)
        result = channels.call("ads.start", p["target"], p["params"], actor=actor, ticket=oid)
    except ServiceError as exc:
        return ledger.finish(order, "uncertain" if official else "failed", {"error": str(exc)})
    state = "paused" if result.get("complete") else "partial" if result.get("receipts") else "uncertain"
    return ledger.finish(order, state, result)


def reconcile(sid, oid, actor, confirmation, note):
    order = ledger.get(oid, "ads.start", sid)
    if (order["status"] not in {"uncertain", "partial"} or order["actor"] != actor
            or not note.strip() or confirmation != order["payload"]["confirm_text"]):
        raise ServiceError(409, "请由原确认人核对平台并登记说明")
    return ledger.finish(order, "reconciled", {**order["receipt"], "reconciled_by": actor, "note": note}, checked=True)
