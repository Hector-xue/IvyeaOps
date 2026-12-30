"""共享层对 agent_backends.ops_port 的实现，由组装根（app.main）启动时装上。

适配器需要「ops 给的东西」时只问端口：这家该挂的共享层接入点、外部智能体的用法说明、知识库检索、
确保已接入。这些事的实现都在共享层（令牌、说明、数据源直通）和知识库服务里，适配器不认识它们。
"""
from __future__ import annotations

import logging
from contextlib import nullcontext
from contextvars import copy_context
from typing import ContextManager, Optional

from app.services.agent_backends import ops_port, registry
from app.services.agent_backends.protocol import SharedServer

logger = logging.getLogger("ivyea.services.shared_layer.port")


class SharedLayerPort:
    def read_access(self) -> ContextManager[None]:
        """审计等独立调用仅复核当前登录。保留任务台、定时、临时汇总的原授权和明确拒绝。"""
        from . import business
        if business.handle() is not None:
            return nullcontext()
        return business.console_access(False)

    def shared_server(self, agent_id: str, label: str) -> Optional[SharedServer]:
        from . import business, endpoint
        handle = business.handle()
        if handle == "":
            return None
        known = agent_id in registry.ids()
        if not known and handle is None:
            return None
        if known and registry.get(agent_id).capabilities().transient_shared:
            # resolve 会激活工具桥的身份；构造列表不能改动调用方的上下文。
            def allowed() -> tuple[str, ...]:
                row = business.resolve(handle) if handle else None
                return tuple(t["name"] for t in business.list_tools(row)) if row else ()

            names = copy_context().run(allowed)
            if not handle or not names:
                return None
            return SharedServer(name=endpoint.SERVER_NAME, url=endpoint.local_url(), token=handle, tool_names=names)
        if handle is not None:
            return SharedServer(name=endpoint.SERVER_NAME, url=endpoint.local_url(), token=handle)
        return SharedServer(name=endpoint.SERVER_NAME, url=endpoint.local_url(),
                            token=endpoint.token_for(agent_id, label))

    def guide(self, system: str, *, skill: str = "") -> str:
        from .guide import for_external
        return for_external(system, skill=skill)

    def knowledge_search(self, query: str, limit: int) -> list[dict]:
        # 知识库住在 IvyeaAgent 服务里，不管全局智能体选的是谁（共享层的 ivyea_knowledge_search 也查这一份）
        from app.services import ivyea_agent_service as ia
        data = ia.knowledge_search(query, limit=limit)
        rows = (data or {}).get("results") if isinstance(data, dict) else None
        return rows if isinstance(rows, list) else []

    async def ensure_shared(self, agent_id: str) -> dict:
        from . import connect
        return await connect.ensure(agent_id)


def install() -> None:
    ops_port.install(SharedLayerPort())
    logger.debug("共享层端口已装上")
