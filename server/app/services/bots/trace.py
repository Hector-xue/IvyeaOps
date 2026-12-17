"""一张卡的步骤记录（``card["trace"]``）：「读取 src/x.ts」「编辑 x +46 −3」「运行 pnpm test · 8 passed」。**纯函数。**

跑着的时候在内存里（``state.live_tail[key]["trace"]``）随进度更新，做完由执行方落进卡片。
进度内容来自 ``agent_backends.steps``：要么是一个新步骤，要么是 ``{"result_of": id, status, note}``。
"""
from __future__ import annotations

from typing import Any, Optional

from app.services.bots.model import now

#: 一张卡最多留多少步（多了只留最近的，开头那几步对人意义不大）
TRACE_MAX = 80
_STATUSES = ("run", "ok", "error")


def apply(trace: list[dict[str, Any]], payload: Optional[dict[str, Any]], *, by: str = "") -> list[dict[str, Any]]:
    """把一条结构化进度并进步骤记录，返回新列表（不改原列表）。看不懂的进度原样忽略。"""
    if not isinstance(payload, dict):
        return trace
    out = list(trace)
    if "result_of" in payload:
        sid = str(payload.get("result_of") or "")
        status = payload.get("status") if payload.get("status") in _STATUSES else "ok"
        # 有 id 按 id 找；没有 id 的家（结果不带编号）落到最近一步还在跑的上
        for i in range(len(out) - 1, -1, -1):
            s = out[i]
            if (sid and s.get("id") == sid) or (not sid and s.get("status") == "run" and (not by or s.get("by") == by)):
                out[i] = {**s, "status": status, "note": str(payload.get("note") or s.get("note") or "")[:80]}
                break
        return out
    if not payload.get("verb") or not payload.get("label"):
        return trace
    step = {
        "id": str(payload.get("id") or ""), "verb": str(payload["verb"]), "label": str(payload["label"])[:12],
        "target": str(payload.get("target") or "")[:120], "add": int(payload.get("add") or 0),
        "del": int(payload.get("del") or 0),
        "status": payload.get("status") if payload.get("status") in _STATUSES else "run",
        "note": str(payload.get("note") or "")[:80], "at": now(),
    }
    if by:
        step["by"] = by
    # 不带结果的家：新一步开始 = 同一个执行者的上一步做完了
    for i in range(len(out) - 1, -1, -1):
        if out[i].get("status") == "run" and out[i].get("by", "") == step.get("by", ""):
            out[i] = {**out[i], "status": "ok"}
            break
    out.append(step)
    return out[-TRACE_MAX:]


def finish(trace: list[dict[str, Any]], ok: bool) -> list[dict[str, Any]]:
    """这一轮结束：还挂着「在跑」的步骤 —— 成功就算做完了；没成就标成没做完（error）。"""
    return [{**s, "status": ("ok" if ok else "error")} if s.get("status") == "run" else s for s in trace]


def totals(trace: list[dict[str, Any]]) -> dict[str, int]:
    """改动合计（给卡片头和右栏用）：编辑 / 新建了几个文件、加减几行。同一个文件多次编辑只算一个。"""
    files = {s["target"] for s in trace if s.get("verb") in ("edit", "write") and s.get("target")}
    return {"files": len(files), "add": sum(int(s.get("add") or 0) for s in trace),
            "del": sum(int(s.get("del") or 0) for s in trace), "steps": len(trace)}
