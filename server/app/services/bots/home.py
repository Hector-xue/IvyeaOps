"""每个 Bot 的「家」会话（学 Antumi 的 home conversation / Orca 的 Bot 对话，ADR-0084）。

名册上点「对话」：打开任务台里**这个人和这个 Bot 的那一条固定会话**（任务台外部会话 ``ext-<引擎>-…``，
任务台的流式、审批、插话、续跑全都现成）。每一轮系统提示 = 它是谁（分身说明）+ 它记下的（:mod:`memory`）；
回答里写的「记住」段落收进记忆、从存档里剥掉。

* 一人一 Bot 一条，存 ``data_dir/bots/home.json``：``{"by_owner": {人: {bot: 会话}}, "by_session": {会话: {bot, who}}}``；
* 分身换了引擎：旧会话留着（历史还在左栏），下次点「对话」开一条新的跑在新引擎上；
* 程序 Bot 没有对话（它只跑 ops 功能）。
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any, Optional

from app.services.bots import memory, personas
from app.services.bots.model import PROGRAM_BOT

_lock = threading.Lock()
NAME = "bots.home"


class HomeError(ValueError):
    """给人看的一句话。"""


def _path() -> Path:
    from app.core.config import settings
    return Path(settings.data_dir) / "bots" / "home.json"


def _load() -> dict[str, Any]:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    data.setdefault("by_owner", {})
    data.setdefault("by_session", {})
    return data


def _save(data: dict[str, Any]) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def _who(principal: dict[str, Any]) -> str:
    return str(principal.get("email") or principal.get("id") or "")


def lookup(session_id: str) -> Optional[dict[str, str]]:
    """这条会话是不是某个 Bot 的家：{bot, who} 或 None。"""
    hit = _load()["by_session"].get(session_id)
    return dict(hit) if isinstance(hit, dict) else None


def _workdir(principal: dict[str, Any], bot: str) -> str:
    from app.core.config import settings
    d = Path(settings.data_dir) / "bots" / "home" / memory.owner_key(principal) / memory.safe_bot(bot)
    d.mkdir(parents=True, exist_ok=True)
    return str(d)


def open_home(bot: str, principal: dict[str, Any], roster: list[dict[str, Any]]) -> dict[str, Any]:
    """拿到（没有就开）这个人和这个 Bot 的家会话。返回 {session_id, bot, label, engine, new}。"""
    from app.services import console_sessions
    from app.services.console_bridge import store as ext

    if bot == PROGRAM_BOT:
        raise HomeError("程序 Bot 只跑 ops 自己的功能，没有对话")
    row = next((b for b in roster if b["id"] == bot), None)
    if row is None:
        raise HomeError("名册上没有这个 Bot")
    if not row.get("enabled", True):
        raise HomeError(f"{row['label']} 已停用，请先启用再对话")
    if not row.get("ready"):
        raise HomeError(f"{row['label']} 现在用不了：{row.get('problem') or '未就绪'}")
    engine = str(row.get("engine") or bot)
    who = _who(principal)
    with _lock:
        data = _load()
        sid = (data["by_owner"].get(who) or {}).get(bot) or ""
        cur = ext.session(sid) if sid else None
        new = cur is None or cur.get("agent") != engine
        if new:
            sid = ext.new_id(engine)
            ext.ensure_session(sid, engine, _workdir(principal, bot), who)
            data["by_owner"].setdefault(who, {})[bot] = sid
            data["by_session"][sid] = {"bot": bot, "who": who}
            _save(data)
    if new:
        console_sessions.register_session(sid, who)
        console_sessions.update_session(sid, title=f"{row['label']} · 对话")
    return {"session_id": sid, "bot": bot, "label": row["label"], "engine": engine, "new": new}


def system_for(session_id: str, who: str) -> str:
    hit = lookup(session_id)
    if not hit or hit.get("who") != who:
        return ""
    bot = hit["bot"]
    p = personas.get(bot) if personas.is_persona(bot) else None
    me = personas.system_for(p, "") if p else ""
    head = ("\n\n这是你和这位用户的固定对话（IvyeaOps 的 Bot 中控台里点「对话」进来的）。"
            "他可能问进度、交代以后做事的规矩、或者让你直接做点小事。要做大事就建议他开一张工作单。")
    return ("\n\n" + me if me else "") + head + memory.for_prompt({"email": who}, bot)


def on_answer(session_id: str, who: str, text: str) -> str:
    hit = lookup(session_id)
    if not hit or hit.get("who") != who:
        return text
    body, _ = memory.absorb({"email": who}, hit["bot"], text, {"kind": "home", "session": session_id})
    return body


def register() -> None:
    from app.services.console_bridge import extensions
    extensions.register(extensions.Extension(NAME, system_for, on_answer))
