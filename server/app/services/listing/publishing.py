"""Listing 第五步。产品事实只取人工资料和选定的文案，绝不把参考 ASIN 当作在售 SKU。"""
from __future__ import annotations

import json
import re
from decimal import Decimal
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, StrictBool

from app.core.errors import ServiceError
from app.services.commerce import assets, channels, forms, ledger
from app.services.desk import service as desk
from . import projects

LOCALES = {
    "US": ("en_US", "USD"), "CA": ("en_CA", "CAD"), "MX": ("es_MX", "MXN"),
    "UK": ("en_GB", "GBP"), "DE": ("de_DE", "EUR"), "FR": ("fr_FR", "EUR"),
    "IT": ("it_IT", "EUR"), "ES": ("es_ES", "EUR"), "NL": ("nl_NL", "EUR"),
    "JP": ("ja_JP", "JPY"), "AU": ("en_AU", "AUD"), "BR": ("pt_BR", "BRL"),
    "PL": ("pl_PL", "PLN"), "SE": ("sv_SE", "SEK"), "SG": ("en_SG", "SGD"),
    "BE": ("fr_BE", "EUR"), "IN": ("en_IN", "INR"), "TR": ("tr_TR", "TRY"),
    "AE": ("en_AE", "AED"), "SA": ("ar_SA", "SAR"), "EG": ("ar_EG", "EGP"),
}
EDIT = {"item_name": "标题", "bullet_point": "五点", "product_description": "描述",
        "generic_keyword": "搜索词", "purchasable_offer": "报价", "fulfillment_availability": "自配送库存",
        "main_product_image_locator": "主图"}
ID_FIELDS = {"externally_assigned_product_identifier", "supplier_declared_has_product_identifier_exemption"}
RESERVED = set(EDIT) | {"brand", "condition_type"} | ID_FIELDS


class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)
    sid: str = Field("", max_length=100)
    shop: str = Field("", max_length=100)
    node_id: str = Field("", max_length=60)
    app: Literal["seller_central", "lingxing"] = "seller_central"
    intent: Literal["create", "edit"] = "create"
    change: list[str] = Field(default_factory=list, max_length=10)
    sku: str = Field("", max_length=40, pattern=r"^[^\x00-\x1f\x7f]*$")
    product_type: str = Field("", max_length=100, pattern=r"^[A-Z0-9_]*$")
    name: str = Field("", max_length=250)
    brand: str = Field("", max_length=160)
    bullets: list[str] = Field(default_factory=list, max_length=5)
    description: str = Field("", max_length=5000)
    keywords: str = Field("", max_length=500)
    gtin_type: Literal["upc", "ean", "gtin", "exempt", ""] = ""
    gtin: str = Field("", max_length=14, pattern=r"^[0-9]*$")
    price: Optional[Decimal] = Field(None, gt=0, max_digits=10, decimal_places=2)
    stock: Optional[int] = Field(None, ge=0, le=9999999, strict=True)
    images: list[int] = Field(default_factory=list, max_length=9)
    extra: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)
    reviewed: StrictBool = False


def _json(value):
    try:
        data = json.loads(value or "{}")
        return data if isinstance(data, dict) else {}
    except (ValueError, TypeError):
        return {}


def _gallery(row):
    return (_json(row.get("creative_sets")).get("gallery") or {}).get("images") or []


def _revision(row):
    return ledger.digest({k: row.get(k) for k in ("id", "marketplace", "updated_at", "creative_sets",
                                                   "copy_result", "scrape_data")})


def _site(row):
    code = row["marketplace"].upper()
    return "UK" if code == "GB" else code


def options(pid, order_id=""):
    row = projects.get_project(pid)
    site = _site(row)
    status = channels.amazon()
    copy = _json(row.get("copy_result"))
    manual = _json(row.get("scrape_data")).get("manual") or {}
    titles = copy.get("titles") or []
    defaults = {"name": titles[0] if titles else manual.get("product_name", ""),
                "bullets": copy.get("bullets_a") or [], "description": manual.get("description") or "",
                "keywords": " ".join(str(w) for w in copy.get("search_terms") or [])}
    return {"site": site, "currency": LOCALES.get(site, ("", ""))[1], "fields": EDIT,
            "defaults": defaults, "origin_ready": bool(assets.origin()), "titles": titles,
            "bullets_b": copy.get("bullets_b", []), "nodes": desk.nodes(),
            "markets": [dict(r, reason=channels.official(status, r["sid"], country=site)[1])
                        for r in status.get("marketplaces", []) if r.get("country") == site],
            "images": [{"index": i, "role": item.get("role"), "url": item.get("final_url"),
                        "ready": bool(item.get("human_reviewed") and (item.get("render_qa") or {}).get("ready"))}
                       for i, item in enumerate(_gallery(row)) if item.get("final_url")],
            "history": ([ledger.get(order_id, "listing", pid)] if order_id else ledger.recent("listing", pid))}


def definition(pid, sid, name, product_type):
    row = projects.get_project(pid)
    target, why = channels.official(channels.amazon(), sid, country=_site(row))
    if why:
        raise ServiceError(409, why)
    return channels.call("listing.definition", target, {"title": name[:200], "product_type": product_type})


def _gtin_valid(kind, code):
    if len(code) != {"upc": 12, "ean": 13, "gtin": 14}.get(kind) or len(set(code)) == 1:
        return False
    return sum(int(x) * (1 if i % 2 == 0 else 3) for i, x in enumerate(reversed(code))) % 10 == 0


def _pack(d, site, mid, media, blockers):
    lang, currency = LOCALES.get(site, ("", ""))
    if not lang:
        blockers.append("尚未配置本站点的语言与币种")
    fields, attrs = {}, {}
    market = {"marketplace_id": mid}
    if not d.sku or d.sku in {".", ".."}:
        blockers.append("请填写自己的 SKU")
    if not d.product_type:
        blockers.append("请填写亚马逊商品类型代码")
    if not d.reviewed:
        blockers.append("请核对产品事实、合规声明及刊登内容")
    if d.intent == "create":
        fields["sku"] = d.sku
        fields["product_type"] = d.product_type
        if not d.name or not d.brand or d.stock is None or d.price is None:
            blockers.append("新品需要标题、品牌、价格和自配送库存")
        if not media:
            blockers.append("请选用至少一张已核对的成图")
        if d.gtin_type == "exempt" and not d.gtin:
            attrs["supplier_declared_has_product_identifier_exemption"] = [{"value": True, **market}]
            fields["exemption"] = "true"
        elif _gtin_valid(d.gtin_type, d.gtin):
            attrs["externally_assigned_product_identifier"] = [{"type": d.gtin_type, "value": d.gtin, **market}]
            fields["gtin"] = d.gtin
        else:
            blockers.append("请填有效的 UPC、EAN 或 GTIN，或确认品牌已获豁免")
        attrs["condition_type"] = [{"value": "new_new", **market}]
        fields["condition"] = "new_new"
        if d.brand:
            attrs["brand"] = [{"value": d.brand, "language_tag": lang, **market}]
            fields["brand"] = d.brand
    for key, text in (("item_name", d.name), ("product_description", d.description), ("generic_keyword", d.keywords)):
        if text:
            attrs[key] = [{"value": text, "language_tag": lang, **market}]
            fields[key] = text
    bullets = [b.strip() for b in d.bullets if b.strip()]
    if any(len(b) > 1000 for b in bullets):
        raise ServiceError(422, "单条卖点请控制在 1000 字内")
    if bullets:
        attrs["bullet_point"] = [{"value": text, "language_tag": lang, **market} for text in bullets]
        fields.update({f"bullet_{i+1}": text for i, text in enumerate(bullets)})
    if d.price is not None:
        attrs["purchasable_offer"] = [{**market, "currency": currency,
                                       "our_price": [{"schedule": [{"value_with_tax": float(d.price)}]}]}]
        fields["price"] = str(d.price)
    if d.stock is not None:
        attrs["fulfillment_availability"] = [{"fulfillment_channel_code": "DEFAULT", "quantity": d.stock}]
        fields["stock"] = str(d.stock)
    for i, uri in enumerate(media):
        key = "main_product_image_locator" if i == 0 else f"other_product_image_locator_{i}"
        attrs[key] = [{"media_location": uri, **market}]
    if d.intent == "edit":
        selected = set(d.change)
        if not selected or not selected <= EDIT.keys() or not selected <= attrs.keys() or d.extra:
            blockers.append("编辑时须勾选要替换的字段并填写新值，不能附加其他属性")
        attrs = {k: v for k, v in attrs.items() if k in selected}
        mapping = {"price": "purchasable_offer", "stock": "fulfillment_availability"}
        fields = {k: v for k, v in fields.items()
                  if ("bullet_point" if k.startswith("bullet_") else mapping.get(k, k)) in selected}
    elif d.extra:
        if len(ledger.dump(d.extra)) > 48000:
            raise ServiceError(422, "附加属性过长")
        for k, values in d.extra.items():
            if (k in RESERVED or "image_locator" in k or not re.fullmatch("[a-z0-9_]{1,120}", k)
                    or not values or not all(values)):
                raise ServiceError(422, f"附加属性 {k} 与表单冲突或格式无效")
            attrs[k] = values
    return attrs, fields


def _images(row, d, public, blockers):
    ids = [] if d.intent == "edit" and "main_product_image_locator" not in d.change else d.images
    if d.intent == "edit" and len(ids) > 1:
        blockers.append("编辑主图时请只选一张")
    if public and ids and not assets.origin():
        blockers.append("请配置工作台公网地址 IVYEA_OPS_PUBLIC_URL，供亚马逊限时取图")
        return [], []
    gallery = _gallery(row)
    keys, urls = [], []
    if len(ids) != len(set(ids)) or any(i < 0 or i >= len(gallery) for i in ids):
        raise ServiceError(422, "请重新选择当前项目的成图")
    for pos, i in enumerate(ids):
        key = assets.issue(row["id"], gallery[i], public=public, main=pos == 0)
        keys.append(key)
        urls.append(assets.origin() + "/api/listing-media/" + key if public else f"电脑下载 · 图 {i+1}")
    return keys, urls


def preview(pid, d: Draft, actor):
    row = projects.get_project(pid)
    site = _site(row)
    target, why = channels.official(channels.amazon(), d.sid, country=site)
    route = channels.choose("listing", {"sp": why, "desk": channels.desktop(d.node_id, d.app)})
    official = route["channel"] == "sp"
    blockers = []
    if not route["channel"]:
        blockers.append("请连接亚马逊或配对一台支持表单的电脑")
    if not official and not d.shop:
        blockers.append("请填写页面显示的店铺名称，电脑会先核对店铺")
    if not official and d.extra:
        blockers.append("桌面通道无法安全映射自定义属性，请在目标页面补充后人工核对")
    keys, media = _images(row, d, official, blockers) if route["channel"] else ([], [])
    attrs, fields = _pack(d, site, target.get("marketplace_id", site), media, blockers)
    params = {"intent": d.intent, "sku": d.sku, "product_type": d.product_type, "attributes": attrs}
    validation, definition_data = {}, {}
    if official and not blockers:
        try:
            if d.intent == "create":
                definition_data = channels.call("listing.definition", target, {"product_type": d.product_type})
                missing = sorted(set(definition_data["required"]) - attrs.keys())
                if missing:
                    blockers.append("商品类型还需要 " + "、".join(missing))
                unknown = set(d.extra) - {r["key"] for r in definition_data["fields"]}
                if unknown:
                    blockers.append("商品类型未定义 " + "、".join(sorted(unknown)))
            if not blockers:
                validation = channels.call("listing.preview", target, params)
                if not validation.get("preview"):
                    blockers.append("未通过亚马逊预校验，请查看问题列表")
                else:
                    params["preview"] = validation["preview"]
        except ServiceError as exc:
            blockers.append(str(exc))
    label = "新建" if d.intent == "create" else "修改"
    payload = {"title": f"{label}商品 · {site} · {d.sku}", "link": f"/listing?project={pid}&step=publish",
               "confirm_text": d.sku, "project_revision": _revision(row), "site": site,
               "target": target if official else {}, "route": route, "node_id": d.node_id, "app": d.app,
               "params": params, "validation": validation, "blockers": blockers,
               "version": definition_data.get("version"), "draft": d.model_dump(mode="json"), "images": keys}
    if keys:
        payload["main_image_check"] = "white-border-v1"
    if not official:
        payload["packet"] = {"template": "seller.listing" if d.app == "seller_central" else "lingxing.listing",
                             "fields": fields, "images": keys, "shop": d.shop, "site": site,
                             "intent": d.intent, "sku": d.sku}
    subject = ledger.digest([site, target.get("seller_id") if official else d.shop, d.sku])
    return ledger.save("listing", pid, actor, subject, payload, not blockers)


def submit(pid, oid, actor, confirmation):
    order = ledger.get(oid, "listing", pid)
    p = order["payload"]
    if _revision(projects.get_project(pid)) != p["project_revision"]:
        raise ServiceError(409, "项目内容已变化，请重新预览")
    if p["images"] and p.get("main_image_check") != "white-border-v1":
        raise ServiceError(409, "主图质检规则已更新，请重新预览")
    official = p["route"]["channel"] == "sp"
    if official:
        target, why = channels.official(channels.amazon(), p["target"]["sid"], country=p["site"])
        if why or p["target"] != target:
            raise ServiceError(409, why or "店铺已变更")
        for key in p["images"]:
            assets.load(key, public=True)
    order = ledger.claim(oid, "listing", pid, actor, confirmation)
    try:
        if not official:
            return forms.send(order)
        receipt = channels.call("listing.submit", p["target"], p["params"], ticket=oid, actor=actor)
    except ServiceError as exc:
        return ledger.finish(order, "uncertain" if official else "failed", {"error": str(exc)},
                             follow=180 if official else 0)
    if receipt["status"] == "INVALID":
        return ledger.finish(order, "issues", receipt)
    if receipt["status"] != "ACCEPTED":
        return ledger.finish(order, "uncertain", receipt, follow=180)
    return ledger.finish(order, "accepted", receipt, follow=180)


def _contains(actual, expected):
    """回读允许平台补充额外字段，但每一个预期值都必须出现。"""
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(k in actual and _contains(actual[k], v) for k, v in expected.items())
    if isinstance(expected, list):
        if not isinstance(actual, list):
            return False
        unused = list(actual)
        for value in expected:
            for i, item in enumerate(unused):
                if _contains(item, value):
                    unused.pop(i)
                    break
            else:
                return False
        return True
    return actual == expected


def check(pid, oid):
    order = ledger.get(oid, "listing", pid)
    if order["status"] == "queued":
        return forms.check(order)
    if order["status"] not in ("accepted", "uncertain", "issues", "verified", "processing"):
        raise ServiceError(409, "此工单没有待查的提交")
    p, receipt = order["payload"], dict(order["receipt"])
    if not p["target"]:
        raise ServiceError(409, "桌面任务请在平台核对后登记结果")
    try:
        live = channels.call("listing.status", p["target"], {"sku": p["params"]["sku"]})
    except ServiceError as exc:
        receipt["error"] = str(exc)
        return ledger.finish(order, order["status"], receipt, checked=True,
                             follow=1800 if order["checks"] < 12 else 0)
    receipt.pop("error", None)
    summary = live.get("summary", {})
    issues = live.get("issues", [])
    flags = set(summary.get("status", []))
    missing = [k for k, val in p["params"]["attributes"].items()
               if not _contains(live.get("attributes", {}).get(k), val)]
    receipt.update(summary=summary, live_issues=issues, unverified_fields=missing, exists=live["exists"])
    failed = any(x.get("severity") == "ERROR" or (x.get("enforcements") or {}).get("actions") for x in issues)
    if failed:
        state = "issues"
    elif live["exists"] and not missing and {"BUYABLE", "DISCOVERABLE"} <= flags:
        state = "verified"
    elif order["checks"] >= 12:
        state = "uncertain"
        receipt["error"] = "尚未核实全部字段与可售状态，请在卖家后台核对"
    else:
        state = "processing"
    return ledger.finish(order, state, receipt, checked=True,
                         follow=(86400 if state in {"verified", "issues"} else 900 if state == "processing" else 0))


def reconcile(pid, oid, actor, confirmation, note):
    """人工对账只记录说明。不会把未核实的商品标记为可售。"""
    order = ledger.get(oid, "listing", pid)
    if (order["status"] != "uncertain" or actor != order["actor"] or not note.strip()
            or confirmation != order["payload"]["confirm_text"]):
        raise ServiceError(409, "只有原操作人可以核对待查结果，请输入 SKU 和核对说明")
    return ledger.finish(order, "reconciled", {**order["receipt"], "reconciled_by": actor,
                                               "note": note.strip()}, checked=True)


def restore_preview(pid, oid, actor):
    """用受理前的原值另建预览。仅允许原修改已逐项核实、当前平台内容未再改变的工单。"""
    order = ledger.get(oid, "listing", pid)
    p = order["payload"]
    if order["status"] != "verified" or p["route"]["channel"] != "sp" or p["params"]["intent"] != "edit":
        raise ServiceError(409, "仅支持已核实的官方接口编辑工单")
    before = p["validation"].get("before") or {}
    if set(before) != set(p["params"]["attributes"]) or not all(before.values()):
        raise ServiceError(409, "缺少完整原值，不能一键恢复")
    row = projects.get_project(pid)
    target, why = channels.official(channels.amazon(), p["target"]["sid"], country=_site(row))
    if why or target != p["target"]:
        raise ServiceError(409, why or "店铺已变化")
    params = {**p["params"], "attributes": before}
    params.pop("preview", None)
    validation = channels.call("listing.preview", target, params)
    if not _contains(validation.get("before"), p["params"]["attributes"]):
        raise ServiceError(409, "平台内容已发生其他修改，不能覆盖，请重新核对")
    if not validation.get("preview"):
        raise ServiceError(409, "原值未通过当前平台预校验")
    params["preview"] = validation["preview"]
    payload = {**p, "title": f"恢复原值 · {p['site']} · {params['sku']}", "restores": oid,
               "project_revision": _revision(row), "params": params, "validation": validation, "images": []}
    return ledger.save("listing", pid, actor, order["subject"], payload, True)
