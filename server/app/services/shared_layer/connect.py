"""把 ops 共享层「接入」各家 Agent 自己的配置，让用户自己开的会话（终端、/agents 页）也能用。

ops 自己起的进程（板块报告、审计）里，Claude / Codex 是**临时**挂共享层的（命令行参数），
不依赖这里。但：
- Antigravity、Hermes 没有临时挂 MCP 的参数，不接入就取不到数；
- 用户在终端里直接用 claude / codex 时，也该查得到同一份记忆和知识库。
所以选中某家当全局 Agent 时自动接入一次（幂等），系统配置里也能手动接入 / 断开。

**这里不认识任何一家**（2026-12-09 解耦复查）：每家怎么写自己的配置，是它的适配器实现的
``SharedConfigurable``（各用它自己的命令行，见 agent_backends/<id>.py）；共享层就是它自己一部分的
（``capabilities().builtin_shared``）直接算已接入。这里只管共享层自己的事：签令牌、算要挂哪些技能、
记审计。

令牌是本机专用、可单独吊销的（MCP 令牌页能看到「本机 Claude Code · 共享层」）。
它会以明文出现在那家 Agent 的配置文件里 —— 和用户自己接任何 MCP 服务一样，配置文件本来就是
放凭据的地方。
"""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Optional

from app.services.agent_backends import registry
from app.services.agent_backends.protocol import AgentBackend, SharedConfigurable, SharedServer, SkillMount

from . import endpoint

logger = logging.getLogger("ivyea.services.shared_layer.connect")


def _backend(agent_id: str) -> AgentBackend:
    return registry.get(agent_id)


def server_for(backend: AgentBackend) -> SharedServer:
    """给这一家签（或取回）它自己的令牌，组成接入点。"""
    return SharedServer(name=endpoint.SERVER_NAME, url=endpoint.local_url(),
                        token=endpoint.token_for(backend.id, backend.label))


def _skills(backend: AgentBackend) -> list[SkillMount]:
    """原生读技能目录的那几家：把 Skill 中心对外开放领域的技能挂过去。别家不挂（经 MCP 照样能读）。"""
    if not backend.capabilities().native_skills:
        return []
    from app.core.skill_paths import SKILLS_ROOT
    from app.services import skill_repo
    from app.services.agent_skills import EXPOSED_DOMAINS
    return [SkillMount(name=meta.name.rsplit("/", 1)[-1], source=str(Path(SKILLS_ROOT) / meta.name))
            for meta in skill_repo.list_skills() if meta.name.split("/", 1)[0] in EXPOSED_DOMAINS]


def status(agent_id: str) -> dict:
    """``{connected, builtin, error}``。"""
    backend = _backend(agent_id)
    caps = backend.capabilities()
    if caps.builtin_shared:
        return {"connected": True, "builtin": True}
    if caps.transient_shared:
        return {"connected": False, "builtin": False, "transient": True}
    if not isinstance(backend, SharedConfigurable):
        return {"connected": False, "builtin": False, "error": "不支持"}
    try:
        server = SharedServer(endpoint.SERVER_NAME, endpoint.local_url(), "")
        return {"builtin": False, **backend.shared_status(server)}
    except Exception as exc:  # noqa: BLE001 —— 那家命令行的原话正是要给用户看的
        return {"connected": False, "builtin": False, "error": str(exc)[:300]}


def connect(agent_id: str) -> dict:
    backend = _backend(agent_id)
    caps = backend.capabilities()
    if caps.builtin_shared or caps.transient_shared:
        return status(agent_id)
    if not isinstance(backend, SharedConfigurable):
        raise ValueError(f"{backend.label} 不支持接入共享层")
    result = backend.shared_connect(server_for(backend), _skills(backend))
    from app.core import audit
    audit.record("agents", "shared_layer.connect", target=backend.id)
    return {"builtin": False, **result}


def disconnect(agent_id: str) -> dict:
    backend = _backend(agent_id)
    if backend.capabilities().transient_shared:
        return status(agent_id)
    if backend.capabilities().builtin_shared or not isinstance(backend, SharedConfigurable):
        raise ValueError(f"{backend.label} 不支持断开共享层")
    backend.shared_disconnect(endpoint.SERVER_NAME)
    endpoint.forget(backend.id)
    from app.core import audit
    audit.record("agents", "shared_layer.disconnect", target=backend.id)
    return status(agent_id)


async def ensure(agent_id: str) -> dict:
    """要用之前确保接上了：没接就接，接了就不动。"""
    state = await asyncio.to_thread(status, agent_id)
    if state.get("connected") or state.get("transient"):
        return state
    try:
        return await asyncio.to_thread(connect, agent_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("接入 %s 共享层失败：%s", agent_id, exc)
        return {"connected": False, "error": str(exc)[:300]}


def is_connected_quick(agent_id: str) -> Optional[bool]:
    """给列表页用：读本地配置就能判断的那几家直接给结果；要跑命令行的返回 None（由详情接口去查）。"""
    backend = _backend(agent_id)
    caps = backend.capabilities()
    if caps.builtin_shared:
        return True
    if caps.transient_shared:
        return False
    if not isinstance(backend, SharedConfigurable):
        return False
    try:
        return backend.shared_status_quick(SharedServer(endpoint.SERVER_NAME, endpoint.local_url(), ""))
    except Exception:  # noqa: BLE001
        logger.debug("快速判断 %s 接入状态失败（交给详情接口）", agent_id, exc_info=True)
        return None
