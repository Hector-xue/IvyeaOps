"""把 ops 共享层「接入」各家 Agent 自己的配置，让用户自己开的会话（终端、/agents 页）也能用。

ops 自己起的进程（板块报告、审计）里，Claude / Codex 是**临时**挂共享层的（命令行参数），
不依赖这里。但：
- Antigravity、Hermes 没有临时挂 MCP 的参数，不接入就取不到数；
- 用户在终端里直接用 claude / codex 时，也该查得到同一份记忆和知识库。
所以选中某家当全局 Agent 时自动接入一次（幂等），系统配置里也能手动接入 / 断开。

每家用**它自己的命令行**写配置（已在临时目录逐个验证过），不去手改它们的配置文件格式 ——
格式哪天变了，它自己的命令行会跟着变，我们不会把用户配置写坏。唯一例外是 Codex：它的
``mcp add`` 不支持固定请求头，只能自己追加一段 TOML（先用它自己的 ``mcp remove`` 删旧的）。

令牌是本机专用、可单独吊销的（MCP 令牌页能看到「本机 Claude Code · 共享层」）。
它会以明文出现在那家 Agent 的配置文件里 —— 和用户自己接任何 MCP 服务一样，配置文件本来就是
放凭据的地方。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
from pathlib import Path
from typing import Callable, Optional

from app.core.proc import no_window_kwargs

from . import endpoint

logger = logging.getLogger("ivyea.services.shared_layer.connect")

NAME = endpoint.SERVER_NAME
_TIMEOUT = 60


def _cli(agent_id: str, args: list[str], *, timeout: float = _TIMEOUT) -> subprocess.CompletedProcess:
    from app.services.agent_backends import locate
    from app.services.agent_backends.cli_stream import build_env
    binary = locate.find(agent_id)
    if not binary:
        raise RuntimeError("本机没装")
    allow = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "CODEX_HOME", "CLAUDE_CONFIG_DIR")
    return subprocess.run([binary, *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=timeout, stdin=subprocess.DEVNULL, env=build_env(binary, allow=allow),
                          **no_window_kwargs())


def _ok(proc: subprocess.CompletedProcess, what: str) -> None:
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()[-300:]
        raise RuntimeError(f"{what}失败（退出码 {proc.returncode}）：{detail}")


# ── Claude Code ──────────────────────────────────────────────────────────

def _claude_status(url: str) -> dict:
    cfg_dir = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home())
    path = cfg_dir / ".claude.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"connected": False}
    srv = ((data.get("mcpServers") or {}).get(NAME)) if isinstance(data, dict) else None
    if not isinstance(srv, dict):
        return {"connected": False}
    auth = str((srv.get("headers") or {}).get("Authorization") or "")
    return {"connected": srv.get("url") == url and auth.startswith("Bearer "),
            "stale": srv.get("url") != url}


def _claude_connect(url: str, token: str) -> None:
    _cli("claude", ["mcp", "remove", NAME, "-s", "user"])          # 没有也无妨
    _ok(_cli("claude", ["mcp", "add", "-s", "user", "--transport", "http", NAME, url,
                        "--header", f"Authorization: Bearer {token}"]), "claude mcp add ")
    mount_claude_skills()


def _claude_disconnect() -> None:
    _cli("claude", ["mcp", "remove", NAME, "-s", "user"])
    unmount_claude_skills()


# ── Codex ────────────────────────────────────────────────────────────────

def _codex_status(url: str) -> dict:
    proc = _cli("codex", ["mcp", "list", "--json"])
    try:
        rows = json.loads(proc.stdout[proc.stdout.find("["):]) if "[" in proc.stdout else []
    except ValueError:
        rows = []
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, dict) and row.get("name") == NAME:
            t = row.get("transport") or {}
            auth = str((t.get("http_headers") or {}).get("Authorization") or "")
            return {"connected": t.get("url") == url and auth.startswith("Bearer ") and row.get("enabled", True),
                    "stale": t.get("url") != url}
    return {"connected": False}


def _codex_config() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "config.toml"


def _codex_connect(url: str, token: str) -> None:
    _cli("codex", ["mcp", "remove", NAME])
    cfg = _codex_config()
    cfg.parent.mkdir(parents=True, exist_ok=True)
    existing = cfg.read_text(encoding="utf-8") if cfg.is_file() else ""
    block = (f'\n# IvyeaOps 共享层（知识库 / 记忆 / 技能 / 数据源）。在 IvyeaOps 系统配置 → 智能体 里断开\n'
             f'[mcp_servers.{NAME}]\nurl = "{url}"\nhttp_headers = {{ Authorization = "Bearer {token}" }}\n')
    cfg.write_text(existing.rstrip("\n") + "\n" + block, encoding="utf-8")
    try:
        os.chmod(cfg, 0o600)
    except OSError:
        pass
    state = _codex_status(url)
    if not state.get("connected"):
        raise RuntimeError("写进 ~/.codex/config.toml 了，但 codex mcp list 读不回来")


def _codex_disconnect() -> None:
    _cli("codex", ["mcp", "remove", NAME])


# ── Antigravity ──────────────────────────────────────────────────────────

def _agy_status(url: str) -> dict:
    proc = _cli("antigravity", ["mcp", "list"])
    out = proc.stdout or ""
    return {"connected": NAME in out and url in out} if NAME in out else {"connected": False}


def _agy_connect(url: str, token: str) -> None:
    _cli("antigravity", ["mcp", "remove", NAME])
    _ok(_cli("antigravity", ["mcp", "add", "--type", "http", "--header", f"Authorization: Bearer {token}",
                             NAME, url]), "agy mcp add ")


def _agy_disconnect() -> None:
    _cli("antigravity", ["mcp", "remove", NAME])


# ── Hermes ───────────────────────────────────────────────────────────────

def _hermes_status(url: str) -> dict:
    proc = _cli("hermes", ["config", "get", f"mcp_servers.{NAME}.url"])
    got = (proc.stdout or "").strip().splitlines()[-1:] or [""]
    return {"connected": proc.returncode == 0 and got[0].strip() == url,
            "stale": proc.returncode == 0 and bool(got[0].strip()) and got[0].strip() != url}


def _hermes_connect(url: str, token: str) -> None:
    _ok(_cli("hermes", ["config", "set", "--force", f"mcp_servers.{NAME}.url", url]), "hermes config set ")
    _ok(_cli("hermes", ["config", "set", "--force", f"mcp_servers.{NAME}.headers.Authorization",
                        f"Bearer {token}"]), "hermes config set ")


def _hermes_disconnect() -> None:
    _cli("hermes", ["config", "unset", f"mcp_servers.{NAME}"])


_CONNECTORS: dict[str, tuple[Callable[[str], dict], Callable[[str, str], None], Callable[[], None]]] = {
    "claude": (_claude_status, _claude_connect, _claude_disconnect),
    "codex": (_codex_status, _codex_connect, _codex_disconnect),
    "antigravity": (_agy_status, _agy_connect, _agy_disconnect),
    "hermes": (_hermes_status, _hermes_connect, _hermes_disconnect),
}


def _label(agent_id: str) -> str:
    from app.services.agent_backends.catalog import label
    return label(agent_id)


def status(agent_id: str) -> dict:
    """``{connected, builtin, error}``。IvyeaAgent 是内置的（工具桥 + 它自己就是知识库和记忆的家）。"""
    if agent_id == "ivyea":
        return {"connected": True, "builtin": True}
    conn = _CONNECTORS.get(agent_id)
    if not conn:
        return {"connected": False, "error": "不支持"}
    try:
        return {"builtin": False, **conn[0](endpoint.local_url())}
    except Exception as exc:  # noqa: BLE001
        return {"connected": False, "builtin": False, "error": str(exc)[:300]}


def connect(agent_id: str) -> dict:
    if agent_id == "ivyea":
        return status(agent_id)
    conn = _CONNECTORS.get(agent_id)
    if not conn:
        raise ValueError(f"不支持接入：{agent_id}")
    token = endpoint.token_for(agent_id, _label(agent_id))
    conn[1](endpoint.local_url(), token)
    from app.core import audit
    audit.record("agents", "shared_layer.connect", target=agent_id)
    return status(agent_id)


def disconnect(agent_id: str) -> dict:
    conn = _CONNECTORS.get(agent_id)
    if not conn:
        raise ValueError(f"不支持断开：{agent_id}")
    conn[2]()
    endpoint.forget(agent_id)
    from app.core import audit
    audit.record("agents", "shared_layer.disconnect", target=agent_id)
    return status(agent_id)


async def ensure(agent_id: str) -> dict:
    """要用之前确保接上了：没接就接，接了就不动。"""
    state = await asyncio.to_thread(status, agent_id)
    if state.get("connected"):
        return state
    try:
        return await asyncio.to_thread(connect, agent_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("接入 %s 共享层失败：%s", agent_id, exc)
        return {"connected": False, "error": str(exc)[:300]}


# ── Claude 原生技能挂载 ───────────────────────────────────────────────────

_MOUNT_MARK = ".ivyea-ops-mounted"


def _claude_skills_dir() -> Path:
    base = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    return base / "skills"


def mount_claude_skills() -> dict:
    """把 Skill 中心 amazon 域的技能软链接进 ~/.claude/skills，Claude 会话里能直接用。

    只建我们自己的链接；同名的已有目录（用户自己的技能）一律不碰。挂过哪些记在
    ``.ivyea-ops-mounted`` 里，断开时只删这些。
    """
    from app.services import skill_repo
    from app.services.agent_skills import EXPOSED_DOMAINS
    from app.core.skill_paths import SKILLS_ROOT
    target = _claude_skills_dir()
    target.mkdir(parents=True, exist_ok=True)
    mounted, skipped = [], []
    for meta in skill_repo.list_skills():
        if meta.name.split("/", 1)[0] not in EXPOSED_DOMAINS:
            continue
        src = (Path(SKILLS_ROOT) / meta.name).resolve()
        link = target / meta.name.rsplit("/", 1)[-1]
        if link.is_symlink():
            if link.resolve() == src:
                mounted.append(link.name)
                continue
            skipped.append(link.name)
            continue
        if link.exists():
            skipped.append(link.name)
            continue
        try:
            link.symlink_to(src, target_is_directory=True)
            mounted.append(link.name)
        except OSError as exc:
            # Windows 没开发者模式时建不了软链接：技能照样能经共享层的 MCP 读到
            logger.info("挂载技能 %s 失败（经 MCP 仍可用）：%s", meta.name, exc)
            skipped.append(link.name)
    (target / _MOUNT_MARK).write_text("\n".join(mounted), encoding="utf-8")
    return {"mounted": mounted, "skipped": skipped}


def unmount_claude_skills() -> None:
    target = _claude_skills_dir()
    mark = target / _MOUNT_MARK
    if not mark.is_file():
        return
    for name in mark.read_text(encoding="utf-8").splitlines():
        link = target / name.strip()
        if name.strip() and link.is_symlink():
            link.unlink()
    mark.unlink()


def is_connected_quick(agent_id: str) -> Optional[bool]:
    """给列表页用：只读本地配置的那几家快速判断，要跑命令行的返回 None（由详情接口去查）。"""
    if agent_id == "ivyea":
        return True
    if agent_id == "claude":
        return bool(_claude_status(endpoint.local_url()).get("connected"))
    return None
