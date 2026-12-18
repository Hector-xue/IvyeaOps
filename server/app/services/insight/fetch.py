"""报告取数：一次报告共用一个 Sorftime MCP 连接，每次调用记下工具、成败、扣点。

金额币种：数据源文档把 price / fba_fee / platform_fee / 趋势 Price 等都标成「(USD)」，但 2026-12-02 用日本站
实测（ヨガマット 首位 price=1485、fba_fee=675、cpc=62、趋势价格 1631~2080）全是**站点本币**，文档是模板误写。
报告一律按站点币种显示金额。

扣点按 common_usage_query 前后对比实测的单价记（见 COST；2026-12-02 测，2026-12-03 生产实跑发现
product_trend 是 10 点不是 5 点 —— 按月、按天都是 10，逐个调用复测过，其余接口复测一致）；同时段别的任务也在
调用时，账户余额差不准，所以不用余额差算「这次花了多少」。
"""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Dict, List, Optional, Sequence, Tuple

import httpx

from app.services import sorftime_service as st

_log = logging.getLogger("ivyea.services.insight.fetch")

#: 每次成功调用扣的点（2026-12-02 实测）。失败不扣。
COST: Dict[str, int] = {
    "keyword_detail": 1, "keyword_trend": 5, "keyword_extends": 1, "keyword_search_results": 1,
    "category_search_from_product_name": 1, "similar_product_feature": 5, "potential_product": 2,
    "product_detail": 1, "product_trend": 10, "product_traffic_terms": 1, "competitor_product_keywords": 1,
    "product_reviews": 5, "product_content": 1, "product_variations": 2, "category_report": 2,
    "category_products": 10, "product_customers_say": 1, "ali1688_similar_product": 1,
}

#: 同一会话里同时在途的调用数上限（Sorftime 并发太多会超时）
PARALLEL = 4


def configured() -> bool:
    from app.services.selection import sources
    return sources.configured("sorftime")


def cost_of(calls: Sequence[str]) -> int:
    return sum(COST.get(c, 0) for c in calls)


class Session:
    """``async with Session.open() as s: data, err = await s.call(tool, args)``。失败不抛。"""

    def __init__(self, client: Any, on_spent: Optional[Any] = None, warehouse: Optional[Any] = None) -> None:
        self._client = client
        # 数据仓（services/warehouse）：只有 open() 注入；直接构造的会话（测试、别处临时用）不读不写，行为和以前一样
        self._wh = warehouse
        self._ids = 100
        # 惰性建：Python 3.9 的 Semaphore() 在构造时就去拿当前事件循环，在协程外建会抛
        # 「There is no current event loop」（3.10+ 才改成首次使用时绑定）
        self._gate: Optional[asyncio.Semaphore] = None
        self._on_spent = on_spent
        self.calls: List[Dict[str, Any]] = []
        self._transport: List[str] = []       # 「连不上 / 超时」的原始错误，见 unreachable()

    @classmethod
    @asynccontextmanager
    async def open(cls, on_spent: Optional[Any] = None) -> AsyncIterator["Session"]:
        if not configured():
            raise RuntimeError("这份报告需要 Sorftime 数据：到 系统配置 → 市场数据 填 Sorftime Key")
        from app.services import warehouse
        async with st._make_client() as client:
            yield cls(client, on_spent, warehouse.for_source("sorftime"))

    async def call(self, tool: str, args: Dict[str, Any]) -> Tuple[Any, Optional[str]]:
        """返回 (unwrap 之后的数据, 错误)。拿到说明文字而不是数据也算错误。

        失败分三种记在 calls[i]["kind"] 里：transport（超时 / 连不上，跟这个词、这个 ASIN 无关）、
        service（Sorftime 回了错误）、nodata（回的是一句说明而不是数据）。上层报「查不到」之前先看
        是不是 transport —— 连不上时说「没有这个词的数据，换个说法」是在误导人。"""
        kind: Optional[str] = None
        if self._wh is not None:
            hit = self._wh.lookup(tool, args, COST.get(tool, 0))
            if hit is not None:     # 有效期内取过同样的查询：直接用，不扣点；数据声明里写明复用了几次、多久以前取的
                self.calls.append({"tool": tool, "ok": True, "cost": 0, "error": None, "kind": None,
                                   "cached": True, "age_s": round(hit.age_s), "saved": COST.get(tool, 0)})
                if self._on_spent:
                    self._on_spent(self.spent())
                return st.unwrap(hit.data), None
        if self._gate is None:
            self._gate = asyncio.Semaphore(PARALLEL)
        async with self._gate:
            self._ids += 1
            try:
                data = await asyncio.wait_for(st._call_tool(self._client, tool, args, self._ids), timeout=st._TOOL_TIMEOUT)
                err: Optional[str] = None
            except (asyncio.TimeoutError, httpx.TimeoutException):
                data, err, kind = None, f"{tool} 超时", "transport"
            except (httpx.TransportError, OSError) as exc:
                data, err, kind = None, f"{tool}: {exc}", "transport"
            except Exception as exc:  # noqa: BLE001 — MCP 层的错误（Key 无效、点数不足、参数错）照原文给出
                data, err, kind = None, f"{tool}: {exc}", "service"
        if err:
            _log.warning("sorftime/%s failed (%s): %s", tool, kind, err[:200])
            if kind == "transport":
                self._transport.append(err)
        if err is None and isinstance(data, str):
            err, kind = f"{tool} 返回的不是数据：{data.strip()[:120]}", "nodata"
            data = None
        ok = err is None
        if ok and self._wh is not None:
            self._wh.remember(tool, args, data, COST.get(tool, 0))
        self.calls.append({"tool": tool, "ok": ok, "cost": COST.get(tool, 0) if ok else 0,
                           "error": None if ok else str(err)[:200], "kind": kind})
        if self._on_spent:
            self._on_spent(self.spent())
        return (st.unwrap(data) if ok else None), err

    async def many(self, jobs: Sequence[Tuple[str, Dict[str, Any]]]) -> List[Tuple[Any, Optional[str]]]:
        """并发跑一批互不依赖的调用，按顺序返回。"""
        return list(await asyncio.gather(*(self.call(t, a) for t, a in jobs)))

    def spent(self) -> int:
        return sum(c["cost"] for c in self.calls)

    def failures(self) -> List[str]:
        return [f"{c['tool']}：{c['error']}" for c in self.calls if not c["ok"]]

    def unreachable(self, *errors: Optional[str]) -> Optional[str]:
        """导致报错的那几个调用里有「连不上 / 超时」的，给一句照实说的报错；否则 None（交给调用方说「查不到」）。
        errors 传那几个调用返回的错误；不传就看这次所有调用。"""
        wanted = {e for e in errors if e}
        bad = [e for e in self._transport if not errors or e in wanted]
        if not bad:
            return None
        return (f"连不上 Sorftime（{bad[0][:120]}）：是网络或对方服务的问题，"
                "不是这个词 / ASIN 没数据，稍后重试")


# ── 解析小工具（-1 = 没数据；0 是真实的 0）────────────────────────────────────

def num(value: Any) -> Optional[float]:
    from app.services.selection.parse import num as _num
    return _num(value)


def val(value: Any) -> Optional[float]:
    from app.services.selection.parse import val as _val
    return _val(value)


def text(value: Any) -> str:
    return str(value).strip() if value not in (None, "") else ""


def rec(data: Any) -> Dict[str, Any]:
    if isinstance(data, dict):
        return data
    if isinstance(data, list) and data and isinstance(data[0], dict):
        return data[0]
    return {}


def lst(data: Any) -> List[Dict[str, Any]]:
    if isinstance(data, list):
        return [r for r in data if isinstance(r, dict)]
    if isinstance(data, dict):
        for key in ("products", "items", "list", "data", "rows"):
            if isinstance(data.get(key), list):
                return [r for r in data[key] if isinstance(r, dict)]
    return []


def series(flat: Any) -> List[Tuple[str, float]]:
    """平铺时间序列 → [(YYYY-MM 或 YYYY-MM-DD, 值)]，丢掉 -1。月度的去掉日。"""
    out = []
    for key, value in st.flat_series(flat):
        out.append((key[:7], value) if key.endswith("-01") and len(key) == 10 and _is_month_key(flat) else (key, value))
    return out


def _is_month_key(flat: Any) -> bool:
    if isinstance(flat, list) and flat:
        return len(str(flat[0]).strip()) == 6
    return False
