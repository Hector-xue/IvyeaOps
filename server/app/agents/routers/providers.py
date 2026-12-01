"""Provider info routes (mounted at ``/providers``) — auth status, models,
skills, and MCP servers, port of the provider routes in claudecodeui's
provider.routes.ts.

装没装、登录没有、MCP 有哪些，全部读真实状态（app/agents/overview.py）。只有四家有驱动：
claude / codex / hermes / ivyea。其余 provider 一律报「不支持」，前端也不列。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from fastapi import APIRouter
from pydantic import BaseModel

from app.agents import overview as _ov

logger = logging.getLogger("ivyea.agents.routers.providers")

router = APIRouter()

_CLAUDE_MODELS = {
    "OPTIONS": [
        {"value": "default", "label": "Default (recommended)",
         "description": "Use the default model · $5/$25 per Mtok"},
        {"value": "sonnet", "label": "Sonnet", "description": "Best for everyday tasks · $3/$15 per Mtok"},
        {"value": "sonnet[1m]", "label": "Sonnet (1M context)", "description": "For long sessions · $3/$15 per Mtok"},
        {"value": "haiku", "label": "Haiku", "description": "Fastest for quick answers · $1/$5 per Mtok"},
    ],
    "DEFAULT": "default",
}
_DEFAULT_MODELS = {"OPTIONS": [{"value": "default", "label": "Default"}], "DEFAULT": "default"}


def _opts(values: list[str]) -> dict:
    return {"OPTIONS": [{"value": v, "label": v} for v in values], "DEFAULT": values[0]}


# agents provider id -> ops agent_registry agent id. For these we return the
# REAL configured/live model list (claude ~/.claude/settings, hermes
# ~/.hermes/config.yaml, codex its config) the user already maintains, instead
# of a hardcoded guess.
_PROVIDER_TO_AGENT = {"claude": "claude", "codex": "codex", "hermes": "hermes", "agy": "antigravity", "ivyea": "ivyea"}


def _agent_models(provider: str) -> Optional[dict]:
    agent_id = _PROVIDER_TO_AGENT.get(provider)
    if not agent_id:
        return None
    try:
        from app.services import agent_session_service as svc
        for a in svc.list_agents_db():
            if a.get("id") == agent_id and a.get("models"):
                models = [m for m in a["models"] if isinstance(m, str)]
                if not models:
                    return None
                default = a.get("default_model") or models[0]
                if default not in models:
                    models = [default] + models
                return {"OPTIONS": [{"value": m, "label": m} for m in models], "DEFAULT": default}
    except Exception:
        logger.debug("models = 失败（旁路，已忽略）", exc_info=True)
    return None


# Real model catalogs for the providers we actually drive (mirrors ops
# agent_registry static_models). Others fall back to a single "default".
# NOTE: hermes is deliberately NOT listed here — its picker is served live
# from ~/.hermes/config.yaml via _hermes_catalog() (see the models endpoint).
_PROVIDER_MODELS = {
    "claude": _CLAUDE_MODELS,
    "codex": _opts(["gpt-5.5", "gpt-5", "gpt-5-codex", "o3", "o4-mini", "codex-mini"]),
    # ivyea 的主脑在 CLI 内配置（ivyea /model），chat -p 没有 -m 覆盖 —— 只列 default。
    "ivyea": {"OPTIONS": [{"value": "default", "label": "default（ivyea 配置的主脑）",
                           "description": "模型在服务器上用 ivyea /model 或 ivyea config 配置"}],
              "DEFAULT": "default"},
}


def _hermes_catalog() -> dict:
    """Honest hermes model list: ONLY the models ~/.hermes/config.yaml actually
    uses (primary + fallbacks).

    The chat picker cannot override hermes's model — hermes runs one-shot
    without ``-m`` (chat_skip_model) and uses its persisted config, so listing
    anything else would be misleading. To change or add models, edit the Hermes
    provider/model in Hub Settings (枢纽设置), which writes config.yaml.
    """
    try:
        from app.services.agent_registry import _read_hermes_models
        configured = _read_hermes_models()
    except Exception:
        configured = []
    if not configured:
        return _DEFAULT_MODELS
    options = []
    for i, m in enumerate(configured):
        if i == 0:
            options.append({"value": m, "label": m,
                            "description": "config.yaml 主模型 · 在终端里运行 hermes model 修改"})
        else:
            options.append({"value": m, "label": f"{m}（兜底）",
                            "description": "config.yaml 兜底模型 · 主模型失败时自动启用"})
    return {"OPTIONS": options, "DEFAULT": configured[0]}


def _ok(data) -> dict:
    return {"success": True, "data": data}


def _claude_credentials() -> dict:
    """Mirror ClaudeProviderAuth.checkCredentials priority order."""
    if (os.environ.get("ANTHROPIC_API_KEY") or "").strip():
        return {"authenticated": True, "email": "API Key Auth", "method": "api_key"}
    # ~/.claude/settings.json env block
    try:
        settings = json.loads((Path.home() / ".claude" / "settings.json").read_text(encoding="utf-8"))
        env = settings.get("env") if isinstance(settings.get("env"), dict) else {}
        if (env.get("ANTHROPIC_API_KEY") or "").strip():
            return {"authenticated": True, "email": "API Key Auth", "method": "api_key"}
        if (env.get("ANTHROPIC_AUTH_TOKEN") or "").strip():
            return {"authenticated": True, "email": "Configured via settings.json", "method": "api_key"}
    except (OSError, ValueError):
        logger.debug("json.loads 失败（旁路，已忽略）", exc_info=True)
    # ~/.claude/.credentials.json -> claudeAiOauth.accessToken
    try:
        creds = json.loads((Path.home() / ".claude" / ".credentials.json").read_text(encoding="utf-8"))
        oauth = creds.get("claudeAiOauth") if isinstance(creds.get("claudeAiOauth"), dict) else {}
        token = (oauth.get("accessToken") or "").strip()
        if token:
            expires_at = oauth.get("expiresAt")
            email = creds.get("email") or creds.get("user")
            if not isinstance(expires_at, (int, float)) or time.time() * 1000 < expires_at:
                return {"authenticated": True, "email": email, "method": "credentials_file"}
            return {"authenticated": False, "email": None, "method": None,
                    "error": "Claude login has expired. Run claude /login again."}
    except FileNotFoundError:
        logger.debug("json.loads 失败（旁路，已忽略）", exc_info=True)
    except ValueError:
        return {"authenticated": False, "email": None, "method": None,
                "error": "Claude credentials are unreadable. Run claude /login again."}
    except OSError:
        logger.debug("json.loads 失败（旁路，已忽略）", exc_info=True)
    return {"authenticated": False, "email": None, "method": None,
            "error": "Claude CLI is not authenticated. Run claude /login or configure ANTHROPIC_API_KEY."}


@router.get("/overview")
async def overview() -> dict:
    return _ok({"agents": await asyncio.to_thread(_ov.all_status)})


@router.get("/{provider}/auth/status")
async def auth_status(provider: str) -> dict:
    provider = provider.strip().lower()
    if provider not in _ov.DRIVEN:
        return _ok({"installed": False, "provider": provider, "authenticated": False, "email": None,
                    "method": None, "error": "这个智能体没有接入"})
    st = await asyncio.to_thread(_ov.status, provider)
    return _ok({"installed": st["installed"], "provider": provider, "authenticated": st["ready"],
                "email": st["account"] or None, "method": "api_key" if st["fix"] == "" and provider in ("hermes", "ivyea") else None,
                "error": st["problem"] or None})


@router.get("/{provider}/models")
async def models(provider: str, bypassCache: bool = False) -> dict:
    provider = provider.strip().lower()
    # Hermes is special: its effective model lives in ~/.hermes/config.yaml and
    # the picker can't override it, so serve the live configured models only.
    if provider == "hermes":
        catalog = _hermes_catalog()
    else:
        # Prefer the real registry models; fall back to claude's rich catalog or
        # a static list, then a bare default.
        catalog = _agent_models(provider) or _PROVIDER_MODELS.get(provider) or _DEFAULT_MODELS
    # The frontend discards the catalog unless `cache` is a truthy
    # ProviderModelsCacheInfo {updatedAt, expiresAt, source} — so always send one.
    now = datetime.now(timezone.utc)
    cache = {"updatedAt": now.isoformat(),
             "expiresAt": (now + timedelta(hours=1)).isoformat(),
             "source": "fresh"}
    return _ok({"provider": provider, "models": catalog, "cache": cache})


@router.get("/{provider}/skills")
async def skills(provider: str, workspacePath: str | None = None) -> dict:
    return _ok({"provider": provider.strip().lower(), "skills": []})


@router.get("/{provider}/mcp/servers")
async def mcp_servers(provider: str) -> dict:
    return _ok(await asyncio.to_thread(_ov.mcp_servers, provider.strip().lower()))


class _ActiveModelBody(BaseModel):
    model: str | None = None


@router.post("/{provider}/sessions/{session_id}/active-model")
async def change_active_model(provider: str, session_id: str, body: _ActiveModelBody) -> dict:
    # 只有 claude / codex 每轮都能带模型参数；hermes 和 ivyea 用它们自己配置里的模型
    ok = provider.strip().lower() in ("claude", "codex")
    return _ok({"provider": provider.strip().lower(), "sessionId": session_id,
                "supported": ok, "changed": ok and bool(body.model), "model": body.model})
