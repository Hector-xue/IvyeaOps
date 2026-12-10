"""适配器的协议。"""
from __future__ import annotations

from typing import Protocol, runtime_checkable

from ..model import Snapshot


@runtime_checkable
class QuotaProvider(Protocol):
    id: str
    label: str
    agent: str          # 智能体目录里的 id（找可执行文件时尊重「系统配置」里填的路径）；不在目录里就留空
    exe: str            # 可执行文件名（agent 为空时按它找）
    login: str          # 没登录时提示用户跑的命令

    async def fetch(self, binary: str) -> Snapshot: ...
