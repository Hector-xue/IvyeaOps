"""实时汇率：1688 报价是人民币，站点售价是本地币，算利润前要换算。

为什么不写死：2026-12-02 美元兑人民币 6.68，写死成常见的 7.2 会让采购成本少算 7%，
毛利率跟着虚高。来源是 open.er-api.com（免费、无需密钥），只发币种代码，不带任何用户数据。

缓存 12 小时（内存 + 数据目录里一份文件，重启后还能用）；取不到时用最近一次成功的值并标「旧汇率」，
连旧的都没有就返回 None —— 调用方要如实说「汇率没取到」，不能拿一个猜的数顶上。
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import Any, Dict, Optional

import httpx

logger = logging.getLogger("ivyea.services.selection.fx")

_URL = "https://open.er-api.com/v6/latest/USD"
_TTL_S = 12 * 3600
_TIMEOUT_S = 8.0
_mem: Dict[str, Any] = {}
# 锁按事件循环懒建：Python 3.9 的 asyncio.Lock() 在创建时就绑定当前循环，模块级创建会在
# 「别的测试 asyncio.run 关掉循环之后才首次导入」时直接报 no current event loop。
_locks: Dict[int, asyncio.Lock] = {}


def _lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _locks.get(id(loop))
    if lock is None:
        _locks.clear()
        lock = _locks[id(loop)] = asyncio.Lock()
    return lock

#: 站点代码 → 币种。站点代码沿用 IvyeaOps 的写法（英国是 UK）。
SITE_CURRENCY = {
    "US": "USD", "CA": "CAD", "MX": "MXN", "BR": "BRL", "UK": "GBP", "GB": "GBP",
    "DE": "EUR", "FR": "EUR", "IT": "EUR", "ES": "EUR", "NL": "EUR", "BE": "EUR", "IE": "EUR",
    "SE": "SEK", "PL": "PLN", "TR": "TRY", "JP": "JPY", "AU": "AUD", "SG": "SGD", "IN": "INR",
    "AE": "AED", "SA": "SAR", "EG": "EGP",
}


def currency_of(site: str) -> str:
    return SITE_CURRENCY.get((site or "US").strip().upper(), "USD")


def _cache_file() -> Path:
    from app.core.config import settings
    return Path(settings.data_dir) / "fx_rates_cache.json"


def _load_file() -> Dict[str, Any]:
    try:
        return json.loads(_cache_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_file(data: Dict[str, Any]) -> None:
    try:
        path = _cache_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        logger.warning("汇率缓存写盘失败（不影响本次计算）", exc_info=True)


async def _fetch() -> Optional[Dict[str, Any]]:
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT_S) as client:
            resp = await client.get(_URL)
            resp.raise_for_status()
            body = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("实时汇率获取失败：%s", exc)
        return None
    rates = body.get("rates") if isinstance(body, dict) else None
    if body.get("result") != "success" or not isinstance(rates, dict) or not rates.get("CNY"):
        logger.warning("实时汇率返回异常：%s", str(body)[:200])
        return None
    return {"rates": rates, "fetched_at": int(time.time()), "updated": str(body.get("time_last_update_utc") or "")}


async def _rates() -> Dict[str, Any]:
    """{"rates": {...以 USD 为基准...}, "fetched_at", "updated", "stale": bool}；彻底没有时 rates 为空。"""
    async with _lock():
        now = time.time()
        cached = _mem or _load_file()
        if cached.get("rates") and now - cached.get("fetched_at", 0) < _TTL_S:
            _mem.update(cached)
            return {**cached, "stale": False}
        fresh = await _fetch()
        if fresh:
            _mem.clear()
            _mem.update(fresh)
            _save_file(fresh)
            return {**fresh, "stale": False}
        if cached.get("rates"):
            return {**cached, "stale": True}
        return {"rates": {}, "fetched_at": 0, "updated": "", "stale": True}


async def cny_per(currency: str) -> Dict[str, Any]:
    """1 单位 currency 值多少人民币。返回 {"rate": float|None, "currency", "updated", "stale"}。"""
    currency = (currency or "USD").upper()
    data = await _rates()
    rates = data.get("rates") or {}
    cny, base = rates.get("CNY"), (1.0 if currency == "USD" else rates.get(currency))
    rate = round(float(cny) / float(base), 6) if cny and base else None
    return {"rate": rate, "currency": currency, "updated": data.get("updated") or "", "stale": bool(data.get("stale"))}
