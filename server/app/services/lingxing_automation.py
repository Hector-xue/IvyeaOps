"""领星 weekly advisory automation (P2) — analyse ad/product performance and
produce **structured recommendations only**. It never writes to LingXing.

Split by design:
* deterministic **metric aggregation** (code) — pulls SP campaigns + the last
  N days of campaign reports through the gateway (cache-friendly: past dates are
  immutable), aggregates spend/sales/ACOS/CTR/CVR per campaign;
* **LLM judgement** (``ai_synthesis_service.generate_text``) — turns the metric
  table into a strict-JSON proposal list (action + before→after + rationale +
  expected impact + confidence + risk), bounded by the configured guardrails.

Proposals are persisted to ``lingxing_auto_runs`` and surfaced in the UI. When
the operate switch is on (P3) these same proposals feed the triple-review +
human-confirm execution path; in P2 they are advisory.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from app.core import hub_settings as _hs
from app.services import lingxing_data as _data
from app.services import lingxing_service as _gw
from app.services.bi.ownership import parse_sids
from app.services.bi.values import number
from app.services.report_currency import ad_fact, declared, verify_ad_page

logger = logging.getLogger("ivyea.services.lingxing_automation")

_run_lock = asyncio.Lock()


# --- persistence ------------------------------------------------------------
def _save_run(run: Dict[str, Any]) -> None:
    conn = _gw.connect()
    try:
        conn.execute(
            "INSERT OR REPLACE INTO lingxing_auto_runs "
            "(id,started_at,finished_at,status,trigger,scope_json,metrics_json,"
            "proposals_json,summary,error) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (run["id"], run.get("started_at"), run.get("finished_at"), run.get("status"),
             run.get("trigger"), json.dumps(run.get("scope"), ensure_ascii=False, default=str),
             json.dumps(run.get("metrics"), ensure_ascii=False, default=str),
             json.dumps(run.get("proposals"), ensure_ascii=False, default=str),
             run.get("summary", ""), run.get("error", "")))
        conn.commit()
    finally:
        conn.close()


def list_runs(limit: int = 30) -> List[Dict[str, Any]]:
    conn = _gw.connect()
    try:
        cur = conn.execute(
            "SELECT id,started_at,finished_at,status,trigger,summary,error "
            "FROM lingxing_auto_runs ORDER BY started_at DESC LIMIT ?", (int(limit),))
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]
    finally:
        conn.close()


def get_run(run_id: str) -> Optional[Dict[str, Any]]:
    conn = _gw.connect()
    try:
        cur = conn.execute("SELECT * FROM lingxing_auto_runs WHERE id=?", (run_id,))
        row = cur.fetchone()
        if not row:
            return None
        cols = [c[0] for c in cur.description]
        d = dict(zip(cols, row))
    finally:
        conn.close()
    for k in ("scope_json", "metrics_json", "proposals_json"):
        try:
            d[k[:-5]] = json.loads(d.pop(k) or "null")
        except Exception:
            d[k[:-5]] = None
    return d


# --- metric collection (deterministic) --------------------------------------
async def _campaign_rows(sid: int, day: Optional[str] = None, ttl: Optional[int] = None):
    """与优化器共用广告页校验，缺页或同日活动重复不能作为完整窗口。"""
    dataset = "sp_campaign_report" if day else "sp_campaigns"
    limit = 300 if day else 200
    expected = None
    seen = set()
    for offset in range(0, 30000, limit):
        params = {"sid": sid, "length": limit, "offset": offset}
        if day:
            params["report_date"] = day
        page = await _data.fetch_dataset(dataset, params, ttl=ttl)
        rows = verify_ad_page(page, sid, offset, limit, day, expected)
        if page.get("metric_quality", "complete") != "complete":
            raise _gw.LingXingError("广告指标不完整，暂停生成建议")
        expected = page.get("total")
        for row in rows:
            cid = str(row.get("campaign_id") or "").strip()
            if not cid or cid in seen:
                raise _gw.LingXingError("广告活动编号缺失或重复，暂停生成建议")
            seen.add(cid)
            yield cid, row
        if len(rows) < limit or str(offset + len(rows)) == str(expected):
            return
    raise _gw.LingXingError("活动数据超过可核对上限，暂停生成建议")


async def _collect_store(sid: int, days: int) -> List[Dict[str, Any]]:
    base = {cid: row async for cid, row in _campaign_rows(sid)}
    agg: Dict[str, Dict[str, float]] = {}
    today = datetime.now(timezone.utc)
    for d in range(1, days + 1):
        day = (today - timedelta(days=d)).strftime("%Y-%m-%d")
        async for cid, row in _campaign_rows(sid, day, 7 * 86400 if d > 3 else 6 * 3600):
            fact = ad_fact(row)
            impressions = number(row.get("impressions"), "impressions")
            if impressions is None:
                raise _gw.LingXingError("广告曝光次数缺失，暂停生成建议")
            if cid not in base or declared(base[cid]) != fact["currency"]:
                raise _gw.LingXingError("广告活动或预算与报表币种无法核对，暂停生成建议")
            a = agg.setdefault(cid, {"spend": 0, "sales": 0, "orders": 0, "clicks": 0, "impressions": 0})
            a["spend"] += fact["cost"]
            a["sales"] += fact["sales"]
            a["orders"] += fact["orders"]
            a["clicks"] += fact["clicks"]
            a["impressions"] += impressions
    out: List[Dict[str, Any]] = []
    for cid, m in agg.items():
        spend, sales, clicks, impr, orders = (m["spend"], m["sales"], m["clicks"],
                                              m["impressions"], m["orders"])
        b = base[cid]
        budget = number(b.get("daily_budget"), "spend")
        if budget is None:
            raise _gw.LingXingError("活动预算缺失，暂停生成建议")
        out.append({
            "sid": sid, "campaign_id": cid, "currency": declared(b), "name": b.get("name"),
            "state": b.get("state"), "daily_budget": budget, "targeting_type": b.get("targeting_type"),
            "spend": round(spend, 2), "sales": round(sales, 2), "orders": int(orders),
            "clicks": int(clicks), "impressions": int(impr),
            "acos": round(spend / sales, 4) if sales else None,
            "roas": round(sales / spend, 2) if spend else None,
            "ctr": round(clicks / impr, 4) if impr else None,
            "cvr": round(orders / clicks, 4) if clicks else None,
        })
    # include campaigns with no spend too (state context), but spend-sorted first
    out.sort(key=lambda x: x["spend"], reverse=True)
    return out


async def _collect(sids: List[int], days: int, max_campaigns: int,
                   problems: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """problems 收集取数失败的原因：一家都没取到和「确实没有广告」必须分得开。"""
    rows: List[Dict[str, Any]] = []
    problems = problems if problems is not None else []
    for sid in sids:
        try:
            rows.extend(await _collect_store(sid, days))
        except (_gw.LingXingError, ValueError) as exc:
            problems.append(str(exc))
    if problems:
        return []
    if len({r["currency"] for r in rows}) > 1:
        raise _gw.LingXingError("多种币种不能直接按花费排序，请分币种选择店铺")
    rows.sort(key=lambda x: x["spend"], reverse=True)
    return rows[:max_campaigns]


# --- LLM advisory -----------------------------------------------------------
def _build_prompt(metrics: List[Dict[str, Any]], days: int, max_pct: int) -> str:
    table = json.dumps(metrics, ensure_ascii=False, indent=1)
    return f"""你是资深亚马逊广告优化师。下面是最近 {days} 天、按花费排序的 SP 广告活动聚合数据（JSON）。
请基于数据给出**针对性的调整建议**（仅建议，不执行）。

数据：
{table}

要求：
1. 只针对数据充分、有明确问题/机会的活动提建议；数据太少或无明显信号的不要硬提。
2. 每条建议的预算/出价改动幅度**不得超过 ±{max_pct}%**（护栏）。
3. action 取值：decrease_budget | increase_budget | pause | enable | keep。
4. 给出量化依据（引用 ACOS/ROAS/CTR/CVR/花费/订单）与预期影响、置信度(0~1)、风险(low/medium/high)。
5. **只输出 JSON**，不要任何额外文字，结构如下：
{{
  "summary": "一句话总体判断，40 字以内，不要引用编号",
  "proposals": [
    {{
      "sid": <int>, "campaign_id": "<str>", "campaign_name": "<str>",
      "metric": {{"spend":..,"sales":..,"acos":..,"orders":..}},
      "current": {{"daily_budget":..,"state":".."}},
      "action": "decrease_budget|increase_budget|pause|enable|keep",
      "proposed": {{"daily_budget":..,"state":".."}},
      "change_pct": <number>,
      "rationale": "..", "expected_impact": "..",
      "confidence": <0~1>, "risk": "low|medium|high"
    }}
  ]
}}
若没有任何值得调整的活动，proposals 返回 []。"""


def _parse_json(text: str) -> Dict[str, Any]:
    """Extract the JSON object from a model response (tolerates code fences)."""
    t = text.strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", t, re.DOTALL)
    if m:
        t = m.group(1)
    else:
        i, j = t.find("{"), t.rfind("}")
        if i != -1 and j != -1:
            t = t[i:j + 1]
    return json.loads(t)


def _enforce_guardrails(proposals: List[Dict[str, Any]], max_pct: int) -> List[Dict[str, Any]]:
    """Clamp/flag proposals that violate the hard change cap (advisory backstop)."""
    out = []
    for p in proposals or []:
        try:
            cp = abs(float(p.get("change_pct") or 0))
            if cp > max_pct:
                p["guardrail_flag"] = f"超出幅度上限 {max_pct}%（建议被标记，执行时会被拦截）"
        except (TypeError, ValueError):
            logger.debug("abs 失败（旁路，已忽略）", exc_info=True)
        out.append(p)
    return out


# --- orchestration ----------------------------------------------------------
async def _resolve_sids() -> List[int]:
    raw = (_hs.get("lingxing_auto_stores") or "").replace("，", ",").strip()
    if raw:
        ids = parse_sids(raw)
    else:
        sellers = await _data.fetch_dataset("sellers")
        rows = sellers.get("rows")
        if (sellers.get("partial") or sellers.get("stale") or sellers.get("errors")
                or not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows)
                or any(sellers.get(k) is not None and str(sellers[k]) != str(len(rows)) for k in ("count", "total"))):
            raise _gw.LingXingError("店铺列表不完整，暂停生成建议")
        ids = parse_sids([s.get("sid") for s in rows]) if rows else []
        if len(ids) != len(rows):
            raise _gw.LingXingError("店铺列表有重复，请先核对账号和店铺")
    if not ids or min(ids) <= 0:
        raise _gw.LingXingError("请核对广告建议的店铺范围")
    return ids


def _new_run(trigger: str) -> Dict[str, Any]:
    run = {
        "id": uuid.uuid4().hex[:12],
        "started_at": datetime.now(timezone.utc).isoformat(),
        "finished_at": None, "status": "collecting", "trigger": trigger,
        "scope": None, "metrics": None, "proposals": None, "summary": "", "error": "",
    }
    _save_run(run)
    return run


def _mark_cancelled(run: Dict[str, Any]) -> None:
    # 通知发送期间已有最终结果，不能用取消通知覆盖已提交的完成记录。
    if not run["finished_at"]:
        run.update(status="failed", error="广告建议任务已取消", finished_at=datetime.now(timezone.utc).isoformat())
        _save_run(run)


async def run_once(trigger: str = "manual", *, _run: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Execute one advisory run. Serialised; returns the persisted run dict."""
    async with _run_lock:
        run = _run if _run is not None else _new_run(trigger)
        try:
            if not _gw.is_master_enabled():
                raise _gw.LingXingError("领星集成未启用（总开关关闭）")
            days = int(_hs.get("lingxing_auto_report_days") or 7)
            max_c = int(_hs.get("lingxing_auto_max_campaigns") or 40)
            max_pct = int(_hs.get("lingxing_max_change_pct") or 20)
            sids = await _resolve_sids()
            run["scope"] = {"sids": sids, "days": days, "max_campaigns": max_c}
            problems: List[str] = []
            metrics = await _collect(sids, days, max_c, problems)
            if problems:
                raise _gw.LingXingError(f"领星取数不完整，暂停生成建议：{problems[0]}")
            run["metrics"] = metrics
            run["status"] = "analyzing"
            _save_run(run)

            if not metrics:
                run.update(status="done", summary="窗口内无广告数据，无建议。",
                           proposals=[], finished_at=datetime.now(timezone.utc).isoformat())
                _save_run(run)
                await _notify_run(run)
                return run

            from app.services import lingxing_ai
            prompt = _build_prompt(metrics, days, max_pct)
            provider = _hs.get("lingxing_analysis_provider") or "global"
            raw = await lingxing_ai._review_generate(provider, prompt)
            parsed = _parse_json(raw)
            proposals = _enforce_guardrails(parsed.get("proposals") or [], max_pct)
            run.update(status="done", summary=parsed.get("summary", ""),
                       proposals=proposals, finished_at=datetime.now(timezone.utc).isoformat())
            _save_run(run)
            await _notify_run(run)
            return run
        except asyncio.CancelledError:
            _mark_cancelled(run)
            raise
        except Exception as e:  # noqa: BLE001
            run.update(status="failed", error=str(e)[:500],
                       finished_at=datetime.now(timezone.utc).isoformat())
            _save_run(run)
            await _notify_run(run)
            return run


async def _notify_run(run: Dict[str, Any]) -> None:
    """Best-effort webhook summary when an advisory run finishes (esp. the
    scheduled weekly run, which no one is watching)."""
    try:
        from app.services import lingxing_ai as _op
        if run.get("status") == "failed":
            await _op.send_alert(f"自动化建议运行失败：{run.get('error', '')[:200]}")
        else:
            n = len(run.get("proposals") or [])
            await _op.send_alert(
                f"自动化建议完成（{'定时' if run.get('trigger') == 'scheduled' else '手动'}）："
                f"{n} 条建议。{(run.get('summary') or '')[:150]}")
    except Exception:  # noqa: BLE001
        logger.debug("_op.send_alert 失败（旁路，已忽略）", exc_info=True)


def start_background_run(trigger: str = "manual") -> str:
    """Kick a run without blocking the request; returns the run id immediately."""
    run = _new_run(trigger)
    task = asyncio.create_task(run_once(trigger=trigger, _run=run), name=f"lingxing-auto-{run['id']}")

    def finished(job):
        # 协程第一次运行前或等待串行锁时取消，尚未进入 run_once 的异常处理。
        if job.cancelled():
            _mark_cancelled(run)

    task.add_done_callback(finished)
    return run["id"]


def _int_setting(key: str, default: int, lo: int, hi: int) -> int:
    """0 是有效值（周一 / 0 点 / 整点），不能用 `or default` 兜底。"""
    v = _hs.get(key)
    try:
        n = int(v) if v is not None and v != "" else default
    except (TypeError, ValueError):
        n = default
    return n if lo <= n <= hi else default


def advisory_time() -> "tuple[int, int, int]":
    """(weekday 0=周一…6=周日, 时, 分)。"""
    return (_int_setting("lingxing_auto_weekday", 0, 0, 6), _int_setting("lingxing_auto_hour", 9, 0, 23),
            _int_setting("lingxing_auto_minute", 0, 0, 59))


def due(now: datetime, last_fired_date: Optional[str]) -> bool:
    """到了设定那天的设定时刻、这一小时内、今天还没跑过。每分钟醒一次检查，分钟才不会被错过。"""
    wd, hr, mn = advisory_time()
    return now.weekday() == wd and now.hour == hr and now.minute >= mn and last_fired_date != now.strftime("%Y-%m-%d")


async def scheduler_loop() -> None:
    """Weekly trigger: wakes every minute, fires once on the configured
    weekday+hour:minute. Best-effort; gated by ``lingxing_auto_enabled``."""
    last_fired_date: Optional[str] = None
    while True:
        try:
            if _hs.get("lingxing_auto_enabled") and _gw.is_master_enabled():
                now = datetime.now()
                today = now.strftime("%Y-%m-%d")
                if due(now, last_fired_date):
                    last_fired_date = today
                    logger.info("lingxing auto run firing (%s)", today)
                    await run_once(trigger="scheduled")
        except Exception as e:  # noqa: BLE001
            logger.warning("lingxing auto scheduler error: %s", e)
        await asyncio.sleep(60)
