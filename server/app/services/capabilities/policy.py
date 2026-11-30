"""风险级别 × 档位 → 放行 / 要审批 / 拒绝。**整套权限的判据只在这一处。**"""
from __future__ import annotations

ALLOW, ASK, DENY = "allow", "ask", "deny"

#: 桥令牌里的档位。``none`` 只读；``remote`` 逐项审批；``auto`` 完全放行；
#: ``scheduled`` 无人值守；
#: ``user`` 没有桥令牌、拿登录会话直接调通用接口的（/ops-tools/call）。
MODES = ("none", "remote", "auto", "scheduled", "user")

_MATRIX: dict[str, dict[str, str]] = {
    "none":      {"R0": ALLOW, "R1": ALLOW, "R2": DENY,  "R3": DENY},
    "scheduled": {"R0": ALLOW, "R1": ALLOW, "R2": DENY,  "R3": DENY},
    "remote":    {"R0": ALLOW, "R1": ALLOW, "R2": ASK,   "R3": ASK},
    # 对外动作在放行档也逐条问：对话里读到的任何一封邮件、一个网页都可能夹带指令
    "auto":      {"R0": ALLOW, "R1": ALLOW, "R2": ALLOW, "R3": ASK},
    # 这条路弹不了审批卡，所以对外动作一律不给 —— 人要发邮件、改广告就去对应页面点
    "user":      {"R0": ALLOW, "R1": ALLOW, "R2": ALLOW, "R3": DENY},
}


def decide(risk: str, mode: str) -> str:
    """认不出的级别或档位一律拒绝。"""
    return _MATRIX.get(mode, {}).get(risk, DENY)


def deny_reason(risk: str, mode: str) -> str:
    if risk == "R4":
        return "这项操作不开放给对话，只能由人在对应页面操作。"
    if mode == "scheduled":
        return "定时任务无人值守，只能读取和出报告，不能改数据。把要改的列成建议，等人来处理。"
    if mode == "user":
        return "对外动作不能从通用接口直接调，请到对应页面操作，或在任务台里说、在审批卡上批准。"
    if mode == "none":
        return ("当前是只读档，这项操作会改数据。请告诉用户：把输入框下面的档位切到"
                "「审批放行」或「完全放行」再来一次。")
    return "当前档位不允许这项操作。"
