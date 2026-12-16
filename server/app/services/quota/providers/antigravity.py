"""Antigravity：`agy usage --json`。

回答（2026-12-09 本机实测）：command.data.groups[]，每组 {name, description「Models within this group: …」,
buckets[{id, name, window: weekly|5h…, remaining_fraction 0~1, reset_time ISO}]}。
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Dict, List, Optional

from .. import proc
from ..model import Snapshot, Window, failure


def _ts(iso: Any) -> Optional[float]:
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def parse_usage(data: Any) -> List[Window]:
    groups = (((data or {}).get("command") or {}).get("data") or {}).get("groups") or []
    out: List[Window] = []
    for g in groups:
        if not isinstance(g, dict):
            continue
        name = str(g.get("name") or "").strip()
        models = re.sub(r"^\s*Models within this group:\s*", "", str(g.get("description") or "")).strip()
        for b in g.get("buckets") or []:
            if not isinstance(b, dict) or b.get("remaining_fraction") is None:
                continue
            win = str(b.get("window") or b.get("id") or "").lower()
            short = any(t in win for t in ("5h", "5-hour", "five_hour", "hour"))
            key = ("session" if short else "weekly") + (f":{name.lower()}" if name else "")
            label = ("当前会话（5 小时）" if short else "本周") + (f" · {name}" if name else "")
            used = round((1.0 - float(b["remaining_fraction"])) * 100, 2)
            out.append(Window(key, label, used, _ts(b.get("reset_time")), scope=models or name))
    return out


class Antigravity:
    id, label, agent, exe, login = "antigravity", "Antigravity", "antigravity", "agy", "agy（按提示登录）"

    async def fetch(self, binary: str, env: Optional[Dict[str, str]] = None) -> Snapshot:
        """env：多账号读非当前账号时，把 HOME 指到那份副本（见 cli_accounts/adapters/antigravity）。"""
        r = await proc.run(binary, ["usage", "--json"], timeout=25, env=env)
        if r.timed_out:
            return failure(self.id, self.label, "timeout")
        data = proc.json_in(r.out)
        windows = parse_usage(data)
        if windows:
            return Snapshot(self.id, self.label, windows=windows)
        low = r.text.lower()
        if any(t in low for t in ("unknown command", "unknown flag", "flag provided but not defined", "unrecognized")):
            return failure(self.id, self.label, "unsupported", raw=r.text, detail="没有 usage 命令")
        if proc.looks_logged_out(r.text):
            return failure(self.id, self.label, "not_logged_in", login=self.login, raw=r.text)
        status = str((data or {}).get("status") or "") if isinstance(data, dict) else ""
        return failure(self.id, self.label, "failed", raw=r.text, detail=status or "回答里没有额度")
