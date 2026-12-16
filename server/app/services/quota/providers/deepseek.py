"""DeepSeek：按量计费，没有订阅窗口 —— 这里给的是账户余额和峰谷时段。

余额：``GET https://api.deepseek.com/user/balance``（官方文档「查询余额」，2026-12-15 实调）::

    {"is_available": true, "balance_infos": [{"currency": "CNY", "total_balance": "3.40",
      "granted_balance": "0.00", "topped_up_balance": "3.40"}, {"currency": "USD", …}]}

峰谷（官方定价页 2026-12-15 原文）：「空闲时段价格为高峰时段价格的一半。北京时间周一至周五（不含中国
法定节假日）9:00 - 12:00、14:00 - 18:00 为高峰时段；其余时段，包括周末及中国法定节假日全天均为空闲时段。」

这是唯一一家不走本机命令行的：它没有命令行，余额只能问它的公开接口，用的是用户在系统配置里给这家填的
API Key（见 quota/keys.py）。没人填过 DeepSeek 的 Key 就是 status=off，界面不显示。
"""
from __future__ import annotations

from typing import Any, Dict, List

from .. import keys
from ..model import Snapshot, failure

URL = "https://api.deepseek.com/user/balance"
WHERE = "系统配置里填 DeepSeek Key 的地方（IvyeaAgent 设置 → 模型）"

TARIFF: Dict[str, Any] = {
    "tz_offset_h": 8, "tz_label": "北京时间",
    "weekdays": [0, 1, 2, 3, 4],
    "peak": [[9 * 60, 12 * 60], [14 * 60, 18 * 60]],
    "peak_label": "高峰", "off_label": "空闲", "off_note": "半价",
    "note": "北京时间工作日 9–12 点、14–18 点是高峰，其余时间（含周末）空闲、半价。法定节假日全天也是空闲价，这里没排节假日。",
}


def _num(v: Any) -> float:
    try:
        return round(float(v), 2)
    except (TypeError, ValueError):
        return 0.0


def parse_balance(data: Any) -> List[Dict[str, Any]]:
    """只留有钱的币种（两种都是 0 就留人民币那条，显示「¥0.00」）。"""
    rows = []
    for b in (data or {}).get("balance_infos") or []:
        if not isinstance(b, dict) or not b.get("currency"):
            continue
        rows.append({"currency": str(b["currency"]).upper(), "total": _num(b.get("total_balance")),
                     "granted": _num(b.get("granted_balance")), "topped_up": _num(b.get("topped_up_balance"))})
    funded = [r for r in rows if r["total"] > 0]
    if funded:
        return funded
    return [r for r in rows if r["currency"] == "CNY"][:1] or rows[:1]


class DeepSeek:
    id, label, agent, exe, login = "deepseek", "DeepSeek", "", "", WHERE

    async def fetch(self, binary: str = "") -> Snapshot:
        import httpx
        found = keys.api_keys("deepseek")
        if not found:
            return Snapshot(self.id, self.label, status="off", plan="按量计费",
                            next_step="在系统配置里给哪个模型选 DeepSeek 并填 Key 后，这里显示余额")
        last = None
        async with httpx.AsyncClient(timeout=15) as client:
            for key in found:
                try:
                    r = await client.get(URL, headers={"Authorization": f"Bearer {key}", "Accept": "application/json"})
                except httpx.HTTPError as exc:
                    return failure(self.id, self.label, "network", raw=f"{type(exc).__name__}: {exc}")
                if r.status_code in (401, 403):
                    last = r
                    continue                                   # 这个槽的 Key 失效了，试下一个槽
                if r.status_code != 200:
                    return failure(self.id, self.label, "failed", raw=r.text[:300], detail=f"HTTP {r.status_code}")
                try:
                    data = r.json()
                except ValueError:
                    return failure(self.id, self.label, "failed", raw=r.text[:300], detail="回答不是 JSON")
                snap = Snapshot(self.id, self.label, status="no_quota", plan="按量计费",
                                balance=parse_balance(data), tariff=dict(TARIFF))
                snap.balance_ok = bool(data.get("is_available")) if isinstance(data, dict) else None
                return snap
        return failure(self.id, self.label, "bad_key", login=WHERE, raw=(last.text[:300] if last is not None else ""))
