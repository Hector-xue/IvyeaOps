"""自动化报告的统一结构：一句话结论 → 关键数字 → 逐条（依据 + 能点的动作）→ 说明。

为什么不让模型直接写一篇
------------------------
原来每个环节是「一段提示词 + 模型自由发挥」：五千字的文章、结论埋在中间、每天重复一遍，末尾
「批准哪几个我就跑哪几个」却没有任何地方能点。现在数据由代码取和算，模型只在需要判断的地方
判断，结果落成这个结构，界面才画得出结论、才有按钮可点。

四种结论必须分得开
------------------
``act`` 有事要你处理 · ``ok`` 看过了没问题 · ``nodata`` 没有可看的数据 · ``error`` 没取到数。
「没数据」和「没问题」混成一句「暂无建议」，是这一页以前最害人的地方。
"""
from __future__ import annotations

import hashlib
import time
from typing import Any, Dict, List, Optional

VERDICTS = ("act", "ok", "nodata", "error")
LEVELS = ("high", "mid", "low")


class EngineError(RuntimeError):
    """给用户看的失败：说清是什么失败、下一步去哪。"""

    def __init__(self, message: str, *, fix: str = "", link: str = ""):
        super().__init__(message)
        self.fix, self.link = fix, link


def key_of(*parts: Any) -> str:
    """条目的稳定编号：同一件事下次再出现要认得出来（新增 / 连续第几次 / 不再提醒都靠它）。"""
    return hashlib.sha1("|".join(str(p).strip().lower() for p in parts).encode()).hexdigest()[:12]


def call(label: str, name: str, **args: Any) -> Dict[str, Any]:
    return {"type": "call", "label": label, "name": name, "args": args}


def ticket(label: str, intent: Dict[str, Any]) -> Dict[str, Any]:
    return {"type": "ticket", "label": label, "intent": intent}


def link(label: str, to: str) -> Dict[str, Any]:
    return {"type": "link", "label": label, "to": to}


def item(key: str, title: str, *, level: str = "mid", why: str = "", facts: Optional[List[tuple]] = None,
         actions: Optional[List[dict]] = None, group: str = "", image: str = "", sort: float = 0.0) -> Dict[str, Any]:
    return {"id": key, "title": title[:160], "level": level if level in LEVELS else "mid", "why": why[:400],
            "facts": [{"label": str(a), "value": str(b)} for a, b in (facts or []) if b not in (None, "")][:8],
            "actions": actions or [], "group": group, "image": image, "_sort": sort}


def report(verdict: str, headline: str, *, items: Optional[List[dict]] = None, stats: Optional[List[tuple]] = None,
           notes: Optional[List[str]] = None, tables: Optional[List[dict]] = None, body: str = "",
           fix: str = "", fix_link: str = "") -> Dict[str, Any]:
    return {
        "verdict": verdict if verdict in VERDICTS else "ok", "headline": headline.strip()[:200],
        "stats": [{"label": str(s[0]), "value": str(s[1]), "sub": str(s[2]) if len(s) > 2 else ""} for s in (stats or [])][:6],
        "items": items or [], "gone": [], "notes": [n for n in (notes or []) if n][:8], "tables": tables or [],
        "body": body, "fix": fix, "fix_link": fix_link, "at": time.time(),
    }


_RANK = {"high": 0, "mid": 1, "low": 2}


def finish(rep: Dict[str, Any], prev: Optional[Dict[str, Any]], muted: Dict[str, Any], *, limit: int = 30) -> Dict[str, Any]:
    """和上一次比：哪些是新的、哪些连续出现、哪些没了；用户点过「不再提醒」的收掉。"""
    before = {i["id"]: i for i in (prev or {}).get("items") or []}
    shown = [i for i in rep["items"] if i["id"] not in muted]
    hidden = len(rep["items"]) - len(shown)
    for i in shown:
        old = before.get(i["id"])
        i["streak"] = int(old.get("streak") or 1) + 1 if old else 1
        i["is_new"] = bool(prev) and old is None
        # 上次点过的动作（已加监控、已建工单）这次还要显示成做过了
        done = {a.get("label"): a.get("done_at") for a in (old or {}).get("actions") or [] if a.get("done_at")}
        for a in i["actions"]:
            if a.get("receipt_state"):
                continue  # 本次未确认不能被上期的同名完成按钮覆盖
            pending = next((prev_action for prev_action in (old or {}).get("actions") or []
                            if prev_action.get("receipt_state") and all(
                                a.get(k) == prev_action.get(k) for k in ("type", "name", "args", "intent"))), None)
            if pending and not a.get("done_at"):
                for key in ("receipt_id", "receipt_state", "receipt_hint"):
                    if key in pending:
                        a[key] = pending[key]
            elif a["label"] in done:
                a["done_at"] = done[a["label"]]
    shown.sort(key=lambda i: (_RANK[i["level"]], -float(i.pop("_sort", 0) or 0)))
    now_ids = {i["id"] for i in rep["items"]}
    if rep["verdict"] in ("act", "ok"):
        rep["gone"] = [i["title"] for k, i in before.items() if k not in now_ids][:10]
    if len(shown) > limit:
        rep["notes"].append(f"只列了最要紧的 {limit} 条，另有 {len(shown) - limit} 条")
    rep["items"] = shown[:limit]
    rep["muted"] = hidden
    if rep["verdict"] == "act" and not shown:
        rep["verdict"] = "ok"
        rep["headline"] = "没有新的要处理" + (f"（{hidden} 条你设了不再提醒）" if hidden else "")
    rep["new_count"] = sum(1 for i in shown if i.get("is_new"))
    return rep


# ── 数字怎么写 ───────────────────────────────────────────────────────────────

def num(v: Any) -> Optional[float]:
    if v is None or v == "" or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).replace(",", "").replace("%", "").replace("$", "").strip())
    except ValueError:
        return None


def big(v: Any) -> str:
    x = num(v)
    return "—" if x is None else f"{x:,.0f}"


def money(v: Any, cur: str = "") -> str:
    x = num(v)
    return "—" if x is None else f"{x:,.2f}{(' ' + cur) if cur else ''}"


def pct(v: Any, *, frac: bool = False, sign: bool = False) -> str:
    x = num(v)
    if x is None:
        return "—"
    x = x * 100 if frac else x
    return f"{x:+.0f}%" if sign else f"{x:.0f}%"
