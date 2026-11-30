"""BI 数据源：领星「产品表现」。一次调用 = 一个店铺的一天。

契约（apidoc.lingxing.com《查询产品表现》，2026-11-29 逐字段核对）：

* 路由 ``POST /bd/productPerformance/openApi/asinList``
* 单店查询时 ``sid`` 传**字符串**；``start_date`` = ``end_date`` = 当天，双闭区间
* ``summary_field=asin`` → 每行唯一键 asin+sid；``length`` 上限 10000
* ``currency_code`` 只支持 CNY / USD，不传 = 原币
* 数值字段**有的是字符串**（``"amount": "0.00"``、``"cvr": "0.0000"``），有的是整数，
  ``buy_box_percentage`` 可能是 ``null`` —— 一律走 :func:`_num`。
* ASIN 在 ``asins[0].asin``、父 ASIN 在 ``parent_asins[0].parent_asin``（都是列表）。

将来接亚马逊官方 SP-API（``GET_SALES_AND_TRAFFIC_REPORT``）时，另写一个同样返回
:func:`normalize_row` 形状的函数即可，数据仓和查询层不用动。
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional

from app.services import lingxing_service as _gw
from app.services.bi.warehouse import POINT_METRICS, SUM_METRICS

ROUTE = "/bd/productPerformance/openApi/asinList"
PAGE = 1000
MAX_PAGES = 20


def _num(v: Any) -> Optional[float]:
    if v is None or v == "":
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _first(items: Any, key: str) -> str:
    if isinstance(items, list):
        for it in items:
            if isinstance(it, dict) and it.get(key):
                return str(it[key])
    return ""


def normalize_row(r: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """领星一行 → 数据仓一行。没有 ASIN 的行（极少见的汇总行）丢掉。"""
    asin = _first(r.get("asins"), "asin") or str(r.get("asin") or "")
    if not asin:
        return None
    out: Dict[str, Any] = {
        "asin": asin.upper(),
        "parent_asin": (_first(r.get("parent_asins"), "parent_asin") or "").upper(),
        "item_name": str(r.get("item_name") or "")[:300],
        "image": str(r.get("small_image_url") or ""),
    }
    for m in SUM_METRICS:
        out[m] = _num(r.get(m)) or 0.0
    for m in POINT_METRICS:
        out[m] = _num(r.get(m))
    # Buybox：文档只写了「Buybox」没说是百分数还是小数。入库统一成 0~1 的小数：
    # 大于 1 的一定是百分数（98.5 → 0.985）。
    bb = out.get("buy_box_percentage")
    if bb is not None and bb > 1:
        out["buy_box_percentage"] = bb / 100
    # 大类排名在接口里是一个数，0 表示没有排名
    if not out.get("cate_rank"):
        out["cate_rank"] = None
    return out


def extract_list(payload: Any) -> List[Dict[str, Any]]:
    data = payload.get("data") if isinstance(payload, dict) else None
    rows = data.get("list") if isinstance(data, dict) else None
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


async def fetch_store_day(sid: int, day: str, currency: str) -> List[Dict[str, Any]]:
    """拉一个店一天，翻完页，规整好返回。失败抛 LingXingError，由同步层记账。"""
    out: List[Dict[str, Any]] = []
    for page in range(MAX_PAGES):
        params = {
            "offset": page * PAGE, "length": PAGE,
            "sort_field": "volume", "sort_type": "desc",
            "sid": str(sid),                       # 单店必须是字符串（文档原话）
            "start_date": day, "end_date": day,
            "summary_field": "asin",
            "is_recently_enum": False,             # 全部商品：下架了但当天有退款的也要算进去
            "purchase_status": 0,                  # 退款按发生时间统计，和日报口径一致
        }
        if currency in ("CNY", "USD"):
            params["currency_code"] = currency
        payload = await _gw.call_openapi_read(ROUTE, params, method="POST", caller="bi")
        rows = extract_list(payload)
        for r in rows:
            n = normalize_row(r)
            if n:
                out.append(n)
        if len(rows) < PAGE:
            break
    # 同一 ASIN 理论上只有一行（唯一键 asin+sid），防御性合并一下，免得主键冲突
    merged: Dict[str, Dict[str, Any]] = {}
    for r in out:
        cur = merged.get(r["asin"])
        if cur is None:
            merged[r["asin"]] = r
            continue
        for m in SUM_METRICS:
            cur[m] = (cur.get(m) or 0) + (r.get(m) or 0)
    return list(merged.values())
