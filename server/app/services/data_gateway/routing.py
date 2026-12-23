"""能力和口径的登记表。每次查询只交给一个支持该能力的已启用来源。"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.core.errors import ServiceError

ASIN = "home_asin_pulse"
KEYWORD = "home_keyword_pulse"
SHOP = "lingxing_item"
LX = "web:lingxing"
BRIDGE = "rest:lingxing"


@dataclass(frozen=True)
class Capability:
    label: str
    kind: str
    method: str
    days: int
    definition: str


CATALOG = {
    "product_detail": Capability("商品详情", "asin", ASIN, 3, "指定站点单个 ASIN 的商品卡片，空项表示来源未提供"),
    "monthly_sales": Capability("月销量", "asin", ASIN, 7, "来源提供的月销量估算，非订单结算数据"),
    "search_volume": Capability("月搜索量", "keyword", KEYWORD, 30, "指定站点完整关键词的月搜索量，非广告曝光量"),
    SHOP: Capability("领星店铺商品", "asin", SHOP, 1, "单店铺、单个 ASIN 的一条 MSKU 记录，库存和销量以取数时为准"),
    ASIN: Capability("ASIN 监控卡片", "asin", ASIN, 3, "单个 ASIN 的商品卡片"),
    KEYWORD: Capability("关键词监控卡片", "keyword", KEYWORD, 30, "单个关键词详情和来源提供的趋势"),
    "asin_pipeline": Capability("ASIN 采集", "asin", "asin_pipeline", 3, "报告所需的 ASIN 采集包"),
    "keyword_pipeline": Capability("关键词采集", "keyword", "keyword_pipeline", 7, "报告所需的关键词采集包"),
    "home_keyword_extends": Capability("拓展词", "keyword", "home_keyword_extends", 7, "基于输入词扩展的相关词"),
    "home_keyword_purchase_evidence": Capability(
        "购买佐证", "keyword", "home_keyword_purchase_evidence", 7, "来源提供的购买指标"
    ),
    "home_category": Capability("类目大盘", "keyword", "home_category", 3, "类目样本及汇总"),
    "home_market_metrics": Capability(
        "市场指标", "keyword", "home_market_metrics", 1, "关键词对应市场的汇总指标"
    ),
    "home_keyword_trend_series": Capability(
        "搜索趋势", "keyword", "home_keyword_trend_series", 30, "日期与搜索量序列"
    ),
    "home_product_trend_series": Capability("销量趋势", "asin", "home_product_trend_series", 1, "日期与销量序列"),
    "home_market_sales_series": Capability(
        "市场销量", "keyword", "home_market_sales_series", 7, "日期与市场销售量序列"
    ),
}
WEB = {"web:sellersprite", "web:helium10"}
PRIVATE = {LX, BRIDGE}
SOURCES = {
    "sorftime": {ASIN, KEYWORD, "asin_pipeline", "keyword_pipeline"},
    "sellersprite": {spec.method for spec in CATALOG.values()} - {"home_market_sales_series", SHOP},
    "helium10": {ASIN, KEYWORD},
    **{s: {ASIN, KEYWORD} for s in WEB},
    LX: {SHOP},
    BRIDGE: {SHOP},
}
NAMES = {"sorftime": "Sorftime", "sellersprite": "卖家精灵", "helium10": "Helium 10 MCP"}


def normalize(name, asin, keyword, site):
    if name not in CATALOG:
        raise ServiceError(404, "未登记的数据能力")
    spec = CATALOG[name]
    site = str(site).strip().upper()
    asin = str(asin or "").strip().upper()
    keyword = str(keyword or "").strip()
    if not re.fullmatch("[A-Z]{2}", site):
        raise ServiceError(422, "站点应为两位国家代码")
    if spec.kind == "asin":
        if keyword or not re.fullmatch("[A-Z0-9]{10}", asin):
            raise ServiceError(422, "请只提供一个 10 位 ASIN")
        return asin, site
    if asin or not keyword or not keyword.isprintable() or len(keyword) > 120:
        raise ServiceError(422, "请只提供一个关键词")
    return keyword, site


def choose(method, source, available, hits):
    """会员查询必须显式指定，不自动消耗会员次数。一次失败也不换源重扣。"""
    if source != "auto":
        if source not in available or method not in available[source]:
            raise ServiceError(409, "所选来源未配置或不支持该能力")
        return source
    candidates = [s for s, capabilities in available.items() if s not in WEB | PRIVATE and method in capabilities]
    if not candidates:
        raise ServiceError(409, "没有可用的接口来源。会员通道需单独选定")
    return next((s for s in candidates if s in hits), candidates[0])
