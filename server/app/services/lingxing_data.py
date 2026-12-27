"""领星 read-data layer: a config-driven dataset registry + local cache.

The 浏览/分析 panels are driven by :data:`READ_DATASETS` — each entry maps a
friendly dataset key to a real OpenAPI read route, its parameter schema (for the
UI form), and the columns worth showing. Fetches go through the gateway
(:func:`lingxing_service.call_openapi_read`, so master-switch + rate-limit +
audit all apply) and are cached in ``lingxing_cache`` to respect the API rate
limit and make repeat views instant.

Adding a dataset = one registry entry; no panel code changes.
"""
from __future__ import annotations

import hashlib
import logging
import json
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from app.services import lingxing_service as _gw

logger = logging.getLogger("ivyea.services.lingxing_data")

# Default cache freshness (seconds). Panels can force-refresh.
_DEFAULT_TTL_S = 1800


def _col(key: str, label: str) -> Dict[str, str]:
    return {"key": key, "label": label}


def _promo_dataset(key: str, label: str, route: str, *,
                   extra_columns: List[Dict[str, str]],
                   hint: str = "") -> Dict[str, Any]:
    """四个促销活动列表接口共用的规格（形状完全一致，只有返回字段不同）。

    窗口默认「过去 30 天 ~ 未来 60 天」：倒计时要看的是**还没结束**的活动，
    但已经开始的活动其 start_date 在过去，所以窗口必须两头都留。
    领星限制单次查询跨度 ≤90 天，30+60=90 正好贴着上限。
    """
    return {
        "label": f"促销·{label}", "group": "促销", "route": route, "method": "POST",
        "params": [
            {"name": "start_date", "type": "date", "default": "-30d", "label": "活动起(≤90天跨度)"},
            {"name": "end_date", "type": "date", "default": "+60d", "label": "活动止"},
            {"name": "sids", "type": "sids", "label": "店铺SID(逗号分隔,可空=全部)"},
            {"name": "length", "type": "int", "default": 200}, {"name": "offset", "type": "int", "default": 0},
        ],
        "columns": [_col("promotion_id", "活动ID"), _col("name", "名称"),
                    _col("origin_status", "平台状态"),
                    _col("promotion_start_time", "开始"), _col("promotion_end_time", "结束"),
                    *extra_columns,
                    _col("sales_amount", "销售额"), _col("sales_volume", "销量"),
                    _col("last_sync_time", "最后同步")],
        "hint": hint,
        "promo_kind": key,
    }


# dataset key -> spec. ``params`` types: string|int|date|sids/ints (csv→list[int]).
# ``date`` defaults accept relative tokens like "-1d"/"-7d" resolved at call time.
READ_DATASETS: Dict[str, Dict[str, Any]] = {
    "sellers": {
        "label": "店铺列表", "group": "基础", "route": "/erp/sc/data/seller/lists",
        "method": "GET", "params": [], "row_key": "sid",
        "columns": [_col("sid", "SID"), _col("name", "店铺"), _col("marketplace", "站点"),
                    _col("country", "国家"), _col("seller_id", "SellerID"), _col("region", "区域")],
        "hint": "所有可访问店铺；其它数据集的 sid 来自这里。",
    },
    "fba_stock": {
        "label": "FBA 库存", "group": "库存", "route": "/erp/sc/routing/fba/fbaStock/fbaList",
        "method": "POST",
        "params": [
            {"name": "sid", "required": True, "type": "string", "label": "店铺SID(逗号分隔)"},
            {"name": "length", "type": "int", "default": 50, "label": "条数"},
            {"name": "offset", "type": "int", "default": 0, "label": "偏移"},
        ],
        "columns": [_col("msku", "MSKU"), _col("asin", "ASIN"), _col("product_name", "品名"),
                    _col("afn_fulfillable_quantity", "可售"), _col("total_fulfillable_quantity", "总可用"),
                    _col("afn_inbound_shipped_quantity", "在途"), _col("afn_unsellable_quantity", "不可售")],
    },
    "sp_campaigns": {
        "label": "SP 广告活动", "group": "广告", "route": "/pb/openapi/newad/spCampaigns",
        "method": "POST",
        "params": [
            {"name": "sid", "required": True, "type": "int", "label": "店铺SID"},
            {"name": "state", "type": "string", "label": "状态(enabled/paused/archived)"},
            {"name": "length", "type": "int", "default": 50}, {"name": "offset", "type": "int", "default": 0},
        ],
        "columns": [_col("campaign_id", "活动ID"), _col("name", "活动名"), _col("state", "状态"),
                    _col("daily_budget", "日预算"), _col("targeting_type", "投放")],
        "hint": "广告活动的预算/状态 —— 也是后续受控写操作的前置数据。",
    },
    "sp_adgroups": {
        "label": "SP 广告组", "group": "广告", "route": "/pb/openapi/newad/spAdGroups",
        "method": "POST",
        "params": [
            {"name": "sid", "required": True, "type": "int", "label": "店铺SID"},
            {"name": "state", "type": "string", "label": "状态(enabled/paused/archived)"},
            {"name": "length", "type": "int", "default": 100}, {"name": "offset", "type": "int", "default": 0},
        ],
        "columns": [_col("ad_group_id", "广告组ID"), _col("name", "名称"), _col("default_bid", "默认竞价"),
                    _col("state", "状态"), _col("campaign_id", "活动ID")],
        "hint": "广告组默认竞价 —— 调默认竞价(adgroup_bid)的目标ID与当前值看这里。",
    },
    "sp_keywords": {
        "label": "SP 关键词", "group": "广告", "route": "/pb/openapi/newad/spKeywords",
        "method": "POST",
        "params": [
            {"name": "sid", "required": True, "type": "int", "label": "店铺SID"},
            {"name": "state", "type": "string", "label": "状态(enabled/paused/archived)"},
            {"name": "length", "type": "int", "default": 100}, {"name": "offset", "type": "int", "default": 0},
        ],
        "columns": [_col("keyword_id", "关键词ID"), _col("keyword_text", "词"), _col("match_type", "匹配"),
                    _col("bid", "竞价"), _col("state", "状态"), _col("campaign_id", "活动ID")],
        "hint": "关键词竞价 —— 调 bid(keyword_bid)的目标ID与当前竞价看这里。",
    },
    "sp_targets": {
        "label": "SP 定向", "group": "广告", "route": "/pb/openapi/newad/spTargets",
        "method": "POST",
        "params": [
            {"name": "sid", "required": True, "type": "int", "label": "店铺SID"},
            {"name": "state", "type": "string", "label": "状态(enabled/paused/archived)"},
            {"name": "length", "type": "int", "default": 100}, {"name": "offset", "type": "int", "default": 0},
        ],
        "columns": [_col("target_id", "定向ID"), _col("bid", "竞价"), _col("state", "状态"),
                    _col("expression", "表达式"), _col("campaign_id", "活动ID")],
        "hint": "定向竞价 —— 调 bid(target_bid)的目标ID与当前竞价看这里。",
    },
    "sp_campaign_report": {
        "label": "SP 活动报表", "group": "广告", "route": "/pb/openapi/newad/spCampaignReports",
        "method": "POST",
        "params": [
            {"name": "sid", "required": True, "type": "int", "label": "店铺SID"},
            {"name": "report_date", "required": True, "type": "date", "default": "-1d", "label": "报表日期"},
            {"name": "length", "type": "int", "default": 50}, {"name": "offset", "type": "int", "default": 0},
        ],
        "columns": [_col("campaign_id", "活动ID"), _col("impressions", "曝光"), _col("clicks", "点击"),
                    _col("cost", "花费"), _col("orders", "订单"), _col("sales", "销售额")],
    },
    "sp_product_ads": {
        "label": "SP 投放商品", "group": "广告", "route": "/pb/openapi/newad/spProductAds",
        "method": "POST",
        "params": [
            {"name": "sid", "required": True, "type": "int", "label": "店铺SID"},
            {"name": "state", "type": "string", "label": "状态"},
            {"name": "length", "type": "int", "default": 200}, {"name": "offset", "type": "int", "default": 0},
        ],
        "columns": [_col("ad_id", "广告ID"), _col("asin", "ASIN"), _col("sku", "SKU"),
                    _col("campaign_id", "活动ID"), _col("ad_group_id", "广告组ID"), _col("state", "状态")],
        "hint": "活动投放的 ASIN —— 用于把活动映射到产品毛利(per-campaign 目标ACOS)。",
    },
    "sp_keyword_report": {
        "label": "SP 关键词报表", "group": "广告", "route": "/pb/openapi/newad/spKeywordReports",
        "method": "POST",
        "params": [
            {"name": "sid", "required": True, "type": "int", "label": "店铺SID"},
            {"name": "report_date", "required": True, "type": "date", "default": "-1d", "label": "报表日期"},
            {"name": "length", "type": "int", "default": 300}, {"name": "offset", "type": "int", "default": 0},
        ],
        "columns": [_col("keyword_id", "关键词ID"), _col("keyword_text", "词"), _col("match_type", "匹配"),
                    _col("impressions", "曝光"), _col("clicks", "点击"), _col("cost", "花费"),
                    _col("orders", "订单"), _col("sales", "销售额")],
        "hint": "关键词级表现 —— 降/加 bid 的依据。",
    },
    "sp_target_report": {
        "label": "SP 定向报表", "group": "广告", "route": "/pb/openapi/newad/spTargetReports",
        "method": "POST",
        "params": [
            {"name": "sid", "required": True, "type": "int", "label": "店铺SID"},
            {"name": "report_date", "required": True, "type": "date", "default": "-1d", "label": "报表日期"},
            {"name": "length", "type": "int", "default": 300}, {"name": "offset", "type": "int", "default": 0},
        ],
        "columns": [_col("target_id", "定向ID"), _col("targeting_expression", "表达式"),
                    _col("impressions", "曝光"), _col("clicks", "点击"), _col("cost", "花费"),
                    _col("orders", "订单"), _col("sales", "销售额")],
        "hint": "定向级表现 —— 定向 bid 的依据。",
    },
    "sp_search_term_report": {
        "label": "SP 搜索词报表", "group": "广告", "route": "/pb/openapi/newad/queryWordReports",
        "method": "POST",
        "params": [
            {"name": "sid", "required": True, "type": "int", "label": "店铺SID"},
            {"name": "report_date", "required": True, "type": "date", "default": "-1d", "label": "报表日期"},
            {"name": "length", "type": "int", "default": 300}, {"name": "offset", "type": "int", "default": 0},
        ],
        "columns": [_col("query", "搜索词"), _col("target_text", "投放词"), _col("match_type", "匹配"),
                    _col("impressions", "曝光"), _col("clicks", "点击"), _col("cost", "花费"),
                    _col("orders", "订单"), _col("sales", "销售额"), _col("campaign_id", "活动ID")],
        "hint": "真实搜索词 —— 否词(高点击0单)与收割(≥3单)的依据。",
    },
    "asin_profit": {
        "label": "ASIN 利润", "group": "财务", "route": "/bd/profit/statistics/open/asin/list",
        "method": "POST",
        "params": [
            {"name": "sids", "type": "sids", "label": "店铺SID(逗号分隔,可空=全部)"},
            {"name": "startDate", "required": True, "type": "date", "default": "-7d", "label": "起始(≤7天跨度)"},
            {"name": "endDate", "required": True, "type": "date", "default": "-1d", "label": "结束"},
            {"name": "length", "type": "int", "default": 50}, {"name": "offset", "type": "int", "default": 0},
        ],
        "columns": [_col("asin", "ASIN"), _col("storeName", "店铺"), _col("totalSalesAmount", "销售额"),
                    _col("totalAdsCost", "广告花费"), _col("grossProfit", "毛利"), _col("grossRate", "毛利率")],
    },
    # --- 统计 ----------------------------------------------------------------
    # 经营分析（BI）的数据来源。字段与限流按 apidoc.lingxing.com《查询产品表现》
    # 2026-11-29 核对：单次跨度 ≤92 天；唯一键 asin+sid；令牌桶容量 1，必须串行，
    # 单店请求之间间隔 ≥1 秒（多店 ≥10 秒）。BI 同步按「每店每天」调。
    "product_performance": {
        "label": "产品表现", "group": "统计", "route": "/bd/productPerformance/openApi/asinList",
        "method": "POST",
        "params": [
            {"name": "sid", "required": True, "type": "string", "label": "店铺SID（单店）"},
            {"name": "start_date", "required": True, "type": "date", "default": "-1d", "label": "开始（≤92天跨度）"},
            {"name": "end_date", "required": True, "type": "date", "default": "-1d", "label": "结束"},
            {"name": "summary_field", "type": "string", "default": "asin", "label": "汇总维度 asin/parent_asin/msku/sku"},
            {"name": "currency_code", "type": "string", "default": "CNY", "label": "折算币种 CNY/USD，空=原币"},
            {"name": "sort_field", "type": "string", "default": "volume"},
            {"name": "sort_type", "type": "string", "default": "desc"},
            {"name": "length", "type": "int", "default": 200}, {"name": "offset", "type": "int", "default": 0},
        ],
        "columns": [_col("item_name", "标题"), _col("volume", "销量"), _col("order_items", "订单"),
                    _col("amount", "销售额"), _col("sessions_total", "Sessions"), _col("cvr", "CVR"),
                    _col("buy_box_percentage", "Buybox"), _col("spend", "广告花费"), _col("acos", "ACOS"),
                    _col("tacos", "TACoS"), _col("predict_gross_profit", "订单毛利"), _col("return_rate", "退款率")],
        "hint": "经营分析的数据源。每行一个 ASIN（同 ASIN 在不同店是不同行）。",
    },
    # --- 促销活动 ------------------------------------------------------------
    # 领星这块数据**不是 API 直连亚马逊拿的**，是「LINGXING助手」浏览器插件抓回
    # 去的（官方原话：需要登录助手保持后台在线）。所以每条记录都带 last_sync_time，
    # 上层必须把新鲜度如实显示出来 —— 插件掉线时倒计时会静静地停在旧值上，
    # 那比没有倒计时更危险。
    #
    # 四个接口形状完全一致（start_date/end_date/sids/offset/length，窗口 ≤90 天），
    # 差别只在返回字段，所以用一个工厂生成。
    "promo_coupon": _promo_dataset(
        "coupon", "优惠券", "/basicOpen/promotionalActivities/coupon/list",
        extra_columns=[_col("discount", "折扣"), _col("budget", "预算"), _col("cost", "已花"),
                       _col("draw_quantity", "领取"), _col("exchange_quantity", "兑换")],
        hint="优惠券活动：起止时间用于倒计时，budget/cost 用于预算耗尽预警。",
    ),
    "promo_seckill": _promo_dataset(
        "seckill", "秒杀(BD/LD)", "/basicOpen/promotionalActivities/secKill/list",
        extra_columns=[_col("promotion_type", "类型"), _col("product_quantity", "商品数"),
                       _col("seckill_fee", "秒杀费"), _col("sold_rate", "售出率"),
                       _col("page_view", "浏览量")],
        hint="秒杀：promotion_type 1=Best Deal 2=Lightning Deal。",
    ),
    "promo_manage": _promo_dataset(
        "manage", "管理促销", "/basicOpen/promotionalActivities/manage/list",
        extra_columns=[_col("promotion_type", "类型"), _col("product_quantity", "商品数")],
        hint="管理促销。注意路由里的 manage 是业务名词不是动词 —— 读写判定见 "
             "lingxing_openapi.classify_route 的注释。",
    ),
    "promo_vip_discount": _promo_dataset(
        "vip_discount", "会员/Prime 折扣", "/basicOpen/promotionalActivities/vipDiscount/list",
        extra_columns=[_col("customer_target", "面向人群"), _col("product_quantity", "商品数")],
        hint="Prime 专享折扣 / 会员折扣。",
    ),
    "promo_listing": {
        "label": "ASIN 维度促销", "group": "促销", "route": "/basicOpen/promotion/listingList",
        "method": "POST",
        "params": [
            {"name": "site_date", "required": True, "type": "date", "default": "0d", "label": "站点日期"},
            {"name": "start_time", "type": "date", "default": "-30d", "label": "活动起(≤90天跨度)"},
            {"name": "end_time", "type": "date", "default": "+60d", "label": "活动止"},
            {"name": "sids", "type": "sids", "label": "店铺SID(逗号分隔,可空=全部)"},
            {"name": "status", "type": "ints", "default": "0,1,2,3", "label": "促销状态(0其他 1进行中 2已过期 3未开始)"},
            {"name": "product_status", "type": "ints", "default": "1", "label": "商品状态(-1删除 0停售 1在售)"},
            {"name": "promotion_category", "type": "ints", "default": "1,2,3,4",
             "label": "促销类型(1券 2秒杀 3管理促销 4会员折扣)"},
            {"name": "length", "type": "int", "default": 200}, {"name": "offset", "type": "int", "default": 0},
        ],
        "columns": [_col("asin", "ASIN"), _col("item_name", "标题"), _col("seller_sku", "MSKU"),
                    _col("store_name", "店铺"), _col("sales_price", "优惠价"),
                    _col("afn_fulfillable_quantity", "FBA可售")],
        "hint": "**按 ASIN** 列促销窗口（promotion_list 里带每条促销的起止时间与类型）—— "
                "「哪个 ASIN 的券要结束了」只能从这里拿，活动列表接口不带 ASIN。",
    },
    # --- 广告·小时级 ----------------------------------------------------------
    # 亚马逊后台看小时数据很难受，这是驾驶舱「比后台好用」的底牌之一。
    # 代价：一次调用只能取**一个活动**一天的 24 个点，撞限流很快 ——
    # 只能后台同步进缓存，绝不能让页面直连。
    "sp_campaign_hour": {
        "label": "SP 活动小时数据", "group": "广告", "route": "/pb/openapi/newad/spCampaignHourData",
        "method": "POST",
        "params": [
            {"name": "sid", "required": True, "type": "int", "label": "店铺SID（路由）"},
            {"name": "report_date", "required": True, "type": "date", "default": "0d", "label": "报表日期(近60天)"},
            {"name": "campaign_id", "required": True, "type": "int", "label": "广告活动ID"},
        ],
        "columns": [_col("hour", "小时"), _col("impressions", "曝光"), _col("clicks", "点击"),
                    _col("cost", "花费"), _col("orders", "订单"), _col("sales", "销售额"),
                    _col("acos", "ACOS"), _col("cpc", "CPC")],
        "hint": "单个活动当天 24 小时的曲线。按活动逐个取，注意限流。",
    },
}


def catalog() -> List[Dict[str, Any]]:
    """Registry view for the UI (key/label/group/params/columns/hint)."""
    out = []
    for key, d in READ_DATASETS.items():
        out.append({
            "key": key, "label": d["label"], "group": d.get("group", ""),
            "params": d.get("params", []), "columns": d.get("columns", []),
            "hint": d.get("hint", ""), "method": d["method"],
        })
    return out


def _resolve_date(token: Any) -> Any:
    """Resolve relative date tokens like '-1d'/'-7d'/'0d' to YYYY-MM-DD."""
    if not isinstance(token, str) or not token:
        return token
    t = token.strip()
    if t.endswith("d") and (t[:-1].lstrip("+-").isdigit()):
        days = int(t[:-1].lstrip("+"))
        if t.startswith("-"):
            days = -abs(days)
        return (datetime.now(timezone.utc) + timedelta(days=days)).strftime("%Y-%m-%d")
    return token


def _coerce(spec_params: List[Dict[str, Any]], given: Dict[str, Any]) -> Dict[str, Any]:
    """Validate + coerce user params against the dataset schema; fill defaults."""
    out: Dict[str, Any] = {}
    for p in spec_params:
        name, typ = p["name"], p.get("type", "string")
        val = given.get(name, p.get("default"))
        if typ == "date":
            val = _resolve_date(val)
        if val in (None, ""):
            if p.get("required"):
                raise ValueError(f"缺少必填参数: {name}（{p.get('label', name)}）")
            continue
        if typ == "int":
            try:
                val = int(val)
            except (TypeError, ValueError):
                raise ValueError(f"参数 {name} 需为整数")
        elif typ in ("sids", "ints"):
            if typ == "sids":
                from app.services.bi.ownership import parse_sids
                val = parse_sids(val)
                if not val or any(sid < 1 for sid in val):
                    raise ValueError("请核对 API 店铺范围")
            elif isinstance(val, str):
                val = [int(x) for x in val.replace("，", ",").split(",") if x.strip().isdigit()]
            elif isinstance(val, list):
                val = [int(x) for x in val]
        out[name] = val
    return out


def _params_hash(dataset: str, params: Dict[str, Any]) -> str:
    raw = dataset + "|" + json.dumps(params, sort_keys=True, ensure_ascii=False, default=str)
    # 多个领星账号时，同一组参数（比如不带 sid 的店铺列表）的结果取决于启用了哪些账号 ——
    # 把账号集合算进缓存键，加 / 停用账号后不会读到旧的合并结果。只有主账号时哈希和以前一样。
    from app.services import store_accounts as _accts
    if _accts.is_multi():
        raw += "|accts=" + ",".join(a.id for a in _accts.active())
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def invalidate(dataset: str) -> int:
    """删掉一个数据集的全部缓存（加 / 删领星账号后店铺清单要立刻重拉）。返回删掉的行数。"""
    try:
        conn = _gw.connect()
        try:
            cur = conn.execute("DELETE FROM lingxing_cache WHERE dataset=?", (dataset,))
            conn.commit()
            return cur.rowcount or 0
        finally:
            conn.close()
    except Exception:
        logger.debug("invalidate(%s) 失败（旁路，已忽略）", dataset, exc_info=True)
        return 0


_AD_DATASETS = frozenset(k for k in READ_DATASETS if k.startswith("sp_"))
_REPORT_DATASETS = _AD_DATASETS | {"asin_profit", "product_performance", "fba_stock"}


def _cache_scope(dataset=""):
    # 保持既有参数哈希契约，载荷另绑当前启用的账号、号段和凭据版本。
    from app.services.bi import ownership
    scopes = ownership.identities()
    if not scopes or scopes == {0: "offline"}:
        return ""
    if dataset in _REPORT_DATASETS:
        roster = latest_cached("sellers") or {}
        fields = ("sid", "erp_account", "seller_id", "seller_account_id", "country", "marketplace_id", "name")
        stores = sorted(tuple(str(r.get(k) or "") for k in fields)
                        for r in roster.get("rows") or [] if isinstance(r, dict))
        return ownership.digest(["account-envelopes-v2", scopes, stores])
    return ownership.digest(scopes)


def _cached_payload(text, scope, page_anchor=""):
    if not scope:
        return None
    value = json.loads(text)
    if not isinstance(value, dict) or value.get("scope") != scope:
        return None
    # 不使用其他同步轮次的旧后续页，即使请求参数和上报行数完全相同。
    if page_anchor and value.get("page_anchor") != page_anchor:
        return None
    return value.get("payload")


def _cache_get(dataset: str, ph: str, ttl: int, scope: str, page_anchor="") -> Optional[Dict[str, Any]]:
    try:
        conn = _gw.connect()
        try:
            cur = conn.execute(
                "SELECT payload_json, synced_at FROM lingxing_cache WHERE dataset=? AND params_hash=?",
                (dataset, ph))
            row = cur.fetchone()
        finally:
            conn.close()
    except Exception:
        return None
    if not row:
        return None
    payload_json, synced_at = row
    try:
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(synced_at)).total_seconds()
    except Exception:
        age = ttl + 1
    if age > ttl:
        return None
    try:
        payload = _cached_payload(payload_json, scope, page_anchor)
        if payload is not None:
            return {"payload": payload, "synced_at": synced_at}
        return None
    except Exception:
        return None


def _cache_put(dataset: str, ph: str, params: Dict[str, Any], payload: Any, *, partial_rows=None):
    """返回取数时间和可选缓存警告。对比和替换在同一写事务内。"""
    ts = datetime.now(timezone.utc).isoformat()
    try:
        conn = _gw.connect()
        try:
            if partial_rows is not None:
                from app.services.report_currency import improves_partial_page
                conn.execute("BEGIN IMMEDIATE")
                previous = conn.execute(
                    "SELECT payload_json FROM lingxing_cache WHERE dataset=? AND params_hash=?",
                    (dataset, ph)).fetchone()
                if previous:
                    before = _cached_payload(previous[0], payload["scope"])
                    if before is not None and not improves_partial_page(
                            dataset, _report_rows(dataset, before), partial_rows):
                        return ts, "字段缺失或异常，已保留原始缓存"
            conn.execute(
                "INSERT OR REPLACE INTO lingxing_cache "
                "(dataset, params_hash, params_json, payload_json, synced_at) VALUES (?,?,?,?,?)",
                (dataset, ph, json.dumps(params, ensure_ascii=False, default=str),
                 json.dumps(payload, ensure_ascii=False, default=str), ts))
            conn.commit()
        finally:
            conn.close()
    except Exception:
        logger.warning("领星缓存未确认写入，须核对存储状态")
        return ts, "缓存未确认写入，请核对存储状态"
    return ts, ""


def _extract_rows(payload: Any) -> Any:
    """Best-effort pull of the row list from a LingXing response envelope."""
    if isinstance(payload, dict):
        data = payload.get("data")
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            for k in ("list", "records", "rows", "items"):
                if isinstance(data.get(k), list):
                    return data[k]
            return data
        return data
    return payload


def _reported_total(payload, dataset=""):
    # seller/lists 不接受分页。仅单账号成功直列中的占位零不提供总数证据。
    # 保留原始信封，不能用此规则改写分页报表、部分回包或多账号合并结果。
    if (dataset == "sellers" and isinstance(payload, dict)
            and str(payload.get("code")) == "0" and payload.get("success", True) is True
            and type(payload.get("total")) is int and payload["total"] == 0
            and not any(payload.get(k) for k in ("error", "errors", "partial", "stale", "_account_errors"))
            and not payload.keys() & {"totalCount", "total_count", "page", "pageSize", "page_size",
                                      "page_no", "offset", "length", "limit", "has_more", "hasMore", "next", "cursor"}
            and isinstance(payload.get("data"), list) and payload["data"]):
        from app.services.store_accounts import SID_SPAN, is_multi
        ids = [str(row.get("sid")) for row in payload["data"] if isinstance(row, dict) and "erp_account" not in row]
        if (len(set(ids)) == len(payload["data"]) and not is_multi()
                and all(s.isascii() and s.isdigit() and len(s) <= 8 and not s.startswith("0")
                        and 0 < int(s) < SID_SPAN for s in ids)):
            return None
    if not isinstance(payload, dict):
        return None
    data = payload.get("data")
    for obj in (data, payload):
        if isinstance(obj, dict):
            for k in ("total", "totalCount", "total_count"):
                if str(obj.get(k)).isdigit():
                    return int(obj[k])
    return None


def _report_rows(dataset, payload):
    """缓存保留原始响应。每次读取时重新核对明确的报表币种，不把请求参数当返回值。"""
    rows = _extract_rows(payload)
    if dataset.startswith("promo_"):
        from app.services.report_currency import promotion_shape
        promotion_shape(payload)
    if dataset not in _REPORT_DATASETS or not isinstance(rows, list):
        return rows
    from app.services.report_currency import declared
    headers = (payload, payload.get("data")) if isinstance(payload, dict) else ()
    if len(headers) > 1 and isinstance(headers[1], dict) and any(
            headers[1].get(k) for k in ("stale", "partial", "errors", "_account_errors")):
        raise ValueError("报表数据不完整，已保留原缓存")
    codes = {declared(h) for h in headers if isinstance(h, dict)} - {""}
    if len(codes) > 1:
        raise ValueError("报表币种声明冲突，已保留原缓存")
    code = next(iter(codes), "")
    checked = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("报表行格式异常，已保留原缓存")
        own = declared(row)
        if own and code and code != own:
            raise ValueError("报表与行币种冲突，已保留原缓存")
        checked.append({**row, "currency": code} if code and not own else row)
    return checked


def latest_cached(dataset: str, match: Optional[Any] = None, *, page_anchor="") -> Optional[Dict[str, Any]]:
    """这个数据集**最近一次**成功拉到的缓存，不看 TTL。

    给「连不上领星时也要有东西看」用：凭证失效期间，利润 / 库存页显示最后一次的
    真实数据并标明日期，比一片空白有用得多 —— 但调用方**必须**把 synced_at 和
    失败原因一起显示出来，不能让旧数据冒充新数据。

    ``match(params) -> bool`` 用来挑参数：带相对日期的数据集（利润是「过去 7 天」）
    每天的参数哈希都不同，只能按参数内容挑，不能按哈希查。
    返回 ``{rows, synced_at, params}`` 或 None。
    """
    try:
        conn = _gw.connect()
        try:
            cur = conn.execute(
                "SELECT params_json, payload_json, synced_at FROM lingxing_cache "
                "WHERE dataset=? ORDER BY synced_at DESC LIMIT 500", (dataset,))
            rows = cur.fetchall()
        finally:
            conn.close()
    except Exception:
        logger.debug("latest_cached(%s) 读缓存失败", dataset, exc_info=True)
        return None
    scope = _cache_scope(dataset)
    for params_json, payload_json, synced_at in rows:
        try:
            params = json.loads(params_json or "{}")
            if match is not None and not match(params):
                continue
            payload = _cached_payload(payload_json, scope, page_anchor)
            if payload is None:
                continue
            _check_store_rows(dataset, params, payload)
            verified = _report_rows(dataset, payload)
        except Exception:
            continue
        if scope != _cache_scope(dataset):
            return None
        return {**_field_quality(dataset, verified), "total": _reported_total(payload, dataset), "rows": verified, "synced_at": synced_at, "params": params}
    return None


def _check_store_fields(fields, sid, meta):
    from app.services.bi import ownership
    actual = ownership.site(fields)
    if actual and actual != ownership.site(meta):
        raise ValueError("报表站点归属不符，已保留原缓存")
    if "sid" in fields and str(fields["sid"]) != sid:
        raise ValueError("报表明细店铺归属冲突，已保留原缓存")
    if "erp_account" in fields and fields["erp_account"] != (meta.get("erp_account") or "main"):
        raise ValueError("报表账号归属不符，已保留原缓存")
    if any(k in fields and str(fields[k]) != str(meta.get(k)) for k in ("seller_id", "seller_account_id")):
        raise ValueError("报表卖家归属不符，已保留原缓存")


def _check_store_rows(dataset, params, payload):
    """全店和显式选店采用相同的核对口径，不把省略 sids 当成免检。"""
    if dataset not in _REPORT_DATASETS:
        return
    from app.services.report_currency import validated_total
    nested = payload.get("data") if isinstance(payload, dict) else None
    # fbaList 的成功响应有两层 total。外层零仅在内层声明总数且页长相符时是占位。
    # 直接校验原数据的副本，不改变已留存的供应商信封。
    if (dataset == "fba_stock" and isinstance(nested, dict) and str(payload.get("code")) == "0"
            and payload.get("success", True) is True and type(payload.get("total")) is int
            and payload["total"] == 0 and type(nested.get("total")) is int and nested["total"] > 0
            and isinstance(nested.get("list"), list) and not nested.keys() & {"items", "rows", "records"}
            and not any(h.get(k) for h in (nested, payload)
                        for k in ("partial", "stale", "error", "errors", "_account_errors"))):
        validated_total({k: v for k, v in payload.items() if k != "total"})
        offset, length = params.get("offset", 0), params.get("length", 50)
        expected = min(length, max(0, nested["total"] - offset))
        if offset < 0 or length <= 0 or len(nested["list"]) != expected:
            raise ValueError("库存分页与报表总数不符，已保留原缓存")
    else:
        validated_total(payload)
    if dataset in _AD_DATASETS:
        sid = str(params.get("sid") or "")
        roster = latest_cached("sellers") or {}
        members = roster.get("rows") or []
        matches = [r for r in members if isinstance(r, dict) and str(r.get("sid")) == sid]
        if not sid or (roster and (len(matches) != 1 or roster.get("total") not in (None, len(members)))):
            raise ValueError("广告店铺未能唯一匹配授权清单")
        rows = _extract_rows(payload)
        if not isinstance(rows, list):
            raise ValueError("广告报表格式异常，已保留原缓存")
        headers = [payload, payload.get("data")] if isinstance(payload, dict) else []
        for item in [*headers, *rows]:
            if isinstance(item, dict):
                _check_store_fields(item, sid, matches[0] if matches else {})
                for k in ("report_date", "campaign_id"):
                    if k in params and k in item and str(item[k]) != str(params[k]):
                        raise ValueError("广告报表日期或活动冲突，已保留原缓存")
        return
    selected = params.get("sids") or str(params.get("sid") or "").split(",")
    allowed = {str(item).strip() for item in selected if item}
    if dataset in ("fba_stock", "asin_profit"):
        rows = _extract_rows(payload)
        if not isinstance(rows, list):
            raise ValueError("店铺报表格式异常，已保留原缓存")
        roster = latest_cached("sellers")
        members = (roster or {}).get("rows") or []
        stores = {str(r["sid"]): r for r in members if isinstance(r, dict) and "sid" in r}
        if roster and (len(stores) != len(members) or roster.get("total") not in (None, len(stores))):
            raise ValueError("授权清单不完整或店铺编号重复，已保留原缓存")
        if dataset == "asin_profit" and "sids" not in params:
            if not roster:
                raise ValueError("请先核对全部已授权店铺，已保留原缓存")
            allowed = set(stores)
        if roster and not allowed.issubset(stores):
            raise ValueError("部分店铺不在授权范围，已保留原缓存")
        headers = [payload, payload.get("data")] if isinstance(payload, dict) else []
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError("报表店铺归属缺失，已保留原缓存")
            sid = str(row.get("sid") or "")
            if dataset == "asin_profit" and not sid and row.get("storeName"):
                matches = [s for s, meta in stores.items() if meta.get("name") == row["storeName"]]
                if len(matches) == 1:
                    sid = matches[0]
            if sid not in allowed:
                raise ValueError("报表店铺归属缺失或冲突，已保留原缓存")
            meta = stores.get(sid, {})
            for header in headers:
                if isinstance(header, dict):
                    _check_store_fields(header, sid, meta)
            work = [row]
            while work:
                nested = work.pop()
                if isinstance(nested, dict):
                    _check_store_fields(nested, sid, meta)
                    work.extend(v for v in nested.values() if isinstance(v, (list, dict)))
                elif isinstance(nested, list):
                    work.extend(nested)
    stack = [payload]
    while stack:
        current = stack.pop()
        if isinstance(current, dict):
            if "sid" in current and str(current["sid"]).strip() not in allowed:
                raise ValueError("报表店铺归属冲突，已保留原缓存")
            stack.extend(v for v in current.values() if isinstance(v, (dict, list)))
        elif isinstance(current, list):
            stack.extend(current)


def _field_quality(dataset, rows):
    if dataset in _REPORT_DATASETS and isinstance(rows, list):
        from app.services.report_currency import cache_gaps
        gaps = cache_gaps(dataset, rows)
        if gaps:
            return {"metric_quality": "partial", "missing_or_invalid": gaps}
    return {}


async def fetch_dataset(dataset: str, params: Optional[Dict[str, Any]] = None, *,
                        force: bool = False, ttl: Optional[int] = None,
                        caller: str = "panel", page_anchor: str = "") -> Dict[str, Any]:
    """Resolve params → serve fresh cache or call the gateway → cache → return.

    Returns ``{dataset, rows, count, synced_at, cached, params}``.
    """
    spec = READ_DATASETS.get(dataset)
    if not spec:
        raise ValueError(f"未知数据集: {dataset}")
    given = params or {}
    if dataset == "asin_profit" and given.get("sid") not in (None, ""):
        if given.get("sids") not in (None, ""):
            raise ValueError("请仅用 sids 指定利润报表店铺范围")
        given = {**given, "sids": given["sid"]}
    resolved = _coerce(spec.get("params", []), given)
    if dataset in ("fba_stock", "product_performance"):
        from app.services.bi.ownership import parse_sids
        ids = parse_sids(resolved["sid"])
        if not ids or any(i < 1 for i in ids) or (dataset == "product_performance" and len(ids) != 1):
            raise ValueError("请核对店铺编号")
    if dataset == "asin_profit" and "sids" not in resolved and latest_cached("sellers") is None:
        # 首次从数据面板查全店时先取得列表，不将请求本身当作授权依据。
        roster = await fetch_dataset("sellers", force=True, caller=caller)
        if roster.get("partial") or not isinstance(roster.get("rows"), list):
            raise ValueError("未能核对当前账号的全部店铺")
    scope = _cache_scope(dataset)
    ph = _params_hash(dataset, resolved)
    ttl = _DEFAULT_TTL_S if ttl is None else ttl

    if not force:
        hit = _cache_get(dataset, ph, ttl, scope, page_anchor)
        if hit is not None:
            _check_store_rows(dataset, resolved, hit["payload"])
            rows = _report_rows(dataset, hit["payload"])
            if scope != _cache_scope(dataset):
                raise _gw.LingXingError("领星授权账号已变化，未使用该次缓存")
            return {**_field_quality(dataset, rows), "dataset": dataset, "rows": rows,
                    "count": len(rows) if isinstance(rows, list) else None,
                    "total": _reported_total(hit["payload"], dataset), "synced_at": hit["synced_at"], "cached": True, "params": resolved}

    payload = await _gw.call_openapi_read(spec["route"], resolved,
                                          method=spec["method"], caller=caller)
    if scope != _cache_scope(dataset):
        raise _gw.LingXingError("领星授权账号已变化，未使用该次响应")
    _check_store_rows(dataset, resolved, payload)
    rows = _report_rows(dataset, payload)
    if scope != _cache_scope(dataset):
        raise _gw.LingXingError("领星授权账号已变化，未使用该次响应")
    errors = (payload.get("_account_errors") or payload.get("errors")) if isinstance(payload, dict) else None
    if errors or (isinstance(payload, dict) and (payload.get("partial") or payload.get("stale"))):
        return {"dataset": dataset, "rows": rows, "errors": errors, "partial": True,
                "cached": False, "params": resolved, "synced_at": "", "total": _reported_total(payload, dataset)}
    quality = _field_quality(dataset, rows)
    synced_at, warning = _cache_put(
        dataset, ph, resolved, {"scope": scope, "payload": payload, "page_anchor": page_anchor},
        partial_rows=rows if quality else None)
    if scope != _cache_scope(dataset):
        raise _gw.LingXingError("领星授权账号已变化，未使用该次响应")
    if warning:
        quality["cache_warning"] = warning
    return {**quality, "dataset": dataset, "rows": rows,
            "count": len(rows) if isinstance(rows, list) else None,
            "total": _reported_total(payload, dataset), "synced_at": synced_at, "cached": False, "params": resolved}
