"""共享层对 agent_backends.ops_port 的实现，由组装根（app.main）启动时装上。

适配器需要「ops 给的东西」时只问端口：这家该挂的共享层接入点、外部智能体的用法说明、知识库检索、
确保已接入。这些事的实现都在共享层（令牌、说明、数据源直通）和知识库服务里，适配器不认识它们。
"""
from __future__ import annotations

import logging
from typing import Optional

from app.services.agent_backends import ops_port
from app.services.agent_backends.protocol import SharedServer

logger = logging.getLogger("ivyea.services.shared_layer.port")


class SharedLayerPort:
    def shared_server(self, agent_id: str, label: str) -> Optional[SharedServer]:
        from . import business, endpoint
        handle = business.handle()
        if handle is not None:
            return SharedServer(name=endpoint.SERVER_NAME, url=endpoint.local_url(), token=handle) if handle else None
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
