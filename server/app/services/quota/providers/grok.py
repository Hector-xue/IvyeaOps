"""Grok：`grok agent --no-leader stdio`（ACP over stdio）：initialize → authenticate(cached_token) → _x.ai/billing。

计费回答：result.config.currentPeriod{type, start, end} + creditUsagePercent（缺省 = 0%），订阅档在 subscription_tier。
没登录时 billing 回 error「Authentication required」。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Optional

from .. import proc
from ..model import Snapshot, Window, failure, mask_account

STEPS = [
    {"jsonrpc": "2.0", "id": 1, "method": "initialize",
     "params": {"protocolVersion": 1, "clientCapabilities": {}, "clientInfo": {"name": "ivyea-ops", "version": "1"}}},
    {"jsonrpc": "2.0", "id": 2, "method": "authenticate", "params": {"methodId": "cached_token"}},
    {"jsonrpc": "2.0", "id": 3, "method": "_x.ai/billing", "params": {}},
]


def _ts(iso: Any) -> Optional[float]:
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def parse_billing(result: Dict[str, Any]) -> Optional[Window]:
    cfg = (result or {}).get("config") or {}
    period = cfg.get("currentPeriod") or {}
    if not period.get("end"):
        return None
    used = cfg.get("creditUsagePercent")
    used = float(used) if isinstance(used, (int, float)) else 0.0
    short = any(t in str(period.get("type") or "").upper() for t in ("HOUR", "5H"))
    return Window("session" if short else "weekly", "当前会话（5 小时）" if short else "本周",
                  max(0.0, min(100.0, used)), _ts(period.get("end")))


class Grok:
    id, label, agent, exe, login = "grok", "Grok", "grok", "grok", "grok login"

    async def fetch(self, binary: str) -> Snapshot:
        try:
            got = await proc.rpc(binary, ["agent", "--no-leader", "stdio"], STEPS, timeout=30, stop_on_error=False,
                                  soft={2: 8.0})
        except proc.RpcTimeout as e:
            return failure(self.id, self.label, "unsupported" if 1 not in e.got else "timeout", raw=e.stderr)
        auth = got.get(2) or {}
        meta = ((auth.get("result") or {}).get("_meta") or {})
        billing = got.get(3) or {}
        if "error" in billing or "error" in auth:
            err = billing.get("error") or auth.get("error") or {}
            msg = f"{err.get('message') or ''} {err.get('data') or ''}".strip()
            if proc.looks_logged_out(msg):
                return failure(self.id, self.label, "not_logged_in", login=self.login, raw=msg)
            return failure(self.id, self.label, "failed", raw=msg)
        res = billing.get("result") or {}
        plan = str(res.get("subscription_tier") or meta.get("subscription_tier") or "")
        if "api" in str(meta.get("auth_mode") or "").lower():
            return Snapshot(self.id, self.label, status="no_quota", plan="API Key", next_step="按用量计费，没有订阅额度窗口")
        win = parse_billing(res)
        snap = Snapshot(self.id, self.label, plan=plan, account=mask_account(str(meta.get("email") or "")))
        if plan.lower() == "free":
            # 2026-12-17 实测：周额度 3% 时连着调两次，第二次就说用完了；轻用约 1.5 分钟放行，连着用能挡将近 20 分钟。
            # 这个限制计费接口不给（撞上之后还是 3%）。
            snap.note = "免费档另有一个这里读不到的短时限流：轻用一两分钟恢复，连着用能挡十几二十分钟"
        if win:
            snap.windows = [win]
        else:
            snap.status, snap.next_step = "no_quota", "这个账号没有订阅额度周期"
        return snap
