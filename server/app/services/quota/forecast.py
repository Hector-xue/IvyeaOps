"""额度预估：照现在的用法，这个窗口什么时候用完、重置前够不够（学 Orca 的 usage forecast，ADR-0084）。**纯函数。**

每次刷新额度记一个样本 ``{t, used}``，按（服务商, 窗口）分开存，只留**当前这个窗口**的（重置时间变了或用量
往回掉 = 新窗口，清掉重来）。速度 = 窗口内第一个样本到最新样本的平均用量增速；样本跨度太短、用量没涨都不预估
（宁可不说，不报一个瞎猜的时间）。
"""
from __future__ import annotations

from typing import Any, Optional

MAX_SAMPLES = 72
#: 样本至少跨这么久才算速度（刷新间隔 20–40 分钟，两个样本就够）
MIN_SPAN_S = 15 * 60
#: 窗口重置时间前后差这么多以内算同一个窗口（各家给的时间会有秒级抖动）
SAME_RESET_S = 300


def _same_window(a: Optional[float], b: Optional[float]) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return abs(float(a) - float(b)) <= SAME_RESET_S


def record(series: Optional[dict[str, Any]], used: float, resets_at: Optional[float], at: float) -> dict[str, Any]:
    """加一个样本，返回新的序列 ``{resets_at, samples: [{t, used}]}``。"""
    s = dict(series or {})
    samples = list(s.get("samples") or [])
    if not _same_window(s.get("resets_at"), resets_at) or (samples and used + 0.5 < float(samples[-1]["used"])):
        samples = []
    samples.append({"t": round(at, 1), "used": round(float(used), 2)})
    return {"resets_at": resets_at, "samples": samples[-MAX_SAMPLES:]}


def predict(series: Optional[dict[str, Any]], used: float, resets_at: Optional[float], at: float) -> Optional[dict[str, Any]]:
    """预估。没把握返回 None。

    ``{rate_per_h, exhaust_at, enough}``：``enough`` = 重置前用不完（没有重置时间就是 None）。"""
    samples = (series or {}).get("samples") or []
    if len(samples) < 2 or not _same_window((series or {}).get("resets_at"), resets_at):
        return None
    first, last = samples[0], samples[-1]
    span = float(last["t"]) - float(first["t"])
    grew = float(last["used"]) - float(first["used"])
    if span < MIN_SPAN_S or grew <= 0:
        return None
    rate = grew / span                                    # 每秒涨几个百分点
    left = max(0.0, 100.0 - float(used))
    exhaust = at + left / rate
    enough = None if not resets_at else exhaust > float(resets_at)
    return {"rate_per_h": round(rate * 3600, 2), "exhaust_at": round(exhaust, 1), "enough": enough}


def key(pid: str, window_key: str) -> str:
    return f"{pid}|{window_key}"
