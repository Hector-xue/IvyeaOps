"""自动化个人提醒。只记本次报告条目或这次异动的已读选择，和全局长期静音分开。"""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any, Callable

from . import automation_insight
from .automation_steps import _update, invalidate


def _key(*parts: str) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()[:32]


def collect(ctx: dict, views: list[dict], principal: str, report: Callable) -> list[dict]:
    from .auto_reports.model import key_of

    state = ctx["state"]
    dismissed = state.get("ignored_reminders", {}).get(_key(principal), {})
    groups = []
    for view in views:
        last = view.get("last") or {}
        if last.get("verdict") != "act":
            continue
        sid = view["id"]
        muted = state.get("muted", {}).get(sid, {})
        if sid == "asin_alert":
            rows = [
                {
                    "id": key_of(a["id"]),
                    "title": a["title"],
                    "why": a.get("body"),
                    "level": "mid",
                    "link": a.get("link"),
                    "at": float(a.get("ts") or 0) / 1000,
                }
                for a in ctx["alerts"]
                if a.get("level") == "warn"
            ]
            rid = ""  # 每条异动的 id 已含发生时间，新异动不能重置旧异动的忽略状态
        else:
            rep, rid = report(view, ctx)
            rows = automation_insight.todo([(view, rep, rid)], limit=len((rep or {}).get("items") or []))
            if not rows and not (rep or {}).get("items"):
                rows = [{"title": last["headline"], "id": last["headline"], "at": last.get("at"), "level": "mid"}]
        items: dict[str, Any] = {}
        for row in rows:
            if row.get("id") in muted:
                continue
            key = _key(sid, rid, row.get("id") or row["title"])
            items[key] = {**row, "ignored": key in dismissed, "key": key}
        view["attention"] = sum(not r["ignored"] for r in items.values())
        if items:
            groups.append(
                {
                    "step": sid,
                    "name": view["name"],
                    "stopped": view["state"] in ("off", "stopped"),
                    "at": max((i.get("at") or 0) for i in items.values()),
                    "items": list(items.values()),
                }
            )
    return groups


def change(principal: str, groups: list[dict], keys: list[str], ignored: bool) -> None:
    visible = {row["key"] for group in groups for row in group["items"]}
    if not principal or not keys or not set(keys) <= visible:
        raise ValueError("提醒已经变化，请刷新后重试")

    def update(state: dict) -> None:
        history = state.setdefault("ignored_reminders", {}).setdefault(_key(principal), {})
        for key in keys:
            if ignored:
                history[key] = time.time()
            else:
                history.pop(key, None)
        # 优先清理已不在总览中的历史运行，保留当前可恢复项。
        for key in sorted(history, key=history.get):
            if len(history) <= 1000:
                break
            if key not in visible:
                del history[key]

    _update(update)
    invalidate()
