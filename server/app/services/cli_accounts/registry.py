"""登记哪些命令行支持多账号。新增一家 = adapters/<id>.py + 这里一行，页面和服务层不用动。"""
from __future__ import annotations

from typing import Dict, List, Optional

from ..quota import registry as quota_registry
from .adapters.antigravity import AntigravityAccounts
from .adapters.base import AccountAdapter
from .adapters.claude import ClaudeAccounts
from .adapters.codex import CodexAccounts

ADAPTERS: Dict[str, AccountAdapter] = {a.id: a for a in (ClaudeAccounts(), CodexAccounts(), AntigravityAccounts())}


def ids() -> List[str]:
    return list(ADAPTERS)


def get(pid: str) -> Optional[AccountAdapter]:
    return ADAPTERS.get(pid)


def binary_of(pid: str) -> Optional[str]:
    """可执行文件跟额度监控用同一份定位（尊重「系统配置」里填的路径）。"""
    q = quota_registry.get(pid)
    return quota_registry.binary_of(q) if q else None
