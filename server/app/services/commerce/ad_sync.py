"""按店对账。每日最多记录一个真实的观察日，历史报表不能倒填观察天数。"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from datetime import datetime, timezone

from app.core import hub_settings as hs
from app.core.errors import ServiceError
from app.services.report_currency import ad_fact, verify_ad_page
from app.services import lingxing_data, lingxing_optimizer, lingxing_service as gw
from . import ad_history as history, ad_policy, ad_rules, ledger

logger = logging.getLogger(__name__)
_REPORTS = {"campaign_budget": ("sp_campaign_report", "campaign_id"),
            "keyword_bid": ("sp_keyword_report", "keyword_id")}
_inflight: set[str] = set()


async def _day_rows(sid, dataset, field, day, refresh):
    data = {}
    expected = None
    for offset in range(0, 30000, 300):
        response = await lingxing_data.fetch_dataset(
            dataset, {"sid": int(sid), "report_date": day, "offset": offset, "length": 300},
            force=refresh, ttl=43200, caller="ad-reconciliation")
        rows = verify_ad_page(response, sid, offset, 300, day, expected)
        expected = response.get("total")
        for row in rows:
            entity = str(row.get(field) or "")
            if not entity or entity in data:
                raise ValueError("日报重复或广告对象 ID 缺失")
            data[entity] = ad_fact(row)
        if len(rows) < 300 or str(offset + len(rows)) == str(expected):
            return data
    raise ValueError("日报超过单次可核对的范围，不允许自动执行")


async def _reports(sid):
    with history.db() as c:
        seen = {r[0] for r in c.execute("SELECT day FROM ad_reports WHERE sid=?", (sid,))}
    for age in range(1, 17):
        day = history._day(age)
        if day in seen and age > 8:
            continue
        datasets = {}
        for op, (dataset, field) in _REPORTS.items():
            datasets[op] = await _day_rows(sid, dataset, field, day, age <= 2 or age == 8)
        codes = {r["currency"] for values in datasets.values() for r in values.values()}
        totals = history._sum_stats(list(datasets["campaign_budget"].values()))
        if not totals or len(codes) != 1:
            raise ValueError("活动日报为空或币种不一致，已保留上次报表")
        with history.db(True) as c:
            c.execute("INSERT OR REPLACE INTO ad_reports VALUES(?,?,?,?)",
                      (sid, day, ledger.dump(totals), ledger.dump(datasets)))
    with history.db(True) as c:
        c.execute("DELETE FROM ad_reports WHERE sid=? AND day<?", (sid, history._day(100)))


async def _proposals(sid):
    start = datetime.now(timezone.utc).isoformat()
    result = await lingxing_optimizer.run_store(int(sid), strict=True)
    rid = uuid.uuid4().hex[:12]
    lingxing_optimizer._save_opt_run({"id": rid, "sid": int(sid), "started_at": start, "status": "done",
                                      "finished_at": datetime.now(timezone.utc).isoformat(),
                                      "summary": f"每日对账 · {result['count']} 项建议", "result": result})
    return rid, result


async def sync(sid, *, scheduled=False):
    sid = str(sid)
    if not sid.isdigit() or sid in _inflight:
        raise ServiceError(409, "店铺编号无效或正在对账")
    if not history.settings(sid)["active"] or not gw.is_master_enabled():
        raise ServiceError(409, "请先启用该店对账并连接领星")
    _inflight.add(sid)
    try:
        with history.db(True) as c:
            c.execute("UPDATE ad_watch SET last_try=?,error='正在对账' WHERE sid=?", (time.time(), sid))
        await _reports(sid)
        promo = await ad_policy.promotion(sid)
        run_id, result = await _proposals(sid)
        with history.db(True) as c:
            if not history._settings(c, sid)["active"]:
                raise ServiceError(409, "店铺已停用对账")
            history._review(c, sid)
            c.execute("UPDATE ad_watch SET synced=?,error='',promo=? WHERE sid=?", (time.time(), promo, sid))
            c.execute("INSERT OR REPLACE INTO ad_observed VALUES(?,?,?)", (sid, history._day(), run_id))
    except Exception as exc:
        with history.db(True) as c:
            c.execute("UPDATE ad_watch SET promo=1,error=? WHERE sid=?", (str(exc)[:300], sid))
        history.overview(sid, track=True)
        raise ServiceError(502, f"对账未完成，保持只建议。{str(exc)[:300]}") from None
    finally:
        _inflight.discard(sid)
    report = history.overview(sid, track=True)
    # 手动刷新只读。定时运行也必须已由人授权，且只有引擎本身的候选能进复核。
    if scheduled and report["global_auto"] and gw.is_operate_active():
        eligible = {v["rule"] for v in report["rules"] if v["tier"] == "auto"}
        limit = int(hs.get("lingxing_max_ops_per_run") or 10)
        from app.services import lingxing_operate
        for cand in result["candidates"]:
            if not eligible or limit <= 0:
                break
            payload = cand.get("payload") or {}
            key = ad_rules.rule_of({"op_type": payload.get("op_type"), "change": cand.get("proposed"),
                                    "before": cand.get("current")})
            if key in eligible:
                code = ((payload.get("opt") or {}).get("metrics") or {}).get("currency")
                if not code or code != report["quota"]["currency"]:
                    report.update(quality="partial", note="候选与近 14 天报表币种无法核对，已暂停相关工单。")
                    logger.warning("广告候选与额度币种无法核对，暂停相关工单")
                    continue
                await lingxing_operate.create_manual_ticket(payload, source="ad-rule:" + run_id)
                limit -= 1
    return {**report, "run_id": run_id, "count": result["count"]}


async def daily():
    if not ledger._path().exists() or not gw.is_master_enabled():
        return
    with history.db() as c:
        sids = [r[0] for r in c.execute("SELECT sid FROM ad_watch WHERE active=1 AND "
                "date(last_try,'unixepoch')<>?", (history._day(),))]
    for sid in sids:
        try:
            await sync(sid, scheduled=True)
        except Exception:
            logger.warning("店铺 %s 对账中断，暂停自动操作", sid, exc_info=True)


async def loop():
    while True:
        await asyncio.sleep(300)
        try:
            if datetime.now(timezone.utc).hour >= 10:
                await daily()
        except Exception:
            logger.warning("广告对账异常", exc_info=True)
