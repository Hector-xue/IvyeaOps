"""ops 提供给智能体的东西：共享层接入点、写给外部智能体的用法说明、知识库检索、确保已接入。

为什么是「端口」（2026-12-09 解耦复查）
--------------------------------------
以前适配器在函数里 ``from app.services.shared_layer ...`` 取共享层地址和令牌，而共享层的接入代码
又 import 适配器的工具函数 —— 两个包互相依赖，只是靠函数内导入才没在启动时炸。现在倒过来：
agent_backends 只定义这个端口，ops 的共享层在启动时把实现装进来（``shared_layer.port.install()``，
由组装根 ``app.main`` 调）。适配器只问端口要，不认识共享层。

没装的时候（单测、脚本里直接用适配器）：没有共享层可挂、说明原样返回、检索返回空、确保接入报
「没装载」—— 都是少点东西照样能跑，不抛异常。端口实现自己出错也一样只记日志：共享层是增补，
不能因为它把一次报告生成弄挂。
"""
from __future__ import annotations

import logging
from contextlib import nullcontext
from typing import ContextManager, Optional, Protocol

from .protocol import SharedServer

logger = logging.getLogger("ivyea.services.agent_backends.ops_port")


class OpsPort(Protocol):
    def read_access(self) -> ContextManager: ...

    def shared_server(self, agent_id: str, label: str) -> Optional[SharedServer]: ...

    def guide(self, system: str, *, skill: str = "") -> str: ...

    def knowledge_search(self, query: str, limit: int) -> list[dict]: ...

    async def ensure_shared(self, agent_id: str) -> dict: ...


_port: Optional[OpsPort] = None


def install(port: Optional[OpsPort]) -> None:
    """装上（或在测试里换成假的 / 传 None 卸掉）端口实现。"""
    global _port
    _port = port


def read_access() -> ContextManager:
    """只读任务按现有登录临时授权，未装载时不产生任何凭据。"""
    return _port.read_access() if _port is not None else nullcontext()


def installed() -> bool:
    return _port is not None


def shared_server(agent_id: str, label: str) -> Optional[SharedServer]:
    """这一家该挂的共享层接入点；没有共享层可用时 None（调用方就不挂 MCP）。"""
    if _port is None:
        return None
    try:
        return _port.shared_server(agent_id, label)
    except Exception:  # noqa: BLE001
        logger.warning("取 %s 的共享层接入点失败（这次不挂共享层）", agent_id, exc_info=True)
        return None


def guide(system: str, *, skill: str = "") -> str:
    """外部智能体的系统要求：原要求 + 共享层用法（+ 点名这次该先读的技能）。"""
    if _port is None:
        return system
    try:
        return _port.guide(system, skill=skill)
    except Exception:  # noqa: BLE001
        logger.warning("拼共享层用法说明失败（按原要求发）", exc_info=True)
        return system


def knowledge_search(query: str, limit: int) -> list[dict]:
    if _port is None:
        return []
    try:
        rows = _port.knowledge_search(query, limit)
    except Exception as exc:  # noqa: BLE001
        logger.info("知识库检索没成：%s", exc)
        return []
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


async def ensure_shared(agent_id: str) -> dict:
    """要用之前确保这家已经把共享层写进了自己的配置（没有临时挂 MCP 参数的那几家要）。"""
    if _port is None:
        return {"connected": False, "error": "共享层没有装载"}
    try:
        return await _port.ensure_shared(agent_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("确保 %s 接入共享层失败", agent_id, exc_info=True)
        return {"connected": False, "error": str(exc)[:300]}
