"""全局 Agent 相关的配置读取。配置项本身登记在 core/hub_settings 的 _DEFAULTS 里。

- ``global_agent``      全局 Agent 的 id；不设置 = ivyea，行为与加这个功能之前完全一样。
- ``agent_models``      各家用哪个模型（JSON 对象 {"claude": "opus", ...}），空 = 用那家自己的默认。
- ``agent_cli_concurrency`` 每家同时最多几个子进程。
"""
from __future__ import annotations

import json
import logging

logger = logging.getLogger("ivyea.services.agent_backends.settings")

DEFAULT_AGENT = "ivyea"


def selected() -> str:
    try:
        from app.core import hub_settings
        value = str(hub_settings.get("global_agent") or "").strip().lower()
    except Exception:  # noqa: BLE001
        logger.debug("读 global_agent 失败（旁路）", exc_info=True)
        value = ""
    return value or DEFAULT_AGENT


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
