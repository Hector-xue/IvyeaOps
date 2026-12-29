"""OpenAPI 明细附表。整店整日验证后一次发布，旧分页缓存不能充当整日证据。"""
from __future__ import annotations

import asyncio

from app.core.errors import ServiceError
from app.services import lingxing_data as data, lingxing_service, report_currency, warehouse
from app.services.bi import ownership, sync, warehouse as bi
from app.services.warehouse import policy, store

KEYS = {
    "sp_campaign_report": ("campaign_id",),
    "sp_keyword_report": ("keyword_id",),
    "sp_target_report": ("target_id",),
    "sp_search_term_report": ("campaign_id", "ad_group_id", "target_text", "match_type", "query"),
    "asin_profit": ("asin",),
}
_PAGE = 100
_SOURCE = "lingxing"
_TOOL = "openapi_report_day"


def _address(revision, kind, sid, day):
    params = {"revision": revision, "kind": kind, "sid": sid, "day": day}
    return (policy.key(_SOURCE, _TOOL, params), _SOURCE, _TOOL, policy.canonical(params))


def stamps(revision, kinds, sids, dates):
    requested = {_address(revision, k, s, d)[0]: (k, s, d)
                 for k in kinds if k in KEYS for s in sids for d in dates}
    return {requested[key]: stamp for key, stamp in store.entry_times(list(requested))}


def _period(item, day):
    if any(k in item and item[k] != day
           for k in ("report_date", "date", "day", "startDate", "endDate", "start_date", "end_date")):
        raise ValueError("明细不属于所选日期")


def _page_headers(raw, sid, day, offset):
    if (not isinstance(raw, dict) or str(raw.get("code", 0)) not in ("0", "1", "200")
            or raw.get("success", True) is not True):
        raise ValueError("供应商未确认请求成功")
    # 同一信封中只允许一种行列表，避免错误地选择了空表或较短列表。
    nested = raw.get("data")
    if isinstance(nested, dict) and len(nested.keys() & {"list", "rows", "items", "records"}) != 1:
        raise ValueError("明细分页结构不明确")
    bound = False
    for header in (raw, nested):
        if not isinstance(header, dict):
            continue
        if any(header.get(k) for k in ("_account_errors", "partial", "stale", "errors", "error")):
            raise ValueError("供应商回包不完整")
        if str(header.get("offset", offset)) != str(offset) or str(header.get("sid", sid)) != str(sid):
            raise ValueError("分页位置或店铺不符")
        _period(header, day)
        bound |= "sid" in header
    return bound


def _row(kind, item, day):
    _period(item, day)
    key = tuple(str(item[k]).strip() if type(item.get(k)) in (str, int) else "" for k in KEYS[kind])
    if not all(key) or any(k in ("-", "--", "—") for k in key):
        raise ValueError("缺少稳定的行标识")
    if kind == "asin_profit":
        key = (key[0].upper(),)
    # 只收录业务列。完整响应仅作本次分页、币种及摘要核对。
    fields = {c["key"] for c in data.READ_DATASETS[kind]["columns"]} | set(KEYS[kind])
    row = {k: item[k] for k in fields if k in item and type(item[k]) in (str, int, float)}
    row["currency"] = report_currency.declared(item)
    return key, row


async def collect(job, check):
    kind, sid, day = job["kind"], job["sid"], job["first"]
    spec = data.READ_DATASETS[kind]
    params = ({"sids": [sid], "startDate": day, "endDate": day} if kind == "asin_profit"
              else {"sid": sid, "report_date": day})
    output, seen, evidence, currencies = [], set(), [], set()
    total = None
    for page in range(100):
        if page:
            await asyncio.sleep(sync._CALL_GAP_S)
        check()
        query = {**params, "length": _PAGE, "offset": len(output)}
        job["requested_pages"] = page + 1
        raw = await lingxing_service.call_openapi_read(spec["route"], query, method=spec["method"], caller="bi")
        check()
        bound = _page_headers(raw, sid, day, len(output))
        data._check_store_rows(kind, query, raw)
        rows = data._report_rows(kind, raw)
        reported = report_currency.validated_total(raw)
        if (reported is None or reported > _PAGE * 100 or (page and reported != total)
                or not isinstance(rows, list) or len(rows) != min(_PAGE, reported-len(output))):
            raise ValueError("无法核实完整分页")
        total = reported
        if report_currency.cache_gaps(kind, rows):
            raise ValueError("缺少币种或关键字段，暂不发布")
        for item in rows:
            # _check_store_rows 已核对响应里的店铺，利润报表还允许唯一、可核实的店名。
            if kind != "asin_profit" and not bound and "sid" not in item:
                raise ValueError("缺少可核实的广告报表店铺")
            key, row = _row(kind, item, day)
            if key in seen:
                raise ValueError("报表行标识重复")
            seen.add(key)
            currencies.add(row["currency"])
            output.append(row)
        evidence.append(ownership.digest(raw))
        job["completed_pages"] = len(evidence)
        if len(output) == total:
            break
    if len(output) != total or len(currencies) > 1:
        raise ValueError("整日分页或币种不一致")
    check()
    addr = _address(job["revision"], kind, sid, day)
    payload = {"rows": output, "period": [day, day], "pages": len(evidence), "origin": kind,
               "sha256": ownership.digest(evidence), "page_sha256": evidence}

    def verify(old):
        if old["rows"] and (not output or output[0]["currency"] != old["rows"][0]["currency"]):
            raise ValueError("已有明细变空或币种变化")

    store.put_many([(*addr, payload)], policy.DAY*730, verify_previous=verify)
    return {**payload, "imported": len(output), "total": total, "currency": next(iter(currencies), None)}


def read(revision, kind, sid, day, offset):
    if kind not in KEYS or not warehouse.enabled():
        raise ServiceError(422, "请核对明细类型及数据仓开关")
    with bi.read_snapshot(revision):
        if not revision or sid not in bi.stores():
            raise ServiceError(403, "未授权的明细范围")
        stored = store.get(_address(revision, kind, sid, day)[0])
        if not stored:
            raise ServiceError(404, "该店当天尚无已核实明细")
        item, stamp, _ = stored
        return {"note": "只供逐行复核。归因窗口与结清未核实，不能跨表叠加或生成投放建议。",
                "sid": sid, "fetched": stamp, "total": len(item["rows"]), "offset": offset, "source": "api",
                **item, "rows": item["rows"][offset:offset+50]}
