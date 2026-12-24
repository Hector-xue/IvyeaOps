"""起步广告关联的商品从服务端工单核对。客户端预填值不能替代实际回执。"""

from __future__ import annotations

from decimal import Decimal

from app.core.errors import ServiceError
from . import ledger


def visibility(order):
    receipt = order["receipt"]
    if order["status"] == "verified":
        flags = set((receipt.get("summary") or {}).get("status", []))
        if (
            receipt.get("exists")
            and {"BUYABLE", "DISCOVERABLE"} <= flags
            and not receipt.get("unverified_fields")
            and not receipt.get("error")
        ):
            return "platform"
    if order["status"] == "reconciled" and receipt.get("reconciled_by") == order["actor"]:
        proof = receipt.get("manual_visibility", {})
        if proof.get("actor") == order["actor"] and proof.get("asin") and proof.get("note"):
            return "manual"
    return ""


def check_launch(draft, actor, *, conn=None):
    if not draft.listing_order:
        return
    if not draft.project:
        raise ServiceError(422, "缺少来源 Listing 项目")
    if conn is None:
        src = ledger.get(draft.listing_order, "listing", draft.project)
    else:
        src = ledger.unpack(
            conn.execute(
                "SELECT * FROM orders WHERE id=? AND kind='listing' AND scope=?", (draft.listing_order, draft.project)
            ).fetchone()
        )
    p = src["payload"]
    d = p["draft"]
    if src["actor"] != actor or not visibility(src):
        raise ServiceError(409, "原刊登工单尚未核实商品可售、可搜索状态，请先回查")
    if (
        p["site"] != draft.site
        or d["sku"] != draft.sku
        or d["brand"] != draft.brand
        or (d.get("sid") and d["sid"] != draft.sid)
        or not d.get("price")
        or Decimal(str(d["price"])) != draft.price
    ):
        raise ServiceError(409, "店铺、站点、SKU、品牌或售价与刊登回执不一致，请核对后重新预览")
    sid = d.get("sid") or src["receipt"].get("manual_visibility", {}).get("sid")
    if not sid or draft.sid != sid:
        raise ServiceError(409, "请使用回执关联的店铺 SID")
    if not d.get("sid") and (not d.get("shop") or draft.shop != d["shop"]):
        raise ServiceError(409, "桌面刊登需保持原店铺名称")
