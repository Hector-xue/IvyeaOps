"""Module-level authorization catalog for the multi-user mode.

The admin account can access everything. Registered users get a baseline of
"open" modules (analytical, no code-exec) plus whatever higher-privilege
modules an admin explicitly grants them — chosen per user, usually via a
position preset and then fine-tuned.

This is the single source of truth: the frontend fetches the catalog/presets
from the API, and ``main.py`` gates the matching routers with
``require_module(<key>)``.
"""
from __future__ import annotations

from typing import Dict, List

# Modules an admin can grant. Keys match the frontend nav item keys and the
# router groups in main.py. "用户管理 / 系统配置" are intentionally NOT here —
# they stay admin-only and are never grantable.
MODULE_CATALOG: List[Dict[str, object]] = [
    {"key": "listing",   "label": "Listing 工作台", "sensitive": False},
    {"key": "image-translate", "label": "一键图片翻译", "sensitive": False},
    {"key": "tools",     "label": "分析工具",        "sensitive": False},
    # 「Skill 中心」板块已并入能力市场的「技能」标签（2026-08-17）。**key 不能改** ——
    # 它已经写进现有用户的 permissions 里，改了等于把所有人的授权作废。只改显示名。
    {"key": "skill-hub", "label": "技能（运行 / 创建 / 管理）", "sensitive": False},
    {"key": "agents",    "label": "智能体会话",      "sensitive": True},
    {"key": "brain",     "label": "知识库工作台",     "sensitive": True},
    {"key": "terminal",  "label": "服务器终端",      "sensitive": True},
    {"key": "servmon",   "label": "服务器监控",      "sensitive": True},
    # 买家来信会读到买家原话、订单号，还能以店铺邮箱的名义发回复 —— 敏感。
    {"key": "mail",      "label": "买家来信（查看 / 起草 / 发送回复）", "sensitive": True},
]

GRANTABLE_KEYS = {m["key"] for m in MODULE_CATALOG}

# Modules every active registered user can always use (no grant needed). These
# are the analytical / AI modules whose routers are open in main.py.
# assistant / imagegen 的**页面**已并入任务台，但这两个 key 仍然有用：
# /api/assistant/* 是作图链路和掉线兜底链的后端，任务台在用，不能收回。
BASE_MODULES: List[str] = ["market", "playbook", "assistant", "imagegen"]

# Position presets: applied as a starting point, then the admin can tweak the
# per-user module list. Only GRANTABLE_KEYS are meaningful here.
POSITION_PRESETS: Dict[str, List[str]] = {
    "运营专员": ["listing", "image-translate"],
    "运营主管": ["listing", "image-translate", "tools", "skill-hub", "mail"],
    "设计":     ["listing", "image-translate", "skill-hub"],
    "技术助理": ["agents", "terminal", "servmon", "brain", "tools", "skill-hub"],
    "客服":     ["brain", "mail"],
}


def sanitize_permissions(perms) -> List[str]:
    """Keep only known grantable module keys, de-duplicated, order-stable."""
    if not isinstance(perms, (list, tuple)):
        return []
    seen: set = set()
    out: List[str] = []
    for p in perms:
        k = str(p).strip()
        if k in GRANTABLE_KEYS and k not in seen:
            seen.add(k)
            out.append(k)
    return out
