"""BI 同步：把领星「产品表现」按「每店每天」攒进本地数据仓。

规则
----
* 回填窗口 = 最近 ``bi_backfill_days`` 天（含今天）。**新的天先拉**：开启后几分钟内
  就能看到最近一周，而不是等十几分钟回填完才有东西。
* 哪些天要（重）拉：
    - 从没拉过 / 上次失败且过了 30 分钟；
    - 最近 3 天：亚马逊的 Sessions、退款会回补，超过 6 小时就重拉；今天超过 1 小时重拉；
    - 折算币种换了（行里的 currency 与当前设置不同）。
* 限流：领星文档要求串行、单店请求间隔 ≥1 秒。这里每次调用后睡 1.2 秒，整轮串行。
* 领星连不上（换令牌失败）时**整轮停下**，不对每个店挨个撞墙；下一轮再看。
* 每轮最多调 ``_MAX_CALLS_PER_ROUND`` 次，剩下的下一轮继续 —— 回填期间也不会长时间
  独占领星配额。
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import date, timedelta
from typing import Any, Dict, List, Optional

from app.core import hub_settings as _hs
from app.core import marketplaces as _mkt
from app.services import lingxing_data as _data
from app.services import lingxing_openapi as _openapi
from app.services import lingxing_service as _gw
from app.services import store_accounts
from app.services.bi import business_time, source, warehouse, ownership

logger = logging.getLogger("ivyea.services.bi.sync")

_CALL_GAP_S = 1.2
_MAX_CALLS_PER_ROUND = 300
_RETRY_ERROR_AFTER_S = 1800
_RECENT_DAYS = 3
_RECENT_REFRESH_S = 6 * 3600
_TODAY_REFRESH_S = 3600
_LOOP_INTERVAL_S = 600

#: 当前这一轮的进度（给页面看「正在同步 37/120」）。
_progress: Dict[str, Any] = {"running": False, "done": 0, "total": 0, "started_at": 0.0,
                             "finished_at": 0.0, "last_error": "", "trigger": ""}
_lock = asyncio.Lock()


def currency() -> str:
    return warehouse.current_currency()


def backfill_days() -> int:
    try:
        return max(7, min(int(_hs.get("bi_backfill_days") or 90), 730))
    except (TypeError, ValueError):
        return 90


def window(today: Optional[date] = None, days: Optional[int] = None) -> List[str]:
    """最近 N 天（含今天），新的在前。"""
    today = today or date.today()
    n = days or backfill_days()
    return [(today - timedelta(days=i)).isoformat() for i in range(n)]


def plan(sids: List[int], *, today: Optional[date] = None, now: Optional[float] = None,
         days: Optional[int] = None, cur: Optional[str] = None) -> List[tuple]:
    """算出这一轮要拉的 (sid, day) 列表，新的天在前。纯函数，便于测试。"""
    now = now if now is not None else time.time()
    if today is None:
        stores = warehouse.stores()
        groups = {}
        for sid in sids:
            groups.setdefault(business_time.today([stores.get(sid, {})], now), []).append(sid)
        return sorted((item for day, group in groups.items()
                       for item in plan(group, today=day, now=now, days=days, cur=cur)),
                      key=lambda v: v[1], reverse=True)
    cur = cur or currency()
    stores = warehouse.stores()
    win = window(today, days)
    states = warehouse.sync_states(sids, win)
    recent = set(win[:_RECENT_DAYS])
    todo: List[tuple] = []
    for day in win:
        for sid in sids:
            st = states.get((sid, day))
            if st is None:
                todo.append((sid, day))
                continue
            age = now - float(st.get("synced_at") or 0)
            if st.get("status") != "ok" or st.get("error"):
                if now - float(st.get("failed_at") or st.get("synced_at") or 0) > _RETRY_ERROR_AFTER_S:
                    todo.append((sid, day))
                continue
            if st.get("currency") and st["currency"] != cur:
                todo.append((sid, day))
            elif day < today.isoformat() and business_time.today(
                    [stores.get(sid, {})], st.get("synced_at") or 0).isoformat() <= day:
                todo.append((sid, day))
            elif day == today.isoformat() and age > _TODAY_REFRESH_S:
                todo.append((sid, day))
            elif day in recent and age > _RECENT_REFRESH_S:
                todo.append((sid, day))
    return todo


async def _store_list() -> List[Dict[str, Any]]:
    """新同步以本次完整账号清单为准，旧缓存不能新增或恢复授权。"""
    scopes = ownership.identities()
    res = await _data.fetch_dataset("sellers", {}, caller="bi", force=True)
    rows = res.get("rows")
    if res.get("partial"):
        raise ValueError("店铺清单不完整，请重新确认授权")
    if not isinstance(rows, list) or any(res.get(k) for k in ("errors", "error", "stale")):
        return []
    if res.get("total") != len(rows) and not (rows and res.get("total") is None):
        raise ValueError("店铺授权清单数量未核实，请重新同步")
    out = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("领星店铺清单格式异常")
        ownership.site(row)
        meta = _mkt.store_meta(row)
        meta["seller_account_id"] = row.get("seller_account_id") or ""
        sid = meta["sid"]
        ownership.owner(sid, scopes)
        account = store_accounts.by_index(store_accounts.split_sid(sid)[0])
        if not account or meta["erp_account"] != account.id or not ownership.site(meta):
            raise ValueError("领星店铺清单的授权账号或站点不符")
        out.append(meta)
    if scopes != ownership.identities() or len({s["sid"] for s in out}) != len(out):
        raise ValueError("领星账号变化或店铺编号重复，请刷新")
    warehouse.save_stores(out, snapshot=True, scopes=scopes)
    return out


async def verified_store_list(scopes):
    """增量和回补共用授权核对。网络异常不能撤销已有授权。"""
    try:
        return await _store_list()
    except (_gw.LingXingError, ValueError) as exc:
        # 明确拒绝、部分授权、身份或清单冲突仍须停用旧范围。
        if (isinstance(exc, ValueError) or _openapi.denied(str(exc))) and scopes == ownership.identities():
            warehouse.save_stores([], snapshot=True, scopes=scopes)
        raise


def status() -> Dict[str, Any]:
    conn = _openapi.connection_state()
    with warehouse.read_snapshot():
        stores = list(warehouse.stores().values())
        scope_id = warehouse.scope_id()
        account_id = ownership.digest(ownership.identities())
        cur = currency()
        coverage = warehouse.coverage(cur)
        codes = warehouse.report_currencies()
        if codes and cur not in codes:
            cur = codes[0]
            coverage = warehouse.coverage(cur)
        if len(codes) > 1:
            coverage = warehouse.coverage()
    progress = dict(_progress)
    if progress.pop("account", account_id) != account_id:
        progress = {"running": False, "done": 0, "total": 0, "started_at": 0.0,
                    "finished_at": 0.0, "last_error": "", "trigger": ""}
    return {
        "enabled": bool(_hs.get("bi_sync_enabled")),
        "scope_id": scope_id,
        "account_id": account_id,
        "lingxing_configured": _openapi.is_configured(),
        "lingxing_enabled": _gw.is_master_enabled(),
        "connection": conn,
        "currency": cur,
        "backfill_days": backfill_days(),
        "progress": progress,
        "coverage": coverage,
        "currencies": codes,
        "stores": stores,
        "business_end": (business_time.today(stores) - timedelta(days=1)).isoformat(),
    }


async def sync_once(*, trigger: str = "scheduled", max_calls: int = _MAX_CALLS_PER_ROUND) -> Dict[str, Any]:
    """跑一轮。同时只允许一轮（手动触发撞上后台那轮时直接返回当前进度）。"""
    if _lock.locked():
        return {"skipped": "running", "progress": status()["progress"]}
    async with _lock:
        _progress.update(running=True, done=0, total=0, started_at=time.time(),
                         last_error="", trigger=trigger, account=ownership.digest(ownership.identities()))
        try:
            if not (_openapi.is_configured() and _gw.is_master_enabled()):
                _progress["last_error"] = "领星未配置或数据总开关未开"
                return {"skipped": "lingxing_off"}
            scopes = ownership.identities()
            try:
                stores = await verified_store_list(scopes)
            except (_gw.LingXingError, ValueError) as exc:
                _progress["last_error"] = str(exc)
                return {"skipped": "store_list_failed"}
            if scopes != ownership.identities():
                _progress["last_error"] = "领星授权或币种已变化，请重新同步"
                return {"skipped": "scope_changed"}
            sids = [s["sid"] for s in stores]
            if not sids:
                # 只有 _store_list 核实 total=0 的完整清单能够停用全部店铺。
                _progress["last_error"] = "没有取得可用的 API 店铺，请核对连接和授权范围"
                return {"skipped": "no_stores"}
            todo = plan(sids)[:max_calls]
            _progress["total"] = len(todo)
            cur = currency()
            scope_id = warehouse.scope_id()
            for sid, day in todo:
                if scope_id != warehouse.scope_id() or cur != currency():
                    _progress["last_error"] = "领星授权或币种已变化，请重新同步"
                    break
                try:
                    rows = await source.fetch_store_day(sid, day, cur)
                    if scope_id != warehouse.scope_id() or cur != currency():
                        _progress["last_error"] = "领星授权或币种已变化，请重新同步"
                        break
                    warehouse.replace_day(sid, day, cur, rows, scopes=scopes)
                except (_gw.LingXingError, ValueError) as exc:
                    msg = str(exc)
                    if scope_id != warehouse.scope_id() or cur != currency():
                        _progress["last_error"] = "领星授权或币种已变化，请重新同步"
                        break
                    warehouse.mark_error(sid, day, cur, msg, scopes=scopes)
                    _progress["last_error"] = msg
                    # 令牌换不到 = 整个账号连不上：停下整轮，别挨个店撞墙
                    if _openapi.connection_state().get("ok") is False:
                        logger.info("BI 同步暂停：领星连不上（%s）", msg)
                        _progress["done"] += 1     # 这次失败的尝试也算进度，页面别显示 0/N
                        break
                except Exception as exc:   # noqa: BLE001 — 单天出错不拖垮整轮
                    logger.warning("BI 同步 %s %s 异常：%s", sid, day, exc, exc_info=True)
                    _progress["last_error"] = "产品表现读取失败，请检查店铺及日期"
                    if scope_id != warehouse.scope_id() or cur != currency():
                        break
                    warehouse.mark_error(sid, day, cur, _progress["last_error"], scopes=scopes)
                _progress["done"] += 1
                await asyncio.sleep(_CALL_GAP_S)
            return {"done": _progress["done"], "total": _progress["total"]}
        finally:
            _progress.update(running=False, finished_at=time.time())


async def scheduler_loop() -> None:
    """后台循环。开关每轮重新读：配置页改完不用重启服务。"""
    await asyncio.sleep(120)   # 让开机先稳下来，别和驾驶舱预热抢领星配额
    while True:
        try:
            if _hs.get("bi_sync_enabled"):
                await sync_once(trigger="scheduled")
        except asyncio.CancelledError:
            raise
        except Exception:   # noqa: BLE001
            logger.warning("BI 同步循环异常（已忽略，下一轮再试）", exc_info=True)
        await asyncio.sleep(_LOOP_INTERVAL_S)
