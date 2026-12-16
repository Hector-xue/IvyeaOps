"""Bot 名册：谁能干活、能干什么、现在忙不忙。

* 本机智能体：全部来自 ``agent_backends.registry.detect_all()`` 的**现场探测**（装没装、登录没、能力旗子），
  不按名字写死，新接一家智能体名册里自动多一行；
* 程序 Bot（``ops``）：ops 自己的业务功能（市场调研、选品、店铺数据…），走 ``ivyea_ops_tools``；
* 用户能改的只有两样：角色（一句话，派活时用来匹配）和停用。存在 ``data_dir/bots/roster.json``。
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from app.services.bots.model import PROGRAM_BOT

PROGRAM_LABEL = "IvyeaOps 程序"


def _prefs_path() -> Path:
    from app.core.config import settings
    return Path(settings.data_dir) / "bots" / "roster.json"


def prefs() -> dict[str, dict[str, Any]]:
    try:
        data = json.loads(_prefs_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def set_pref(bot_id: str, *, role: str | None = None, enabled: bool | None = None) -> dict[str, Any]:
    data = prefs()
    cur = dict(data.get(bot_id) or {})
    if role is not None:
        cur["role"] = role.strip()[:60]
    if enabled is not None:
        cur["enabled"] = bool(enabled)
    data[bot_id] = cur
    p = _prefs_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)
    return cur


def build(*, fresh: bool = False) -> list[dict[str, Any]]:
    """名册（顺序 = 程序 Bot 在前，其余按智能体注册顺序）。"""
    from app.services.agent_backends import registry
    pf = prefs()
    try:
        primary = registry.current_id()
    except Exception:  # noqa: BLE001 —— 全局智能体没配好也要能列名册
        primary = ""
    out: list[dict[str, Any]] = [{
        "id": PROGRAM_BOT, "label": PROGRAM_LABEL, "kind": "program", "ready": True, "problem": "",
        "caps": {}, "primary": False,
        "role": (pf.get(PROGRAM_BOT) or {}).get("role") or "跑 ops 自己的功能：市场调研、选品、关键词、店铺数据",
        "enabled": (pf.get(PROGRAM_BOT) or {}).get("enabled", True),
        "model": "",
    }]
    for d in registry.detect_all(fresh=fresh):
        p = pf.get(d.id) or {}
        out.append({
            "id": d.id, "label": d.label, "kind": "agent", "ready": bool(d.ready),
            "problem": d.problem or "", "fix": d.fix or "",
            "caps": d.capabilities.to_dict(), "primary": d.id == primary,
            "role": p.get("role") or "", "enabled": p.get("enabled", True),
            # 不带 account：可能是邮箱，名册会进页面
            "model": d.model or "", "provider": d.provider or "",
        })
    return out


def label_of(bot_id: str, roster: list[dict[str, Any]]) -> str:
    return next((b["label"] for b in roster if b["id"] == bot_id), bot_id or "（没人）")
