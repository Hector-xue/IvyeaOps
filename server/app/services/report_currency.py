"""报表金额只认明确声明的币种。站点货币用于展示站点信息，不能补报表币种。"""
import re
import unicodedata
from decimal import Decimal

from app.core.marketplaces import MARKETPLACES

SUPPORTED = frozenset(r["currency"] for r in MARKETPLACES.values()) | {
    "CNY", "HKD", "CHF", "KRW", "NZD", "TWD", "ZAR", "NOK", "DKK", "CZK", "HUF", "ILS", "THB",
}
SYMBOL = re.compile(r"^(?:[A-Z]{0,3}[$€£¥₹]|[A-Z]{3})\s*")
_SYMBOLS = {"$": {"USD", "CAD", "AUD", "HKD", "SGD", "MXN", "NZD", "TWD"},
            "€": {"EUR"}, "£": {"GBP"}, "¥": {"JPY", "CNY"}, "₹": {"INR"}}
_PREFIXES = {"US$": "USD", "CA$": "CAD", "C$": "CAD", "AU$": "AUD", "A$": "AUD", "R$": "BRL",
             "MX$": "MXN", "CN¥": "CNY", "JP¥": "JPY", "HK$": "HKD", "NZ$": "NZD", "S$": "SGD"}


def clean(value):
    return re.sub(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]", "", unicodedata.normalize("NFKC", str(value))).strip()


def currency_matches(value, code):
    """符号只能作为冲突信号。允许有明确代码时的多义符号，如 USD 和 CAD 都可用 $。"""
    text = clean(value).replace("−", "-").lstrip("+- (")
    prefix = SYMBOL.match(text)
    if not prefix:
        return True
    mark = prefix[0].strip()
    if mark in _PREFIXES:
        return code == _PREFIXES[mark]
    if mark[-1] in _SYMBOLS:
        return code in _SYMBOLS[mark[-1]] and mark[:-1] in ("", code)
    return mark == code


def declared(row, keys=("currency", "currency_code", "currencyCode")):
    values = {clean(row[k]).upper() for k in keys if row.get(k) not in (None, "")}
    if not values:
        return ""
    if len(values) != 1 or not values <= SUPPORTED:
        raise ValueError("币种冲突或不在可核对范围")
    return values.pop()


def strict_sum(rows, key, *, monetary=True):
    if not rows or any(r.get(key) is None for r in rows):
        return None
    if monetary and len(rows) > 1:
        currency = rows[0].get("currency")
        if not currency or any(r.get("currency") != currency for r in rows):
            return None
    return float(sum(Decimal(str(r[key])) for r in rows))



def ad_fact(row):
    """SP 活动、关键词日报共用。缺成交量与明确 0 单含义不同。"""
    from app.services.bi.values import number

    code = declared(row)
    if not code:
        raise ValueError("广告币种缺失")
    result = {"currency": code}
    for key, metric in (("orders", "ad_order_quantity"), ("clicks", "clicks"),
                        ("cost", "spend"), ("sales", "sales")):
        value = number(row.get(key), metric)
        if value is None or value < 0:
            raise ValueError("广告金额或计数不完整")
        result[key] = int(value) if key in ("orders", "clicks") else value
    if (result["orders"] == 0) != (result["sales"] == 0):
        raise ValueError("订单和归因销售额不一致，请核实归因窗口后再生成建议")
    return result


def verify_ad_page(response, sid, offset, limit, day=None, expected=None):
    """Only reconcile complete pages belonging to this store and requested day."""
    rows = response.get("rows")
    if (response.get("partial") or response.get("stale") or response.get("errors")
            or not isinstance(rows, list) or len(rows) > limit):
        raise ValueError("广告报表过期或不完整")
    for r in [response, *rows]:
        if (not isinstance(r, dict) or str(r.get("sid", sid)) != str(sid)
                or (day and r.get("report_date", day) != day)):
            raise ValueError("广告报表店铺或日期不匹配")
    total = response.get("total")
    if expected is not None and str(total) != str(expected):
        raise ValueError("广告报表翻页时总行数发生变化")
    if total is not None and (not str(total).isdecimal() or offset + len(rows) > int(total)
                              or (len(rows) < limit and offset + len(rows) != int(total))):
        raise ValueError("广告报表行数不完整")
    return rows


def validated_total(payload):
    from app.services.bi.values import number
    counts = set()
    for header in (payload, payload.get("data")) if isinstance(payload, dict) else ():
        if isinstance(header, dict):
            for k in ("total", "totalCount", "total_count"):
                if k in header:
                    count = number(header[k], "total")
                    if count is None or not str(header[k]).isascii() or not str(header[k]).isdigit():
                        raise ValueError("报表总数无法核实")
                    counts.add(int(count))
    if len(counts) > 1:
        raise ValueError("报表总数冲突")
    return next(iter(counts), None)


def promotion_shape(payload):
    """只允许一种明确的列表。合并前后和旧缓存重读都要检查原信封。"""
    total = validated_total(payload)
    data = payload.get("data") if isinstance(payload, dict) else payload
    shape = "direct"
    if isinstance(data, dict):
        keys = [k for k in ("list", "records", "rows", "items") if k in data]
        if len(keys) != 1:
            raise ValueError("领星促销列表结构不明确，已保留原缓存")
        shape = keys[0]
        data = data[shape]
    if (not isinstance(data, list) or any(not isinstance(row, dict) for row in data)
            or (total is not None and len(data) > total)):
        raise ValueError("领星促销未返回可核对的列表，已保留原缓存")
    return shape


def merge_reports(responses):
    """先把各账号自己的声明绑定到行。合并后没有公共币种或公共账号头。"""
    merged = []
    totals = []
    for payload in responses:
        if not isinstance(payload, dict):
            raise ValueError("多账号报表格式异常")
        data = payload.get("data")
        headers = [payload]
        rows = data
        if isinstance(data, dict):
            headers.append(data)
            rows = next((data[k] for k in ("list", "rows", "items", "records") if isinstance(data.get(k), list)), None)
        if not isinstance(rows, list) or any(h.get(k) for h in headers
                                             for k in ("partial", "stale", "errors", "_account_errors")):
            raise ValueError("多账号报表不完整，请分账号核对")
        totals.append(validated_total(payload))
        if totals[-1] is not None and len(rows) > totals[-1]:
            raise ValueError("单账号行数超过声明总数")
        codes = {declared(h) for h in headers} - {""}
        if len(codes) > 1:
            raise ValueError("多账号报表币种声明冲突")
        code = next(iter(codes), "")
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError("多账号报表行异常")
            item = dict(row)
            own = declared(item)
            if code and own and code != own:
                raise ValueError("多账号报表行币种冲突")
            if code and not own:
                item["currency"] = code
            for h in headers:
                for key in ("sid", "seller_id", "erp_account", "seller_account_id", "marketplace_id", "country"):
                    if key in h:
                        if str(item.setdefault(key, h[key])) != str(h[key]):
                            raise ValueError("多账号报表归属声明冲突")
            merged.append(item)
    if any(n is None for n in totals) and not all(n is None for n in totals):
        raise ValueError("部分账号报表缺少总数")
    result = {"code": 0, "data": merged}
    if None not in totals:
        result["total"] = sum(totals)
    return result


def cache_gaps(dataset, rows):
    """原始响应仍可交调用方逐字段校验。关键字段缺损时不能替换上次成功缓存。"""
    from app.services.bi.values import number
    measures = {
        "asin_profit": {"totalSalesAmount": "amount", "totalAdsCost": "ads_cost", "grossProfit": "profit"},
        "product_performance": {"amount": "amount", "order_items": "order_items", "spend": "spend",
                                "predict_gross_profit": "profit"},
        "sp_campaigns": {"daily_budget": "spend"},
        "sp_keywords": {"bid": "spend"}, "sp_targets": {"bid": "spend"}, "sp_adgroups": {"default_bid": "spend"},
    }
    fields = measures.get(dataset)
    if dataset.startswith("sp_") and (dataset.endswith("_report") or dataset == "sp_campaign_hour"):
        fields = {"cost": "spend", "sales": "amount", "clicks": "clicks", "impressions": "impressions",
                  "orders": "ad_order_quantity"}
    if not fields:
        return []
    missing = set()
    for row in rows:
        if not declared(row):
            missing.add("currency")
        for field, measure in fields.items():
            try:
                if number(row.get(field), measure) is None:
                    missing.add(field)
            except ValueError:
                missing.add(field)
    return sorted(missing)


def improves_partial_page(dataset, previous, rows):
    """整页缺项须严格减少，而且原行的每个有效字段均须保留。"""
    from app.services.bi.ownership import digest

    if not isinstance(previous, list) or len(previous) != len(rows):
        return False
    if not set(cache_gaps(dataset, rows)) < set(cache_gaps(dataset, previous)):
        return False

    def index(items):
        result = {}
        for row in items:
            # 同一账号、请求参数和分页位置下仍不可按行号、店名或商品标题匹配。
            key = {k: row[k] for k in (
                "sid", "seller_id", "seller_account_id", "erp_account", "country", "marketplace_id",
                "asin", "sku", "msku", "campaign_id", "keyword_id", "target_id", "ad_group_id",
                "ad_id", "report_date", "date", "hour", "report_hour",
            ) if k in row}
            ident = digest(key)
            if ident in result:
                return None
            result[ident] = (set(cache_gaps(dataset, [row])), declared(row))
        return result

    old, new = index(previous), index(rows)
    return bool(old and new and old.keys() == new.keys() and all(
        gaps <= old[k][0] and (not old[k][1] or currency == old[k][1])
        for k, (gaps, currency) in new.items()
    ))
