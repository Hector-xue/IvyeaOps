"""外部智能体的真实状态：装没装、什么版本、登录没有、用什么模型、差什么。

以前各家的判断散在 providers.py 里，而且好几处是假的：Hermes 永远报「已安装」，Codex 装了就算
登录；没有驱动的四家（Cursor / Gemini / OpenCode / Antigravity）也列在选择器里，发了消息没有回音。
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.core.proc import no_window_kwargs

logger = logging.getLogger("ivyea.agents.overview")

#: 有后端驱动的四家。前端的清单（client/src/agents/constants/providers.ts）和它对齐。
DRIVEN = ("claude", "codex", "hermes", "ivyea")

_META = {
    "claude": ("Claude Code", "Anthropic 的命令行智能体，写代码、改项目"),
    "codex": ("Codex", "OpenAI 的命令行智能体，写代码、改项目"),
    "hermes": ("Hermes", "开源命令行智能体，可接自己的模型"),
    "ivyea": ("IvyeaAgent", "本机自带。运营类的事直接去任务台更顺手"),
}
_VERSIONS: Dict[str, tuple[float, str]] = {}


def find(provider: str) -> Optional[str]:
    from app.services import runners
    path = runners._find_bin({"ivyea": "ivyea-agent"}.get(provider, provider))   # noqa: SLF001
    if path and (os.path.isfile(path) or shutil.which(path)):
        return path
    return None


def _version(path: str) -> str:
    """版本号。最多等 1.5 秒：Hermes 的 --version 会顺手联网查更新，要 10 秒，不能拖着整页等。
    没等到的在后台接着取，下次打开就有了。"""
    t = threading.Thread(target=lambda: _read_version(path), daemon=True, name="agent-version")
    t.start()
    t.join(1.5)
    return (_VERSIONS.get(path) or (0.0, ""))[1]


def _read_version(path: str) -> str:
    """`--version` 的第一个版本号。按文件改动时间缓存：升级了自然失效。"""
    try:
        stamp = os.stat(os.path.realpath(path)).st_mtime
    except OSError:
        stamp = 0.0
    hit = _VERSIONS.get(path)
    if hit and hit[0] == stamp:
        return hit[1]
    try:
        env = {**os.environ, "PATH": os.pathsep.join([str(Path(path).parent), os.environ.get("PATH", "")])}
        out = subprocess.run([path, "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                             timeout=40, stdin=subprocess.DEVNULL, env=env, **no_window_kwargs())
        m = re.search(r"\d+\.\d+(?:\.\d+)?", (out.stdout or "") + (out.stderr or ""))
        ver = m.group(0) if m else ""
    except (OSError, subprocess.SubprocessError):
        return ""
    _VERSIONS[path] = (stamp, ver)
    return ver


def _codex_account() -> Dict[str, Any]:
    """只看有没有凭据和是哪种，不取值。"""
    if (os.environ.get("OPENAI_API_KEY") or "").strip():
        return {"ok": True, "account": "API Key"}
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    try:
        d = json.loads((home / "auth.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"ok": False, "account": ""}
    if isinstance(d.get("tokens"), dict) and d["tokens"].get("access_token"):
        return {"ok": True, "account": "ChatGPT 账号"}
    if d.get("OPENAI_API_KEY"):
        return {"ok": True, "account": "API Key"}
    return {"ok": False, "account": ""}


def _ivyea_state() -> Dict[str, Any]:
    try:
        from app.services import ivyea_agent_service as svc
        st = svc.availability()
    except Exception:  # noqa: BLE001
        logger.debug("ivyea 状态探测失败（旁路）", exc_info=True)
        st = {}
    model = ((st.get("health") or {}).get("model") or {}) if isinstance(st.get("health"), dict) else {}
    # 和连接中心的判定一致：服务在、配了模型、密钥不缺，三样都要。
    ok = bool(st.get("available")) and bool(model.get("model")) and not str(model.get("key_status") or "").startswith("missing")
    return {"ok": ok, "up": bool(st.get("available")), "model": str(model.get("model") or "")}


def _claude_credentials() -> dict:
    """Mirror ClaudeProviderAuth.checkCredentials priority order.

    原在 agents/routers/providers；概览要用、路由又要用概览，绕成循环，挪到这里
    （2026-12-08 解耦整改，见 ADR-0062）。"""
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


def status(provider: str) -> Dict[str, Any]:
    """一家的状态。fix：install=去装 / login=去登录 / settings=去系统配置 / 空=不用管。"""
    name, desc = _META[provider]
    out: Dict[str, Any] = {"id": provider, "name": name, "desc": desc, "installed": False, "ready": False,
                           "version": "", "account": "", "model": "", "problem": "", "fix": "", "fix_link": ""}
    path = find(provider)
    if not path:
        if provider == "ivyea":
            return {**out, "problem": "本机没有 ivyea 命令", "fix": "settings", "fix_link": "/hub-settings#conn:ai"}
        return {**out, "problem": "没安装", "fix": "install"}
    out.update(installed=True, version=_version(path))
    if provider == "claude":
        c = _claude_credentials()
        if c["authenticated"]:
            out.update(ready=True, account="API Key" if c.get("method") == "api_key" else (c.get("email") or "Claude 账号"))
        else:
            expired = "expired" in str(c.get("error") or "")
            out.update(problem="登录已过期，重新登录一次" if expired else "装好了，还没登录", fix="login")
    elif provider == "codex":
        c = _codex_account()
        out.update(ready=c["ok"], account=c["account"], **({} if c["ok"] else {"problem": "装好了，还没登录", "fix": "login"}))
    elif provider == "hermes":
        from app.services.agent_registry import _read_hermes_models
        try:
            models = _read_hermes_models()
        except Exception:  # noqa: BLE001
            models = []
        out.update(ready=bool(models), model=models[0] if models else "", account="~/.hermes/config.yaml" if models else "",
                   **({} if models else {"problem": "还没选模型：在终端里运行 hermes model", "fix": "login"}))
    else:
        s = _ivyea_state()
        out.update(ready=s["ok"], model=s["model"], account="主脑" if s["ok"] else "",
                   **({} if s["ok"] else {"problem": "服务没起来" if not s["up"] else "主脑还没配",
                                          "fix": "settings", "fix_link": "/hub-settings#conn:ai"}))
    return out


def all_status() -> List[Dict[str, Any]]:
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=len(DRIVEN)) as pool:
        return list(pool.map(status, DRIVEN))


# ── MCP：各家自己配置文件里真有的那些，只读 ──────────────────────────────────

def _server(name: str, c: Dict[str, Any], scope: str, path: str = "") -> Dict[str, Any]:
    """env / headers 只给键名，值一律不出这台机器。"""
    url = _url(str(c.get("url") or c.get("serverUrl") or ""))
    args = [str(a) for a in c.get("args") or []]
    return {"name": name, "scope": scope, "workspacePath": path, "transport": str(c.get("type") or ("http" if url else "stdio")),
            "command": " ".join(_mask_args(str(c.get("command") or "").split(" "))), "args": _mask_args(args), "url": url,
            "envVars": sorted([*(c.get("env") or {}), *(c.get("headers") or {}), *(c.get("http_headers") or {})])}


HIDDEN = "…（已隐藏）"
_SECRET_WORD = r"(?:key|token|secret|passw(?:or)?d|pwd|auth|authorization|bearer|credential|cookie|pat)"
# 「--token=abc」「Authorization: Bearer abc」：同一个参数里，敏感词后面跟着值。
_SECRET_ARG = re.compile(r"(?i)" + _SECRET_WORD + r"[=: ]")
# 「--token abc」「-p abc」：敏感词是单独一个开关，值在下一个参数里。
_SECRET_FLAG = re.compile(r"(?i)^-{1,2}(?:[\w.]*[-_.])?" + _SECRET_WORD + r"s?$|^-p$")
# 不看长度也认得出的密钥前缀。
_SECRET_SHAPE = re.compile(r"^(?:sk-|sk_|ghp_|gho_|ghs_|github_pat_|xox[abprs]-|glpat-|AKIA|AIza|eyJ)")


def _secret_like(x: str) -> bool:
    return bool(_SECRET_SHAPE.match(x) or re.fullmatch(r"[A-Za-z0-9_\-.]{32,}", x))


def _url(u: str) -> str:
    """去掉查询串和 user:pass@，路径里长得像密钥的段也藏掉（有的服务把 key 放在路径里）。"""
    u = u.split("?", 1)[0].split("#", 1)[0]
    u = re.sub(r"(://)[^/@]*@", r"\1" + HIDDEN + "@", u, count=1)
    head, sep, path = u.partition("://")
    if sep:
        host, slash, rest = path.partition("/")
        if slash:
            u = head + sep + host + "/" + "/".join(HIDDEN if _secret_like(x) else x for x in rest.split("/"))
    return u


def _mask(arg: str) -> str:
    if "://" in arg:                                       # 先剥 URL 里的凭据，再看剩下的
        arg = _url(arg)
    if _SECRET_ARG.search(arg):
        return _SECRET_ARG.split(arg, 1)[0] + HIDDEN
    if _secret_like(arg):
        return HIDDEN
    return arg


def _mask_args(args: List[str]) -> List[str]:
    """逐个打码之外，敏感开关后面那个参数整个隐藏——不管多短、是不是 `-` 开头。

    宁可把「--token --verbose」里的 --verbose 也藏了，也不能让「--token -abc」的密钥露出来。
    """
    out: List[str] = []
    after_flag = False
    for a in args:
        out.append(HIDDEN if after_flag else _mask(a))
        after_flag = bool(_SECRET_FLAG.match(a))
    return out


def _toml(path: Path) -> Dict[str, Any]:
    try:
        import tomllib                                     # 3.11+
    except ModuleNotFoundError:
        try:
            import tomli as tomllib                        # type: ignore[no-redef]
        except ModuleNotFoundError:
            return {}
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _json(path: Path) -> Dict[str, Any]:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _yaml(path: Path) -> Dict[str, Any]:
    try:
        import yaml
        d = yaml.safe_load(path.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def mcp_servers(provider: str) -> Dict[str, Any]:
    home = Path.home()
    rows: List[Dict[str, Any]] = []
    where, add = "", ""
    if provider == "claude":
        d = _json(home / ".claude.json")
        where, add = "~/.claude.json", "claude mcp add <名字> -- <命令>"
        rows += [_server(n, c, "user") for n, c in (d.get("mcpServers") or {}).items() if isinstance(c, dict)]
        for path, p in (d.get("projects") or {}).items():
            rows += [_server(n, c, "local", path) for n, c in ((p or {}).get("mcpServers") or {}).items() if isinstance(c, dict)]
    elif provider == "codex":
        where, add = "~/.codex/config.toml", "codex mcp add <名字> -- <命令>"
        d = _toml(Path(os.environ.get("CODEX_HOME") or home / ".codex") / "config.toml")
        rows += [_server(n, c, "user") for n, c in (d.get("mcp_servers") or {}).items() if isinstance(c, dict)]
    elif provider == "hermes":
        where, add = "~/.hermes/config.yaml", "在 mcp_servers 一节里加"
        d = _yaml(home / ".hermes" / "config.yaml")
        rows += [_server(n, c, "user") for n, c in (d.get("mcp_servers") or {}).items() if isinstance(c, dict)]
    return {"servers": sorted(rows, key=lambda r: (r["scope"], r["workspacePath"], r["name"])), "where": where, "add": add}
