"""登记有哪些额度适配器。顺序 = 页面上的顺序。"""
from __future__ import annotations

from typing import Dict, List, Optional

from app.services.agent_backends import locate

from .providers.antigravity import Antigravity
from .providers.base import QuotaProvider
from .providers.claude import Claude
from .providers.codex import Codex
from .providers.deepseek import DeepSeek
from .providers.grok import Grok

PROVIDERS: Dict[str, QuotaProvider] = {p.id: p for p in (Claude(), Codex(), Antigravity(), Grok(), DeepSeek())}


def ids() -> List[str]:
    return list(PROVIDERS)


def get(pid: str) -> Optional[QuotaProvider]:
    return PROVIDERS.get(pid)


def binary_of(p: QuotaProvider) -> Optional[str]:
    """没有命令行的（exe 为空）回 None。尊重「系统配置」里给智能体填的路径；不在智能体目录里的按可执行文件名找。"""
    if not p.exe:
        return None
    return locate.find(p.agent) if p.agent else locate.find_executable(p.exe)
