"""Codex：`codex app-server --stdio` 的本地 JSON-RPC（initialize → account/read → account/rateLimits/read）。

限额回答里每组有 primary / secondary 两个窗口（usedPercent、windowDurationMins、resetsAt 秒级时间戳），
多组时在 rateLimitsByLimitId 里。登录过期时 rateLimits/read 回 error（底下是官方接口的 401）。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from .. import proc
from ..model import Snapshot, Window, failure, mask_account

STEPS = [
    {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"clientInfo": {"name": "ivyea-ops", "version": "1"}}},
    {"jsonrpc": "2.0", "method": "initialized"},
    {"jsonrpc": "2.0", "id": 2, "method": "account/read", "params": {"refreshToken": False}},
    {"jsonrpc": "2.0", "id": 3, "method": "account/rateLimits/read", "params": None},
]


def _span(mins: Any) -> tuple[str, str]:
    try:
        m = int(mins)
    except (TypeError, ValueError):
        return "window", "额度窗口"
    if m <= 360:
        return "session", f"当前会话（{max(1, round(m / 60))} 小时）"
    if 9000 <= m <= 11000:
        return "weekly", "本周"
    if m >= 1440:
        return f"d{m // 1440}", f"{m // 1440} 天窗口"
    return f"h{m // 60}", f"{m // 60} 小时窗口"


def parse_limits(result: Dict[str, Any]) -> List[Window]:
    groups: Dict[str, Any] = {}
    by_id = result.get("rateLimitsByLimitId")
    if isinstance(by_id, dict) and by_id:
        groups.update(by_id)
    elif isinstance(result.get("rateLimits"), dict):
        groups["codex"] = result["rateLimits"]
    out: List[Window] = []
    for gid, entry in groups.items():
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("limitName") or "").strip() or ("" if str(gid).lower() == "codex" else str(gid))
        for slot in ("primary", "secondary"):
            w = entry.get(slot)
            if not isinstance(w, dict) or w.get("usedPercent") is None:
                continue
            key, label = _span(w.get("windowDurationMins"))
            resets = w.get("resetsAt")
            out.append(Window(key + (f":{name.lower()}" if name else ""), label + (f" · {name}" if name else ""),
                              float(w["usedPercent"]), float(resets) if isinstance(resets, (int, float)) else None,
                              scope=name))
    return out


class Codex:
    id, label, agent, exe, login = "codex", "Codex", "codex", "codex", "codex login"

    async def fetch(self, binary: str, codex_home: Optional[str] = None) -> Snapshot:
        """codex_home：多账号读非当前账号时指向那份登录副本（CODEX_HOME）。"""
        env = {"CODEX_HOME": codex_home} if codex_home else None
        try:
            got = await proc.rpc(binary, ["app-server", "--stdio"], STEPS, timeout=30, stop_on_error=False, env=env)
        except proc.RpcTimeout as e:
            if 1 not in e.got:
                return failure(self.id, self.label, "unsupported", raw=e.stderr,
                               detail="没有 app-server 接口（版本太旧？）")
            return failure(self.id, self.label, "timeout", raw=e.stderr)
        acct = ((got.get(2) or {}).get("result") or {}).get("account") or {}
        plan = str(acct.get("planType") or "").strip()
        snap = Snapshot(self.id, self.label, plan=plan[:1].upper() + plan[1:], account=mask_account(str(acct.get("email") or "")))
        if str(acct.get("type") or "").lower() in ("apikey", "api_key"):
            snap.status, snap.plan, snap.next_step = "no_quota", "API Key", "按用量计费，没有订阅额度窗口"
            return snap
        limits = got.get(3) or {}
        if "error" in limits:
            msg = str((limits.get("error") or {}).get("message") or "")
            low = msg.lower()
            if "401" in low or "sign in again" in low or "unauthorized" in low or "authentication token" in low:
                return failure(self.id, self.label, "auth_expired", login=self.login, raw=msg)
            if proc.looks_logged_out(msg) or not acct:
                return failure(self.id, self.label, "not_logged_in", login=self.login, raw=msg)
            return failure(self.id, self.label, "failed", raw=msg)
        snap.windows = parse_limits(limits.get("result") or {})
        if not snap.windows:
            snap.status, snap.next_step = "no_quota", "这个账号没有订阅额度窗口"
        return snap
