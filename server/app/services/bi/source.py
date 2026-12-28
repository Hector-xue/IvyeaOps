"""BI 数据源：领星「产品表现」。一次调用 = 一个店铺的一天。

契约（apidoc.lingxing.com《查询产品表现》，2026-11-29 逐字段核对）：

* 路由 ``POST /bd/productPerformance/openApi/asinList``
* 单店查询时 ``sid`` 传**字符串**；``start_date`` = ``end_date`` = 当天，双闭区间
* ``summary_field=asin`` → 每行唯一键 asin+sid；``length`` 上限 10000
* ``currency_code`` 只支持 CNY / USD，不传 = 原币
* 数值字段**有的是字符串**（``"amount": "0.00"``、``"cvr": "0.0000"``），有的是整数，
  ``buy_box_percentage`` 可能是 ``null`` —— 按字段检查；缺值保留 NULL。
* ASIN 在 ``asins[0].asin``、父 ASIN 在 ``parent_asins[0].parent_asin``（都是列表）。

将来接亚马逊官方 SP-API（``GET_SALES_AND_TRAFFIC_REPORT``）时，另写一个同样返回
:func:`normalize_row` 形状的函数即可，数据仓和查询层不用动。
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from app.services import lingxing_service as _gw
from app.services import store_accounts
from app.services.bi import ownership, values, warehouse
from app.services.bi.warehouse import POINT_METRICS, SUM_METRICS

ROUTE = "/bd/productPerformance/openApi/asinList"
PAGE = 1000
MAX_PAGES = 200


def _check_currency(row, expected):
    """嵌套记录可以揭示冲突，但不能作为整行金额的币种证明。"""
    stack = [row]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            if values.currency_code(item) not in ("", expected):
                raise ValueError("产品表现币种冲突，已保留原日表")
            stack.extend(v for v in item.values() if isinstance(v, (list, dict)))
        elif isinstance(item, list):
            stack.extend(item)


def _first(items: Any, key: str) -> str:
    if isinstance(items, list):
        for it in items:
            if isinstance(it, dict) and it.get(key):
                return str(it[key])
    return ""


def normalize_row(r: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """领星一行 → 数据仓一行。没有 ASIN 的行（极少见的汇总行）丢掉。"""
    asin = _first(r.get("asins"), "asin") or str(r.get("asin") or "")
    asin = asin.strip()
    if not asin or asin in ("-", "--", "—"):
        return None
    out: Dict[str, Any] = {
        "asin": asin.upper(),
        "parent_asin": (_first(r.get("parent_asins"), "parent_asin") or str(r.get("parent_asin") or "")).strip().upper(),
        "item_name": str(r.get("item_name") or "")[:300],
        "image": str(r.get("small_image_url") or ""),
    }
    out["currency"] = values.currency_code(r)
    out["currency_evidence"] = "row" if out["currency"] else ""
    for m in (*SUM_METRICS, *POINT_METRICS):
        out[m] = values.number(r.get(m), m)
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


async def fetch_store_day(sid: int, day: str, currency: str, *, check=None, evidence=None) -> List[Dict[str, Any]]:
    """拉一个店一天，翻完页，规整好返回。失败抛 LingXingError，由同步层记账。"""
    if currency not in values.CURRENCIES:
        raise ValueError("不支持的产品表现币种")
    out: List[Dict[str, Any]] = []
    meta = warehouse.stores(internal=True).get(sid, {})
    seller = json.loads(meta.get("seller_ref") or "{}")
    expected_site = ownership.site(meta)
    account = store_accounts.by_index(store_accounts.split_sid(sid)[0])
    account_id = account.id if account else None
    offset = 0
    seen = set()
    expected = None
    for page in range(MAX_PAGES):
        if check:
            if page:
                import asyncio
                await asyncio.sleep(1.2)
            check()
        params = {
            "offset": offset, "length": PAGE,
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
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, dict) or not isinstance(data.get("list"), list):
            raise ValueError("领星产品表现缺少列表，已保留原日表")
        for fields in (payload, data):
            ownership.check_fields(fields, sid, day, expected_site, account_id, seller)
            if fields.get("_account_errors") or fields.get("partial") or fields.get("stale") or fields.get("errors"):
                raise ValueError("产品表现仅返回部分数据，已保留原日表")
        report_code = values.currency_code(payload, data)
        if report_code and report_code != currency:
            raise ValueError("产品表现报表币种不符，已保留原日表")
        if data.get("total") is not None:
            total = values.number(data["total"], "total")
            if total is None or not total.is_integer():
                raise ValueError("产品表现总行数无效")
            total = int(total)
            if total < 0 or (expected is not None and total != expected):
                raise ValueError("产品表现翻页期间总行数变化，请重新同步")
            expected = total
        rows = data["list"]
        if evidence is not None:
            from app.services.report_currency import validated_total
            if validated_total(payload) is None or expected is None or len(rows) > PAGE:
                raise ValueError("回补必须核实总行数和页长")
            evidence.append(ownership.digest(payload))
        if not rows and offset == 0 and expected is None:
            raise ValueError("产品表现空页未确认总量，已保留原日表")
        for r in rows:
            if not isinstance(r, dict):
                raise ValueError("产品表现存在无效记录")
            ownership.check_row(r, sid, day, expected_site, account_id, seller)
            _check_currency(r, currency)
            n = normalize_row(r)
            if not n:
                # 领星空表偶有一行横杠占位。不得扔掉带金额的未归属行。
                label = (_first(r.get("asins"), "asin") or str(r.get("asin") or "")).strip()
                if (label not in ("-", "--", "—")
                        or any(values.number(r[k], k) != 0 for k in (*SUM_METRICS, *POINT_METRICS)
                               if r.get(k) not in (None, "", "-", "--", "—"))):
                    raise ValueError("产品表现中有未归属 ASIN 的金额或数量")
                continue
            if not n["currency"] and report_code:
                n.update(currency=report_code, currency_evidence="report")
            if not n["currency"]:
                raise ValueError("产品表现缺少可核对的币种，已保留原日表")
            if n["amount"] is None:
                raise ValueError("产品表现销售额缺失，已保留原日表")
            if n["asin"] in seen:
                raise ValueError("产品表现翻页出现重复 ASIN，已保留原日表")
            seen.add(n["asin"])
            n["sid"] = sid
            out.append(n)
        offset += len(rows)
        if expected is not None:
            if offset == expected:
                return out
            if not rows or offset > expected:
                raise ValueError("产品表现行数与总数不符，已保留原日表")
        elif len(rows) < PAGE:
            return out
    raise ValueError("产品表现超过单次安全读取范围，未替换日表")
