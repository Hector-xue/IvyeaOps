"""数据仓：按需取数、取过的存下来，有效期内同样的查询直接复用，不再扣数据源的点。

用法（取数层在建会话时注入，见 insight/fetch.Session.open、selection/source_sorftime、shared_layer/datasources）::

    wh = warehouse.for_source("sorftime")        # 开关关着 / 不认识的源 → None，调用方照旧直连
    hit = wh.lookup(tool, args)                  # None 或 Hit(data, age_s)
    ...真调一次...
    wh.remember(tool, args, raw_data, cost)      # 只存成功的、有效期 > 0 的

开关在 hub_settings ``data_warehouse``（"1" 开 / "0" 关），默认开：维护者明确要「按需爬取、节约 MCP 费用」。
复用的那几次在报告的数据声明里写明「复用了 N 次 · 最早是 X 前取的」，不冒充新数据。
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any, Dict, Optional

from app.services.warehouse import policy, store

_log = logging.getLogger("ivyea.services.warehouse")

SETTING = "data_warehouse"


def enabled() -> bool:
    from app.core import hub_settings
    value = str(hub_settings.get(SETTING) if hub_settings.get(SETTING) is not None else "1").strip().lower()
    return value not in ("0", "false", "off", "no")


@dataclass
class Hit:
    data: Any
    age_s: float


class Warehouse:
    """一个数据源的读写口。出任何错都只记日志、当作没命中 —— 数据仓坏了不能把取数带崩。

    channel：同一家数据源、不同的客户端（报告 / 选品走 sorftime_service，智能体中转走通用 MCP 客户端）
    交回来的形状不保证一样，存取分开，免得一边读到另一边形状的数据。"""

    def __init__(self, source: str, channel: str = "") -> None:
        self.source = source
        self._ns = f"{source}#{channel}" if channel else source

    def lookup(self, tool: str, args: Optional[Dict[str, Any]], cost: int = 0) -> Optional[Hit]:
        ttl = policy.ttl_for(self.source, tool)
        if ttl <= 0:
            return None
        try:
            got = store.get(policy.key(self._ns, tool, args))
            if not got:
                return None
            data, fetched_at, _stored_ttl = got
            now = time.time()
            if not policy.fresh(fetched_at, ttl, now):     # 按现在的规则判（规则改短了，旧数据立刻不算新）
                return None
            store.count(self.source, hit=True, saved=cost)
            return Hit(data, now - fetched_at)
        except Exception:  # noqa: BLE001
            _log.warning("数据仓读失败（当作没命中）", exc_info=True)
            return None

    def remember(self, tool: str, args: Optional[Dict[str, Any]], data: Any, cost: int = 0) -> None:
        ttl = policy.ttl_for(self.source, tool)
        if ttl <= 0 or data is None or isinstance(data, str):
            return
        try:
            store.put(policy.key(self._ns, tool, args), self._ns, tool, policy.canonical(args), data, ttl, cost)
            store.count(self.source, hit=False)
        except Exception:  # noqa: BLE001
            _log.warning("数据仓写失败（不影响这次取数）", exc_info=True)


def for_source(source: str, channel: str = "") -> Optional[Warehouse]:
    """开着且这个源有登记过的工具 → 读写口；否则 None（调用方照旧直连）。"""
    if not policy.TTL.get(source):
        return None
    try:
        if not enabled():
            return None
    except Exception:  # noqa: BLE001 — 读不到配置按默认开
        _log.warning("读数据仓开关失败，按默认开", exc_info=True)
    return Warehouse(source, channel)


def summary(calls: list) -> str:
    """报告数据声明里的一句：这次有几次调用复用了数据仓、最早是多久前取的。没有复用返回空串。"""
    hits = [c for c in calls if c.get("cached")]
    if not hits:
        return ""
    oldest = max(c.get("age_s") or 0 for c in hits)
    saved = sum(c.get("saved") or 0 for c in hits)
    return (f"其中 {len(hits)} 次复用了数据仓里已取过的数据（最早是 {policy.age_text(oldest)}取的），"
            f"没再扣点{f'，省了约 {saved} 点' if saved else ''}。")
