"""共享层的入口地址和本机 Agent 用的令牌。

每家本机 Agent 一个令牌（名字「本机 Claude Code · 共享层」这种），在 MCP 令牌页能看到
各自最后用的时间、能单独吊销。令牌明文要在每次起进程时塞给 Agent（claude 的 --mcp-config、
codex 的环境变量），而 mcp_tokens 只存哈希 —— 所以明文另存一份，**加密**落在数据目录
（core.secrets，和系统配置里的凭据同一把钥匙）。

吊销 / 过期 / 被删 后下一次取会自动重签，不用人去管。
"""
from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path
from typing import Optional

logger = logging.getLogger("ivyea.services.shared_layer.endpoint")

_LOCK = threading.Lock()
SERVER_NAME = "ivyea-ops"


def local_url() -> str:
    """本机 Agent 连回 ops 的地址。走回环，不绕公网域名（nginx 有读超时，长任务会被掐）。"""
    configured = (os.getenv("IVYEA_OPS_SHARED_MCP_URL") or "").strip()
    if configured:
        return configured.rstrip("/")
    from app.core.config import settings
    host = (settings.host or "127.0.0.1").strip()
    if host in ("0.0.0.0", "", "localhost"):
        host = "127.0.0.1"
    elif host in ("::", "::1"):
        host = "[::1]"
    return f"http://{host}:{settings.port}/api/mcp"


def _store() -> Path:
    from app.core.config import settings
    return settings.data_dir / "shared_layer_tokens.json"


def _load() -> dict:
    p = _store()
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text("utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        logger.warning("共享层令牌文件读不出来，按空处理（会重签）", exc_info=True)
        return {}


def _save(data: dict) -> None:
    p = _store()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(p)


def _alive(token: str) -> bool:
    from app.services import mcp_tokens
    return mcp_tokens.peek(token) is not None


def token_for(agent_id: str, label: str, scopes: tuple[str, ...] = ("read", "write")) -> str:
    """这家 Agent 的共享层令牌（明文）。没有或已失效就签一个新的。

    ``scopes`` 只在新签时用：IvyeaAgent 的数据源中转只要 ``read``（它自己的记忆、知识库本来就在手里）。
    """
    from app.core import secrets as _secrets
    from app.services import mcp_tokens
    with _LOCK:
        data = _load()
        row = data.get(agent_id) if isinstance(data.get(agent_id), dict) else {}
        token = _secrets.decrypt(row.get("token") or "") if row else ""
        if isinstance(token, str) and token and _alive(token):
            return token
        issued = mcp_tokens.issue(f"本机 {label} · 共享层", scopes=list(scopes))
        data[agent_id] = {"token_id": issued["id"], "token": _secrets.encrypt(issued["token"])}
        _save(data)
        logger.info("给 %s 签了共享层令牌 %s", label, issued["id"])
        return issued["token"]


def token_id_for(agent_id: str) -> Optional[str]:
    row = _load().get(agent_id)
    return str(row.get("token_id")) if isinstance(row, dict) and row.get("token_id") else None


def forget(agent_id: str) -> bool:
    """断开某家：吊销它的令牌并删掉明文。"""
    from app.services import mcp_tokens
    with _LOCK:
        data = _load()
        row = data.pop(agent_id, None)
        if not isinstance(row, dict):
            return False
        if row.get("token_id"):
            mcp_tokens.revoke(str(row["token_id"]))
        _save(data)
        return True
