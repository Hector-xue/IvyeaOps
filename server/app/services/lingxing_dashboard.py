"""领星 广告数据大盘 — cross-store/campaign aggregation.

Reuses the gateway read layer (cache-friendly: past-day reports are immutable)
to aggregate SP campaign reports over a window into: headline totals, per-store
rollup, top campaigns, and a per-day trend. Pure read; no writes.

**界面上已经没有调用方了**（2026-08-29）。领星板块并进运营驾驶舱时，它的「大盘」
标签撤掉了，由驾驶舱的广告看板承接 —— ``ads_board_service`` 是这个模块的严格超集
（同一批 SP 日报表、同样的 ``1..days`` 窗口，另外多出目标 ACOS、今日预算进度、
异常标注和小时曲线）。

兼容旧工具和路由，使用同一套看板数据。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional


async def dashboard(sids: Optional[List[int]] = None, days: int = 7) -> Dict[str, Any]:
    """保留旧工具字段，所有消费者共享翻页、店铺权限、站点和币种规则。"""
    from app.services import ads_board_service
    result = await ads_board_service.board(sids, days=days, caller="tool")
    return {k: result[k] for k in (
        "scope", "totals", "prev_totals", "by_store", "by_campaign", "trend",
        "by_currency", "mixed_currency", "quality", "errors", "campaign_count",
    )}
