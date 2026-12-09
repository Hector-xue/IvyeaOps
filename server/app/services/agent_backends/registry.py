"""Agent 注册表：有哪几家、全局选的是哪家、它现在能不能干活。

调用方只用这几个函数：
- :func:`current` 全局 Agent（选的那家不可用时**不**偷换，调用它会抛出说清原因的 AgentError）
- :func:`get`     按 id 取某一家（审计页可以单独指定）
- :func:`detect_all` 五家的真实状态（缓存 20 秒；``fresh=True`` 强刷）
- :func:`select`  改全局选择（校验 + 落配置 + 自动接入共享层）

加一家 Agent：写一个实现 AgentBackend 协议的模块，在 ``_BACKENDS`` 里加一行，再在
catalog.AGENTS 里登记显示名和可执行文件名。别的地方都不用改。
"""
from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

from .antigravity import AntigravityBackend
from .claude import ClaudeBackend
from .codex import CodexBackend
from .hermes import HermesBackend
from .ivyea import IvyeaBackend
from .protocol import AgentBackend, AgentError, Detection
from .settings import DEFAULT_AGENT, selected

logger = logging.getLogger("ivyea.services.agent_backends.registry")

#: 顺序 = 界面上的顺序。IvyeaAgent 排第一：它随 ops 打包，也是知识库和记忆的家。
_BACKENDS: dict[str, AgentBackend] = {
    b.id: b for b in (IvyeaBackend(), ClaudeBackend(), CodexBackend(), AntigravityBackend(), HermesBackend())
}

#: 老 id → 新 id。审计任务表、旧前端里存的是 runner 名（ivyea-agent），读进来统一转。
ALIASES = {"ivyea-agent": "ivyea", "agy": "antigravity", "claude-code": "claude"}

_DETECT_TTL = 20.0
_detect_cache: tuple[float, list[Detection]] = (0.0, [])
_detect_lock = threading.Lock()


def ids() -> list[str]:
    return list(_BACKENDS)


def normalize(agent_id: str) -> str:
    key = (agent_id or "").strip().lower()
    return ALIASES.get(key, key)


def get(agent_id: str) -> AgentBackend:
    key = normalize(agent_id)
    backend = _BACKENDS.get(key)
    if backend is None:
        raise AgentError(key or "?", f"不认识的智能体：{agent_id}", kind="unavailable")
    return backend


def current_id() -> str:
    key = normalize(selected())
    if key not in _BACKENDS:
        logger.warning("配置里的全局智能体 %r 不认识，按 %s 处理", key, DEFAULT_AGENT)
        return DEFAULT_AGENT
    return key


def current() -> AgentBackend:
    return _BACKENDS[current_id()]


def detect_all(*, fresh: bool = False) -> list[Detection]:
    """五家并行探测（每家都可能要跑一次 --version）。"""
    global _detect_cache
    with _detect_lock:
        stamp, cached = _detect_cache
        if not fresh and cached and time.monotonic() - stamp < _DETECT_TTL:
            return cached

    def one(backend: AgentBackend) -> Detection:
        try:
            return backend.detect()
        except Exception as exc:  # noqa: BLE001 —— 一家探测炸了不能带走整页
            logger.warning("探测 %s 失败", backend.id, exc_info=True)
            return Detection(id=backend.id, label=backend.label, problem=f"探测失败：{exc}",
                             capabilities=backend.capabilities())

    with ThreadPoolExecutor(max_workers=len(_BACKENDS), thread_name_prefix="agent-detect") as pool:
        result = list(pool.map(one, _BACKENDS.values()))
    with _detect_lock:
        _detect_cache = (time.monotonic(), result)
    return result


def detect(agent_id: str, *, fresh: bool = False) -> Detection:
    key = normalize(agent_id)
    for d in detect_all(fresh=fresh):
        if d.id == key:
            return d
    raise AgentError(key, f"不认识的智能体：{agent_id}", kind="unavailable")


def invalidate() -> None:
    global _detect_cache
    with _detect_lock:
        _detect_cache = (0.0, [])


def select(agent_id: str) -> dict:
    """把全局 Agent 换成 ``agent_id``。没装的不让选；装了但没登录的允许选（用户可能马上去登录），
    返回里带上问题，界面照实显示。选中非 IvyeaAgent 时顺手接入共享层（失败不挡选择）。"""
    from app.core import hub_settings
    key = normalize(agent_id)
    backend = get(key)
    det = detect(key, fresh=True)
    if not det.installed:
        raise AgentError(key, f"{backend.label} 没装在这台机器上，装好后再选", kind="unavailable")
    hub_settings.save({"global_agent": key})
    shared: Optional[dict] = None
    if key != "ivyea":
        from app.services.shared_layer import connect
        try:
            shared = connect.connect(key)
        except Exception as exc:  # noqa: BLE001
            logger.warning("切到 %s 时接入共享层失败", key, exc_info=True)
            shared = {"connected": False, "error": str(exc)[:300]}
    from app.core import audit
    audit.record("agents", "global.select", target=key)
    invalidate()
    return {"selected": key, "detection": det.to_dict(), "shared_layer": shared}
