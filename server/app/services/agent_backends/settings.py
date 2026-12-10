"""全局 Agent 相关的配置读取。配置项本身登记在 core/hub_settings 的 _DEFAULTS 里。

- ``global_agent``      全局 Agent 的 id；不设置 = ivyea，行为与加这个功能之前完全一样。
- ``agent_models``      各家用哪个模型（JSON 对象 {"claude": "opus", ...}），空 = 用那家自己的默认。
- ``agent_cli_concurrency`` 每家同时最多几个子进程。
"""
from __future__ import annotations

import json
import logging

logger = logging.getLogger("ivyea.services.agent_backends.settings")

from .catalog import builtin_id

#: 没选过全局智能体 = 随 ops 打包的那一家（老用户升级后行为不变）
DEFAULT_AGENT = builtin_id()


def selected() -> str:
    try:
        from app.core import hub_settings
        value = str(hub_settings.get("global_agent") or "").strip().lower()
    except Exception:  # noqa: BLE001
        logger.debug("读 global_agent 失败（旁路）", exc_info=True)
        value = ""
    return value or DEFAULT_AGENT


def audit_default() -> str:
    """审计「自动」的首选：系统配置里单独指定过（``audit_default_runner``）就用它，否则跟随全局 Agent。

    老配置里存的 ``hermes`` 按随 ops 打包的那一家处理：2026-08 起它一直被当作 IvyeaAgent，不做
    设置的老用户升级后不能突然换到 Hermes 上跑。返回的是还没规整的名字（可能是老执行器名
    ``ivyea-agent``），由 registry.normalize 统一。
    """
    try:
        from app.core import hub_settings
        value = str(hub_settings.get("audit_default_runner") or "").strip().lower()
    except Exception:  # noqa: BLE001
        logger.debug("读 audit_default_runner 失败（旁路）", exc_info=True)
        value = ""
    if value == "hermes":
        return DEFAULT_AGENT
    return value or selected()


def models() -> dict[str, str]:
    try:
        from app.core import hub_settings
        raw = hub_settings.get("agent_models") or ""
    except Exception:  # noqa: BLE001
        return {}
    if isinstance(raw, dict):
        data = raw
    else:
        try:
            data = json.loads(str(raw) or "{}")
        except ValueError:
            logger.warning("agent_models 不是合法 JSON，按空处理")
            return {}
    return {str(k): str(v).strip() for k, v in data.items() if isinstance(data, dict) and str(v).strip()}


def agent_model(agent_id: str) -> str:
    return models().get(agent_id, "")
