"""该不该切、切到谁 —— 纯函数，只看额度快照（quota.model.Snapshot.to_dict() 的形状）。

「还能用多少」= 管整个号的窗口（5 小时、本周、Codex 免费版的 30 天……）里剩得少的那个：哪个先见底，哪个说了算。
只限某个模型的周窗口（如「本周 · Sonnet」）不算，它见底了换个模型还能用；一个整号窗口都没有（Antigravity）就看最紧的。
前端 components/quota/format.ts 的 accountWindows 是同一条规矩。
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, Optional, Tuple

#: 自动切换时，目标账号至少要比阈值多剩这么多，免得两个都快见底的号来回切
MARGIN = 10.0


def usable_left(snap: Optional[Dict[str, Any]]) -> Optional[float]:
    if not snap or snap.get("status") != "ok":
        return None
    ws = [w for w in snap.get("windows") or [] if isinstance(w, dict)]
    # 管整个号的窗口（键名不带「:」：5 小时、本周、Codex 免费版的 30 天……）用完了这个号就用不了；
    # 只管某个模型的（weekly:sonnet only）不算。一个整号窗口都没有（Antigravity 全按模型分组）就看最紧的那个。
    # 以前只认 session / weekly 两个名字：免费版 Codex 只有 30 天窗口，算成「不知道」，自动换号跳过它（2026-12-15）。
    whole = [w for w in ws if ":" not in str(w.get("key") or "")]
    lefts = [float(w.get("left_pct", 0)) for w in (whole or ws)]
    return min(lefts) if lefts else None


def pick(active: Optional[Dict[str, Any]], others: Iterable[Tuple[str, Optional[Dict[str, Any]]]],
         at_left: float) -> Optional[str]:
    """当前账号剩得 ≤ at_left 时，挑剩得最多、且明显比它多的那个账号；不该切回 None。

    active  当前账号的额度快照（读不到 = 不知道快不快用完，不切）
    others  (账号编号, 额度快照)，不含当前账号
    """
    cur = usable_left(active)
    if cur is None or cur > at_left:
        return None
    floor = max(at_left + MARGIN, cur)
    best: Optional[Tuple[float, str]] = None
    for aid, snap in others:
        left = usable_left(snap)
        if left is None or left <= floor:
            continue
        if best is None or left > best[0]:
            best = (left, aid)
    return best[1] if best else None


def pick_spare(others: Iterable[Tuple[str, Optional[Dict[str, Any]], float]], now: float) -> Optional[str]:
    """当前账号已经撞上限：挑一个还能用的号（剩得最多，且至少剩 MARGIN%）。

    others  (账号编号, 额度快照, 上次撞上限后要等到几点 —— 没撞过是 0)
    还在「撞上限等重置」里的号不选；读不到额度的号也不选（不知道它是不是也见底了）。
    """
    best: Optional[Tuple[float, str]] = None
    for aid, snap, limited_until in others:
        if limited_until and limited_until > now:
            continue
        left = usable_left(snap)
        if left is None or left < MARGIN:
            continue
        if best is None or left > best[0]:
            best = (left, aid)
    return best[1] if best else None


def reset_of(snap: Optional[Dict[str, Any]]) -> Optional[float]:
    """见底的那个窗口几点重置（几个都见底取最晚的；都没见底取最早重置的那个）。"""
    wins = [w for w in (snap or {}).get("windows") or []
            if w.get("key") in ("session", "weekly") and w.get("resets_at")]
    empty = [float(w["resets_at"]) for w in wins if float(w.get("left_pct", 100)) <= 1]
    if empty:
        return max(empty)
    return min((float(w["resets_at"]) for w in wins), default=None)
