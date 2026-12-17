"""额度的数据形状，和每种失败的说法。适配器只产出这些，不管怎么显示。"""
from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

# 失败种类 → (给人看的说法, 下一步)。{label} / {login} 由适配器填。
ERRORS: Dict[str, tuple[str, str]] = {
    "not_installed": ("本机没装 {label}", "装好并登录后点「刷新」"),
    "not_logged_in": ("{label} 没登录", "在服务器终端运行 {login}"),
    "auth_expired": ("{label} 的登录失效了", "在服务器终端运行 {login} 重新登录"),
    "unsupported": ("这个版本的 {label} 读不了额度", "升级 {label} 后再刷新"),
    "timeout": ("{label} 没在规定时间内回答", "稍后再刷新；一直这样就在终端里手动跑一下看卡在哪"),
    "failed": ("读 {label} 的额度失败", "看下面的原文；处理不了就在终端里手动跑一下"),
    "bad_key": ("{label} 的 API Key 不对或已失效", "到 {login} 换一个 Key"),
    "network": ("连不上 {label} 的接口", "稍后再刷新；一直这样就检查服务器能不能访问它"),
}


@dataclass
class Window:
    """一个额度窗口：用了多少、什么时候重置。"""
    key: str                      # 稳定键：session / weekly / weekly:<范围>，提醒去重靠它
    label: str                    # 当前会话（5 小时）/ 本周 / 本周 · Sonnet
    used_pct: float               # 0~100
    resets_at: Optional[float] = None   # 秒级时间戳；读不出就是 None
    scope: str = ""               # 这个窗口管哪些模型（Gemini Models / 全部模型）

    @property
    def left_pct(self) -> float:
        return round(max(0.0, min(100.0, 100.0 - self.used_pct)), 2)


@dataclass
class Snapshot:
    id: str
    label: str
    #: ok / no_quota（API Key 计费，没有订阅窗口）/ error / off（没配这一家，界面不显示）
    status: str = "ok"
    plan: str = ""
    account: str = ""             # 已打码
    windows: List[Window] = field(default_factory=list)
    #: 按量计费那几家的账户余额：[{currency, total, granted, topped_up}]（金额是数字）
    balance: List[Dict[str, Any]] = field(default_factory=list)
    #: 余额是否还能调用（厂商说的 is_available）；None = 没这一项
    balance_ok: Optional[bool] = None
    #: 分时计价表（界面按它算「现在是高峰还是空闲、几点切换」）：见 quota/tariff.py
    tariff: Optional[Dict[str, Any]] = None
    error_kind: str = ""
    error: str = ""
    next_step: str = ""
    #: 正常读到了、但要补一句的（比如「免费档另有读不到的短时限流」）
    note: str = ""
    raw: str = ""                 # 失败时的原文片段（截断），方便判断
    version: str = ""
    fetched_at: float = field(default_factory=time.time)
    took_ms: int = 0

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["windows"] = [{**asdict(w), "left_pct": w.left_pct} for w in self.windows]
        d["left_pct"] = min((w.left_pct for w in self.windows), default=None)
        return d


def failure(pid: str, label: str, kind: str, *, login: str = "", raw: str = "", detail: str = "") -> Snapshot:
    what, step = ERRORS.get(kind, ERRORS["failed"])
    fill = {"label": label, "login": login or f"{pid} login"}
    msg = what.format(**fill) + (f"：{detail}" if detail else "")
    return Snapshot(id=pid, label=label, status="error", error_kind=kind, error=msg,
                    next_step=step.format(**fill), raw=(raw or "").strip()[:400])


def mask_account(value: str) -> str:
    """邮箱打码：he***@gmail.com。别的原样（组织名一类本来就不敏感）。"""
    v = (value or "").strip()
    if "@" not in v:
        return v
    name, _, domain = v.partition("@")
    return (name[:2] + "***@" + domain) if name else "***@" + domain
