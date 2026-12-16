"""Sync IvyeaOps settings into the runner config files.

Called whenever hub_settings are saved, and once per boot with the full
settings dict. Idempotent — safe to call repeatedly.

Responsibilities:
  1. LLM model config  → config.yaml model + fallback_providers
                          + ~/.hermes/.env API key variables
  2. Sorftime key      → mcp_servers.sorftime URL query param
  3. SIF key           → mcp_servers.sif_mcp Bearer token
  4. SellerSprite key  → mcp_servers.sellersprite (stdio MCP)
  5. All three keys    → ~/.ivyea/mcp.json, so IvyeaAgent (the default brain)
                          can reach the same data sources — without this a
                          fresh install has the keys in System Settings and an
                          agent with zero MCP servers.
"""
from __future__ import annotations

import json
import logging
import os
import re

from pathlib import Path
from typing import Any, Dict

import yaml  # PyYAML — available in the IvyeaOps venv

logger = logging.getLogger("ivyea.services.hermes_config_sync")


_HERMES_CFG  = Path.home() / ".hermes" / "config.yaml"
_HERMES_ENV  = Path.home() / ".hermes" / ".env"
_MCP_SCRIPT  = Path(__file__).resolve().parents[2] / "tools" / "sellersprite_mcp.py"


def _agent_mcp_file() -> Path:
    """IvyeaAgent's MCP registry — honours IVYEA_HOME like the agent does."""
    home = os.environ.get("IVYEA_HOME") or str(Path.home() / ".ivyea")
    return Path(home) / "mcp.json"

# Map provider id → (env_var_name, default_base_url)
_PROVIDER_ENV: Dict[str, tuple[str, str]] = {
    "deepseek":   ("DEEPSEEK_API_KEY",               "https://api.deepseek.com/v1"),
    "anthropic":  ("ANTHROPIC_API_KEY",              ""),
    "openai":     ("OPENAI_API_KEY",                 "https://api.openai.com/v1"),
    "openrouter": ("OPENROUTER_API_KEY",             "https://openrouter.ai/api/v1"),
    "google":     ("GOOGLE_GENERATIVE_AI_API_KEY",   ""),
    "groq":       ("GROQ_API_KEY",                   "https://api.groq.com/openai/v1"),
    "together":   ("TOGETHER_API_KEY",               "https://api.together.xyz/v1"),
    "minimax":    ("MINIMAX_API_KEY",                ""),
    "zhipu":      ("ZHIPUAI_API_KEY",                ""),
    "kimi":       ("KIMI_API_KEY",                   "https://api.kimi.com/coding/v1"),
    "xiaomi":     ("XIAOMI_API_KEY",                 "https://token-plan-sgp.xiaomimimo.com/v1"),
    "custom":     ("",                               ""),
}


# ── YAML helpers (round-trip preserving comments as best as PyYAML can) ──────

def _load() -> Dict[str, Any]:
    if not _HERMES_CFG.exists():
        return {}
    try:
        return yaml.safe_load(_HERMES_CFG.read_text("utf-8")) or {}
    except Exception:
        return {}


def _save(cfg: Dict[str, Any]) -> None:
    _HERMES_CFG.parent.mkdir(parents=True, exist_ok=True)
    tmp = _HERMES_CFG.with_suffix(".yaml.tmp")
    tmp.write_text(yaml.dump(cfg, allow_unicode=True, default_flow_style=False), "utf-8")
    tmp.replace(_HERMES_CFG)


# ── Sync functions ────────────────────────────────────────────────────────────

def sync_sorftime(key: str) -> None:
    """Update Sorftime URL query param in hermes config."""
    cfg = _load()
    mcp = cfg.setdefault("mcp_servers", {})
    sorftime = mcp.setdefault("sorftime", {})
    if key:
        base = re.sub(r"\?.*$", "", sorftime.get("url", "")) or "https://mcp.sorftime.com"
        sorftime["url"] = f"{base}?key={key}"
    sorftime.setdefault("timeout", 180)
    sorftime.setdefault("connect_timeout", 60)
    _save(cfg)


def sync_sif(key: str) -> None:
    """Update SIF MCP Bearer token in hermes config."""
    cfg = _load()
    mcp = cfg.setdefault("mcp_servers", {})
    sif = mcp.setdefault("sif_mcp", {})
    sif["url"] = "https://mcp.sif.com/mcp"
    sif.setdefault("timeout", 120)
    sif.setdefault("connect_timeout", 60)
    if key:
        sif.setdefault("headers", {})["Authorization"] = f"Bearer {key}"
    _save(cfg)


def sync_sellersprite(key: str) -> None:
    """Register sellersprite stdio MCP in hermes config."""
    cfg  = _load()
    mcp  = cfg.setdefault("mcp_servers", {})
    entry = mcp.setdefault("sellersprite", {})

    script = str(_MCP_SCRIPT)
    python  = _python_bin()
    entry["command"] = python
    entry["args"]    = [script]
    entry["env"]     = {"SELLERSPRITE_KEY": key} if key else {}
    entry.setdefault("timeout", 30)

    _save(cfg)


def sync_agent_mcp(updates: Dict[str, Any]) -> None:
    """Mirror the data-source keys into ~/.ivyea/mcp.json for IvyeaAgent.

    Only writes: a server is registered/refreshed when IvyeaOps holds a key for
    it, and otherwise left exactly as it is. Nothing is ever removed — boot
    replays this with the *full* settings dict, so an unset key there is
    indistinguishable from a cleared one, and a user who ran ``ivyea mcp add``
    themselves must not lose their entry. Servers are marked ``trusted``: they
    are read-only data APIs whose keys the operator entered in System Settings,
    and an approval prompt no one can answer would just stall unattended runs.
    """
    path = _agent_mcp_file()
    try:
        cfg = json.loads(path.read_text("utf-8")) if path.exists() else {}
    except Exception:
        cfg = {}
    if not isinstance(cfg, dict):
        cfg = {}
    servers = cfg.setdefault("mcpServers", {})
    if not isinstance(servers, dict):
        servers = cfg["mcpServers"] = {}

    def entry(name: str) -> Dict[str, Any]:
        item = servers.get(name)
        return item if isinstance(item, dict) else {}

    changed = False

    key = str(updates.get("sorftime_key") or "").strip()
    if key:
        item = entry("sorftime")
        base = re.sub(r"\?.*$", "", str(item.get("url") or "")) or "https://mcp.sorftime.com"
        item.update({"transport": "http", "url": f"{base}?key={key}", "trusted": True, "readOnly": True})
        servers["sorftime"] = item
        changed = True

    key = str(updates.get("sif_key") or "").strip()
    if key:
        item = entry("sif_mcp")
        item.update({"transport": "http", "url": "https://mcp.sif.com/mcp", "trusted": True, "readOnly": True})
        headers = item.get("headers")
        item["headers"] = {**(headers if isinstance(headers, dict) else {}),
                           "Authorization": f"Bearer {key}"}
        servers["sif_mcp"] = item
        changed = True

    key = str(updates.get("sellersprite_key") or "").strip()
    if key:
        item = entry("sellersprite")
        item.update({"transport": "stdio", "command": _python_bin(),
                     "args": [str(_MCP_SCRIPT)], "env": {"SELLERSPRITE_KEY": key},
                     "trusted": True, "readOnly": True})
        servers["sellersprite"] = item
        changed = True

    if not changed:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), "utf-8")
    tmp.replace(path)
    try:
        path.chmod(0o600)   # it holds API keys
    except OSError:
        logger.debug("path.chmod 失败（旁路，已忽略）", exc_info=True)


def _python_bin() -> str:
    return os.environ.get("IVYEA_OPS_PYTHON", "python3")


def _read_env_file() -> Dict[str, str]:
    """Parse ~/.hermes/.env into a dict (skip comments and blanks)."""
    result: Dict[str, str] = {}
    if not _HERMES_ENV.exists():
        return result
    for line in _HERMES_ENV.read_text("utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" in line:
            k, _, v = line.partition("=")
            result[k.strip()] = v.strip()
    return result


def _write_env_file(env: Dict[str, str]) -> None:
    """Write back ~/.hermes/.env preserving comments; update/add key=value lines."""
    if not _HERMES_ENV.exists():
        _HERMES_ENV.parent.mkdir(parents=True, exist_ok=True)
        lines: list[str] = []
    else:
        lines = _HERMES_ENV.read_text("utf-8").splitlines()

    written = set()
    new_lines: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("#") or not stripped:
            new_lines.append(line)
            continue
        if "=" in stripped:
            k = stripped.partition("=")[0].strip()
            if k in env:
                new_lines.append(f"{k}={env[k]}")
                written.add(k)
                continue
        new_lines.append(line)

    # Append keys not already in the file
    for k, v in env.items():
        if k not in written:
            new_lines.append(f"{k}={v}")

    tmp = _HERMES_ENV.with_suffix(".env.tmp")
    tmp.write_text("\n".join(new_lines) + "\n", "utf-8")
    tmp.replace(_HERMES_ENV)


RELAY_AGENT_ID = "ivyea-relay"


def sync_agent_relay() -> bool:
    """接了自定义数据源（Helium 10、西柚这类）时，把 ops 的数据源中转挂进 IvyeaAgent 的 MCP。

    别家智能体经 ops 共享层（``ivyea_datasource_call``）用得到自定义源；IvyeaAgent 的共享层是
    「内置」的，只挂了 Sorftime / 卖家精灵 / SIF 这几台直连 —— 自定义源它一直调不到（2026-12-16 发现）。
    密钥（含 Helium 10 会过期续期的登录令牌）都留在 ops，这里只写一个本机只读令牌。

    - 没有启用着的自定义源：不挂；之前我们挂过的就撤掉。**没接自定义源的老用户什么都不变。**
    - 用户自己配了同名的 ``ivyea-ops``（没带我们的标记）：不碰。
    返回这次有没有改文件。
    """
    from app.services import custom_source_registry
    from app.services.shared_layer import endpoint

    path = _agent_mcp_file()
    try:
        cfg = json.loads(path.read_text("utf-8")) if path.exists() else {}
    except Exception:
        cfg = {}
    if not isinstance(cfg, dict):
        cfg = {}
    servers = cfg.setdefault("mcpServers", {})
    if not isinstance(servers, dict):
        servers = cfg["mcpServers"] = {}
    name = endpoint.SERVER_NAME
    current = servers.get(name)
    ours = isinstance(current, dict) and current.get("managedBy") == "ivyea-ops"
    need = any(item.get("enabled", True) for item in custom_source_registry.list_all(redact=True))

    if not need:
        if not ours:
            return False
        del servers[name]
        endpoint.forget(RELAY_AGENT_ID)
    else:
        if current is not None and not ours:
            return False
        token = endpoint.token_for(RELAY_AGENT_ID, "IvyeaAgent 数据源中转", scopes=("read",))
        want = {"transport": "http", "url": endpoint.local_url(),
                "headers": {"Authorization": f"Bearer {token}"},
                "trusted": True, "readOnly": True, "managedBy": "ivyea-ops"}
        if current == want:
            return False
        servers[name] = want
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), "utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(path)
    return True


# ── Public entry point ────────────────────────────────────────────────────────

def on_settings_saved(updates: Dict[str, Any]) -> None:
    """Called after hub_settings.save() with the full updated settings dict."""
    import logging
    _log = logging.getLogger(__name__)

    if "sorftime_key" in updates:
        try:
            sync_sorftime((updates.get("sorftime_key") or "").strip())
        except Exception as exc:  # noqa: BLE001
            _log.warning("hermes sorftime sync failed: %s", exc)

    if "sif_key" in updates:
        try:
            sync_sif((updates.get("sif_key") or "").strip())
        except Exception as exc:  # noqa: BLE001
            _log.warning("hermes sif sync failed: %s", exc)

    if "sellersprite_key" in updates:
        try:
            sync_sellersprite((updates.get("sellersprite_key") or "").strip())
        except Exception as exc:  # noqa: BLE001
            _log.warning("hermes sellersprite sync failed: %s", exc)

    # Same keys, IvyeaAgent's own registry (~/.ivyea/mcp.json).
    try:
        sync_agent_mcp(updates)
    except Exception as exc:  # noqa: BLE001
        _log.warning("ivyea-agent mcp sync failed: %s", exc)

    # 自定义数据源（存在 custom_data_sources 里）经 ops 中转给 IvyeaAgent。开机重放时也走这里。
    try:
        sync_agent_relay()
    except Exception as exc:  # noqa: BLE001
        _log.warning("ivyea-agent 数据源中转同步失败: %s", exc)
