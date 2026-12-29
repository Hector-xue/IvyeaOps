"""产品表现日表的计量约束。API 字符串在转为浮点前检查，避免尾数消失。"""
from decimal import Decimal, InvalidOperation
import re


COUNTS = frozenset({
    "total", "volume", "order_items", "sessions_total", "page_views_total", "impressions",
    "clicks", "ad_order_quantity", "return_count", "return_goods_count",
    "reviews_count", "cate_rank", "afn_fulfillable_quantity", "promotion_volume", "promotion_orders",
})
# 产品表现的广告花费不含可单独识别的结算调整。净额、折扣、利润可以为负。
NONNEGATIVE = COUNTS | {"spend", "ads_sp_cost", "ads_sd_cost", "shared_ads_sb_cost",
                        "avg_star", "buy_box_percentage", "available_days"}
CURRENCIES = ("USD", "CNY")
CURRENCY_KEYS = ("currency_code", "currency", "currencyCode", "币种", "货币", "货币代码")
NUMBER = re.compile(r"[+-]?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?")


def number(value, key):
    if value is None or isinstance(value, str) and value.strip() in ("", "-", "--", "—"):
        return None
    if isinstance(value, str):
        text = value.strip()
        if len(text) > 48 or not NUMBER.fullmatch(text):
            raise ValueError(f"产品表现 {key} 不是有效数字")
        text = text.replace(",", "")
    elif type(value) in (float, int):
        text = str(value)
    else:
        raise ValueError(f"产品表现 {key} 数值类型异常")
    try:
        x = Decimal(text)
    except InvalidOperation:
        raise ValueError(f"产品表现 {key} 数值无效") from None
    # 与文件解析器的范围一致。拒绝溢出和非有限数。
    if not x.is_finite() or abs(x) > 10**13 or (key in NONNEGATIVE and x < 0):
        raise ValueError(f"产品表现 {key} 超出有效范围")
    if key in COUNTS and x != x.to_integral_value():
        raise ValueError(f"产品表现 {key} 必须为非负整数")
    if (key == "avg_star" and x > 5) or (key == "buy_box_percentage" and x > 100):
        raise ValueError(f"产品表现 {key} 超出有效范围")
    return float(x)


def currency_code(*records):
    """返回明确声明的单一代码。不得用请求、店铺、站点或符号填补。"""
    found = set()
    for record in records:
        for key in CURRENCY_KEYS:
            if key in record and record[key] not in ("", None):
                found.add(str(record[key]).strip().upper())
    if len(found) > 1 or found.difference(CURRENCIES):
        raise ValueError("产品表现币种冲突或无法识别，已保留原日表")
    return next(iter(found), "")
