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

from app.services.bots import personas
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
        "caps": {}, "primary": False, "engine": PROGRAM_BOT,
        "role": (pf.get(PROGRAM_BOT) or {}).get("role") or "跑 ops 自己的功能：市场调研、选品、关键词、店铺数据",
        "enabled": (pf.get(PROGRAM_BOT) or {}).get("enabled", True),
        "model": "",
    }]
    agents: list[dict[str, Any]] = []
    for d in registry.detect_all(fresh=fresh):
        p = pf.get(d.id) or {}
        agents.append({
            "id": d.id, "label": d.label, "kind": "agent", "ready": bool(d.ready),
            "problem": d.problem or "", "fix": d.fix or "",
            "caps": d.capabilities.to_dict(), "primary": d.id == primary,
            "role": p.get("role") or "", "enabled": p.get("enabled", True),
            # 不带 account：可能是邮箱，名册会进页面
            "model": d.model or "", "provider": d.provider or "",
            "engine": d.id,
        })
    out.extend(agents)
    out.extend(_persona_rows(agents, primary, pf))
    return out


def _persona_rows(agents: list[dict[str, Any]], primary: str, pf: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """分身也是名册上的一行（kind 仍是 agent：派活、改派、验收都直接认它），能力和能不能用取自它落到的引擎。"""
    by_id = {a["id"]: a for a in agents}
    ready = [a["id"] for a in agents if a["ready"] and a.get("enabled", True)]
    rows = []
    for p in personas.available():
        engine, note = personas.pick_engine(p, ready, primary)
        personas.remember(p["id"], engine)
        e = by_id.get(engine) or {}
        pref = pf.get(p["id"]) or {}
        rows.append({
            "id": p["id"], "label": p["name"], "kind": "agent",
            "ready": bool(e.get("ready")) and e.get("enabled", True),
            "problem": e.get("problem") or ("" if e else "没有能用的智能体来跑它"), "fix": e.get("fix") or "",
            "caps": dict(e.get("caps") or {}), "primary": False,
            "role": p.get("role") or "", "enabled": pref.get("enabled", True),
            "model": e.get("model") or "", "provider": e.get("provider") or "",
            "engine": engine,
            "persona": {"employee": p.get("employee"), "brief": p.get("brief") or "", "engine": p.get("engine") or "", "engine_note": note,
                        "engine_label": e.get("label") or "", "created_by": p.get("created_by") or "you",
                        "auto": bool(p.get("auto")), "created_at": p.get("created_at")},
        })
    return rows


def engine_of(bot_id: str, roster: list[dict[str, Any]]) -> str:
    """占位按引擎算：分身和它的引擎共用一个登录，同时只能跑一张（命令行订阅会互相挤）。"""
    return next((b.get("engine") or b["id"] for b in roster if b["id"] == bot_id), bot_id)


def label_of(bot_id: str, roster: list[dict[str, Any]]) -> str:
    return next((b["label"] for b in roster if b["id"] == bot_id), bot_id or "（没人）")
