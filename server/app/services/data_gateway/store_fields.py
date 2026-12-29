"""领星店铺报表口径。白名单外的字段不出浏览器，不从销售额反推利润。"""

from __future__ import annotations

from datetime import date
import math
import re
from decimal import Decimal

from app.services.report_currency import SYMBOL, clean, currency_matches, declared

from app.core.errors import ServiceError

CURRENCY = {
    "US": "USD",
    "UK": "GBP",
    "DE": "EUR",
    "IT": "EUR",
    "ES": "EUR",
    "FR": "EUR",
    "CA": "CAD",
    "JP": "JPY",
    "BR": "BRL",
    "IN": "INR",
    "AU": "AUD",
    "MX": "MXN",
    "NL": "EUR",
    "PL": "PLN",
    "SE": "SEK",
    "AE": "AED",
    "SA": "SAR",
}
COMMON = {
    "shop": ("店铺", "店铺名称", "店铺名", "Store", "MarketplaceName"),
    "site": ("站点", "国家", "国家/地区", "Marketplace"),
    "currency": ("币种", "货币", "货币代码", "币种代码", "Currency", "Currency Code", "currency_code"),
    "asin": ("ASIN", "子ASIN"),
    "msku": ("MSKU", "卖家SKU", "MerchantSKU"),
}
REPORTS = {
    "settlement": {
        "units": ("销量",),
        "sales": ("销售额",),
        "profit": ("结算毛利润", "结算毛利", "毛利润", "毛利"),
        "margin": ("结算毛利率", "毛利率"),
        "cost": ("合计成本",),
        "purchase": ("采购成本",),
        "fba_fee": ("FBA发货费",),
        "storage_fee": ("FBA仓储费",),
        "platform_fee": ("平台费",),
        "first_fee": ("头程成本",),
        "ads_cost": ("广告费", "广告花费"),
        "ads_sales": ("广告销售额",),
        "ads_orders": ("广告订单量", "广告订单"),
        "discount": ("促销折扣",),
        "returns": ("退货量",),
        "refunds": ("退款量",),
        "refund_rate": ("退款率",),
        "refund": ("收入退款额",),
    },
    "fba": {
        "warehouse": ("仓库", "仓库名称"),
        "fnsku": ("FNSKU",),
        "total_stock": ("FBA总库存", "总库存"),
        "available": ("FBA可售", "可售数量"),
        "usable": ("FBA可用库存",),
        "merchant": ("FBM可售",),
        "inbound": ("FBA实际在途", "FBA在途", "在途", "在途库存"),
        "reserved": ("FBA预留", "预留"),
        "unsellable": ("FBA不可售", "不可售"),
        "daily": ("日均销量",),
        "units": ("近30天销量", "30天销量"),
        "days": ("历史供货天数", "历史可售天数", "可售天数"),
        "value": ("库存货值",),
        "name_sku": ("品名/SKU",),
        "warning": ("预警状态",),
        "pending_transfer": ("FBA待调仓",),
        "planned": ("FBA计划入库",),
        "marked": ("FBA标发在途",),
        "investigating": ("FBA调查中",),
        "awd_stock": ("AWD在库",),
        "awd_available": ("AWD可用量",),
        "awd_shipping": ("AWD待发货量",),
        "awd_marked": ("AWD标发在途",),
        "awd_inbound": ("AWD实际在途",),
        "awd_to_fba": ("AWD→FBA实际在途",),
        "awd_fba_marked": ("AWD→FBA标发在途",),
        "awd_total": ("AWD可用+在途库存合计",),
        "age_0": ("0-30天库龄",),
        "age_31": ("31-60天库龄",),
        "age_61": ("61-90天库龄",),
        "receiving": ("FBA入库中",),
        "transferring": ("FBA调仓中",),
        "shipping": ("FBA待发货",),
        "age_91": ("91-180天库龄",),
        "age_181": ("181-270天库龄",),
        "age_271": ("271-330天库龄",),
        "age_331": ("331-365天库龄",),
        "age_365": ("365天以上库龄",),
    },
    "campaign": {
        "campaign_id": ("活动编号",),
        "targeting": ("投放方式",),
        "serving": ("服务状态",),
        "portfolio": ("广告组合",),
        "direct_sales": ("直接销售额",),
        "direct_orders": ("直接订单",),
        "ad_units": ("广告销量",),
        "cpa": ("CPA",),
        "avg_order": ("广告笔单价",),
        "out_hours": ("日均超预算时长",),
        "campaign": ("广告活动", "广告活动名称", "CampaignName", "Campaign"),
        "state": ("广告活动状态", "状态", "Status"),
        "ad_type": ("广告类型", "广告活动类型", "CampaignType"),
        "budget": ("日预算", "预算", "Budget"),
        "clicks": ("点击量", "点击", "Clicks"),
        "impressions": ("曝光量", "曝光", "展示量", "Impressions"),
        "ads_cost": ("花费", "广告花费", "广告费", "Spend"),
        "ads_sales": ("广告销售额", "销售额", "Sales", "7DayTotalSales"),
        "ads_orders": ("广告订单量", "广告订单", "订单", "Orders"),
        "start": ("开始日期", "开始时间", "StartDate"),
        "end": ("结束日期", "结束时间", "EndDate"),
    },
    "promotion": {
        "promotion": ("活动名称", "促销活动名称", "促销名称", "优惠券名称", "名称", "活动标题"),
        "budget": ("活动预算", "预算"),
        "promo_cost": ("已使用预算", "已花费", "花费"),
        "promo_type": ("促销类型", "活动类型", "类型"),
        "state": ("状态", "活动状态", "促销状态"),
        "discount": ("促销折扣", "折扣金额", "优惠金额"),
        "discount_rate": ("折扣比例", "折扣率"),
        "start": ("开始日期", "开始时间", "活动开始时间"),
        "end": ("结束日期", "结束时间", "活动结束时间"),
        "sales": ("销售额", "促销销售额"),
        "units": ("销量", "促销销量"),
    },
}
TEXT = {
    "warning",
    "msku",
    "asin",
    "shop",
    "site",
    "currency",
    "warehouse",
    "fnsku",
    "state",
    "campaign",
    "ad_type",
    "campaign_id",
    "targeting",
    "serving",
    "portfolio",
    "out_hours",
    "promotion",
    "promo_type",
    "start",
    "end",
}
COUNTS = {
    "age_0",
    "age_31",
    "age_61",
    "pending_transfer",
    "planned",
    "marked",
    "investigating",
    "awd_stock",
    "awd_available",
    "awd_shipping",
    "awd_marked",
    "awd_inbound",
    "awd_to_fba",
    "awd_fba_marked",
    "awd_total",
    "units",
    "ads_orders",
    "direct_orders",
    "ad_units",
    "returns",
    "refunds",
    "total_stock",
    "available",
    "usable",
    "merchant",
    "inbound",
    "reserved",
    "unsellable",
    "clicks",
    "impressions",
    "receiving",
    "transferring",
    "shipping",
    "age_91",
    "age_181",
    "age_271",
    "age_331",
    "age_365",
}
PCT = {"margin", "refund_rate", "discount_rate"}
REQUIRED = {
    "settlement": ("shop", "asin", "sales", "profit"),
    "fba": ("msku", "available"),
    "campaign": ("campaign", "ads_cost"),
    "promotion": ("promotion", "end"),
}


def keys(kind):
    return {**COMMON, **REPORTS[kind]}


def numeric(value, key):
    text = clean(value).replace("−", "-").strip()
    if key == "days":
        text = text.removesuffix("天").strip()
    percent = text.endswith("%")
    if percent and key not in PCT:
        return None
    text = text.removesuffix("%").strip()
    # 允许 -$12、$-12、($12) 和 $(12)，不解释重复符号。
    text, marked = SYMBOL.subn("", text)
    negative = text.startswith("(") and text.endswith(")")
    if negative:
        text = text[1:-1].strip()
    if text.startswith(("+", "-")):
        if negative:
            return None
        negative = text.startswith("-")
        text = text[1:].strip()
    sign = -1 if negative else 1
    text, inner_mark = SYMBOL.subn("", text)
    if (marked and inner_mark) or ((marked or inner_mark) and (key in COUNTS or key in PCT)):
        return None
    if not re.fullmatch(r"(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?", text) or len(text) > 26:
        return None
    number = Decimal(text.replace(",", "")) * sign
    v = float(number)
    if not math.isfinite(v) or abs(number) > 10**13:
        return None
    if key in COUNTS:
        return int(number) if number == number.to_integral() and number >= 0 else None
    if key in PCT:
        if not percent and abs(v) > 1:
            return None
        return round(v / 100, 8) if percent else v
    return v


def text_value(value, key):
    value = clean(value)
    if not value or value in ("-", "--", "合计", "总计") or len(value) > 200 or not value.isprintable():
        return None
    if re.search(r"@|https?://|bearer\s|[\x00-\x1f]|^[=+]", value, re.I):
        return None
    if key == "campaign_id":
        return value if re.fullmatch(r"[0-9]{1,24}", value) else None
    if key == "asin":
        return value.upper() if re.fullmatch(r"[A-Za-z0-9]{10}", value) else None
    if key in ("start", "end"):
        try:
            return date.fromisoformat(value[:10].replace("/", "-")).isoformat()
        except ValueError:
            return None
    if key == "currency" and not re.fullmatch(r"[A-Z]{3}", value):
        return None
    return value


MONEY = {"sales", "profit", "cost", "purchase", "fba_fee", "storage_fee", "platform_fee", "first_fee",
         "ads_cost", "ads_sales", "discount", "refund", "value", "direct_sales", "cpa", "avg_order",
         "budget", "promo_cost", "bid"}


def currency_for(kind, row):
    try:
        code = declared(row, COMMON["currency"])
    except ValueError as exc:
        raise ServiceError(409, str(exc) + "，请核对报表币种列。已保留原报表") from None
    if code:
        for key, aliases in {**REPORTS[kind], "bid": ("bid",)}.items():
            if key in MONEY and any(a in row and not currency_matches(row[a], code) for a in aliases):
                raise ServiceError(409, "金额前缀与币种不一致，已保留原报表")
    return code


def attribution(row):
    """只接受同一行明确列出的归因天数和结清状态，查询期间不能代替归因窗口。"""
    window = re.fullmatch(r"([1-9][0-9]{0,2})天", clean(row.get("归因窗口", "")))
    if not window or clean(row.get("归因状态", "")) != "已结清":
        return {}
    return {"attribution_days": int(window[1]), "attribution_settled": True}


def normalize(kind, row, *, web_campaign=False):
    code = currency_for(kind, row)
    result = {"currency": code} if code else {}
    for key, aliases in keys(kind).items():
        if key == "currency":
            continue
        values = {row[a] for a in aliases if a in row and row[a] not in (None, "")}
        if len(values) > 1 and key in MONEY:
            raise ServiceError(409, "同一金额存在多个值，请核对报表列。已保留原报表")
        if len(values) != 1:
            continue
        value = values.pop()
        if key == "name_sku":
            parts = str(value).strip().splitlines()
            for label, part in zip(("name", "sku"), parts):
                if text := text_value(part, label):
                    result[label] = text
            continue
        field = text_value(value, key) if key in TEXT else numeric(value, key)
        if key in MONEY | COUNTS and field is None and clean(value) not in ("", "-", "--", "—"):
            raise ServiceError(409, f"{aliases[0]}格式或取值异常，已保留原报表")
        if field is not None:
            result[key] = field
    if kind == "settlement" and code and row.get("_currency_source") == "settlement_record":
        result["currency_source"] = "settlement_record"
    if kind == "settlement" and not (result.get("msku") or result.get("asin")):
        if (not row.get("_unassigned_ads_fee") or not result.get("currency_source")
                or result.get("sales") != 0 or result.get("units") != 0 or not result.get("ads_cost")):
            return None
    if kind == "fba" and not (result.get("warehouse") or result.get("shop")):
        return None
    if kind == "settlement":
        if not result.get("shop") or not ({"sales", "profit", "ads_cost", "discount"} & result.keys()):
            return None
    elif kind == "campaign" and web_campaign:
        result.update(attribution(row))
        if code and row.get("_currency_source") == "ad_report_display":
            result["currency_source"] = "ad_report_display"
            if (original := numeric(row.get("_original_budget", ""), "budget")) is not None:
                result["original_budget"] = original
        # 暂停和归档活动的指标可能为 "--"，仍保留活动及其真实状态。
        if not all(k in result for k in ("campaign_id", "campaign", "shop", "site")):
            return None
    elif not all(k in result for k in REQUIRED[kind]):
        return None
    if "site" in result:
        from ivyea_agent.desk.member import mapping

        site = result["site"]
        codes = {code for code, labels in mapping.SITES.items() if site in labels}
        if len(codes) == 1:
            site = codes.pop()
        result["site"] = site
    if "ads_cost" in result:
        if kind == "campaign" and result["ads_cost"] < 0:
            raise ServiceError(409, "广告活动花费为负，请核对冲销或调整明细。已保留原报表")
        if kind == "settlement" and result["ads_cost"] < 0:
            # 原表按支出负号展示，另存符号，经营费率使用支出规模。
            result["signed_ads_cost"] = result["ads_cost"]
            result["ads_cost"] = abs(result["ads_cost"])
    return ratios(result)


def ratios(result):
    for label, num, den in (
        ("acos", "ads_cost", "ads_sales"),
        ("tacos", "ads_cost", "sales"),
        ("roas", "ads_sales", "ads_cost"),
        ("cpc", "ads_cost", "clicks"),
        ("ctr", "clicks", "impressions"),
        ("conversion", "ads_orders", "clicks"),
        ("margin", "profit", "sales"),
    ):
        result.pop(label, None)
        if num in MONEY and not result.get("currency"):
            continue
        if num in result and result.get(den, 0) > 0:
            result[label] = round(result[num] / result[den], 6)
    return result


def normalize_batch(kind, raw, *, web_campaign=False):
    rows = [item for row in raw if (item := normalize(kind, row, web_campaign=web_campaign)) is not None]
    if not rows:
        raise ServiceError(409, "本次没有可核对的记录，已保留上次报表。请核对报表类型、权限和列设置")
    return rows, len(raw) - len(rows)
