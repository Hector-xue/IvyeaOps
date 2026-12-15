"""Claude Code 的多账号适配器。

Claude Code 在 Linux / Windows 上把订阅登录存在两处（2.1.346 本机核实）：

* ``<配置目录>/.credentials.json`` —— 登录凭据。``claudeAiOauth.accountUuid`` 标明是哪个账号。
* 全局配置里的 ``oauthAccount`` —— 账号资料（邮箱、组织名）。没设 ``CLAUDE_CONFIG_DIR`` 时全局配置
  是 ``~/.claude.json``，设了就是 ``$CLAUDE_CONFIG_DIR/.claude.json``。

对话历史、记忆、项目都在配置目录的 ``projects/`` 下，和账号无关：切号只换上面两处，进度和记忆不动。
一份副本目录的结构和 ``CLAUDE_CONFIG_DIR`` 一样，所以官方命令行可以直接拿它登录、读额度。

macOS 上登录存在系统钥匙串里，不是文件 —— 这里不碰钥匙串，直接说做不了。
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from ...quota import proc
from ...quota.model import Snapshot
from ...quota.providers.claude import Claude as ClaudeQuota
from .. import vault
from ..model import Identity

CREDS = ".credentials.json"
GLOBAL = ".claude.json"


def live_dir() -> Path:
    base = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(base) if base else Path.home() / ".claude"


def live_global() -> Path:
    base = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(base) / GLOBAL if base else Path.home() / GLOBAL


def _uid_in(creds: Any) -> str:
    """凭据文件里标明账号的那个字段（只取它，不碰令牌）。"""
    oauth = creds.get("claudeAiOauth") if isinstance(creds, dict) else None
    return str((oauth or {}).get("accountUuid") or "").strip() if isinstance(oauth, dict) else ""


def _profile_in(cfg: Any) -> Dict[str, Any]:
    prof = cfg.get("oauthAccount") if isinstance(cfg, dict) else None
    return prof if isinstance(prof, dict) else {}


def _identity(creds_path: Path, cfg_path: Path) -> Optional[Identity]:
    uid = _uid_in(vault.read_json(creds_path))
    prof = _profile_in(vault.read_json(cfg_path))
    uid = uid or str(prof.get("accountUuid") or "").strip()
    if not uid or not creds_path.exists():
        return None
    # 资料里的账号和凭据对不上（比如资料还没刷新）就不拿它的邮箱，免得张冠李戴
    same = not prof.get("accountUuid") or prof.get("accountUuid") == uid
    return Identity(uid=uid, email=str(prof.get("emailAddress") or "") if same else "",
                    org=str(prof.get("organizationName") or "") if same else "")


def _set_profile(cfg_path: Path, profile: Dict[str, Any]) -> None:
    """改全局配置里的 oauthAccount，其余键原样保留（命令行一直在写这个文件，读-改-写要快）。"""
    cfg = vault.read_json(cfg_path)
    if cfg_path.exists() and not isinstance(cfg, dict):
        raise ValueError(f"{cfg_path.name} 不是完整的 JSON（可能正被写入）")
    cfg = cfg if isinstance(cfg, dict) else {}
    if profile:
        cfg["oauthAccount"] = profile
    else:
        cfg.pop("oauthAccount", None)
    vault.write_json(cfg_path, cfg)


#: 授权链接：https://…/oauth/authorize?…
_URL = re.compile(r"https://[^\s\"'<>]+/oauth/authorize\?[^\s\"'<>]+")
SETTINGS = "settings.json"
#: 钩子最长能跑多久（秒）：要盖住「睡到 5 小时额度重置再叫醒」，和 hook_script.MAX_SLEEP_S 对齐
HOOK_TIMEOUT_S = 6 * 3600


def _without_marker(groups: Any, marker: str) -> List[Any]:
    """StopFailure 下的钩子组里去掉命令带 marker 的那几条（空了的组一并去掉）。"""
    out = []
    for g in groups if isinstance(groups, list) else []:
        if not isinstance(g, dict):
            out.append(g)
            continue
        hooks = [h for h in g.get("hooks") or [] if not (isinstance(h, dict) and marker in str(h.get("command") or ""))]
        if hooks:
            out.append({**g, "hooks": hooks})
        elif not g.get("hooks"):
            out.append(g)
    return out


class ClaudeAccounts:
    id, label = "claude", "Claude Code"
    login_kind = "code"
    login_hint = ""

    def unsupported(self) -> str:
        if sys.platform == "darwin":
            return "macOS 上 Claude Code 把登录存在系统钥匙串里，这里不碰钥匙串，暂不支持切换账号"
        if (os.environ.get("ANTHROPIC_API_KEY") or "").strip():
            return "这台服务器给 Claude Code 配了 ANTHROPIC_API_KEY（按量计费），订阅账号切换不起作用"
        return ""

    def live_identity(self) -> Optional[Identity]:
        return _identity(live_dir() / CREDS, live_global())

    def slot_identity(self, slot: Path) -> Optional[Identity]:
        return _identity(slot / CREDS, slot / GLOBAL)

    def capture(self, slot: Path) -> None:
        vault.copy_json(live_dir() / CREDS, slot / CREDS)
        prof = _profile_in(vault.read_json(live_global()))
        _set_profile(slot / GLOBAL, prof)

    def install(self, slot: Path) -> None:
        if not (slot / CREDS).exists():
            raise ValueError("这个账号的登录副本不见了，重新登录一次")
        vault.copy_json(slot / CREDS, live_dir() / CREDS)
        _set_profile(live_global(), _profile_in(vault.read_json(slot / GLOBAL)))

    def transfer(self, src: Path, dst: Path) -> None:
        vault.copy_json(src / CREDS, dst / CREDS)
        _set_profile(dst / GLOBAL, _profile_in(vault.read_json(src / GLOBAL)))

    def login_argv(self, binary: str) -> List[str]:
        return [binary, "auth", "login", "--claudeai"]

    def parse_login(self, output: str) -> Optional[Dict[str, str]]:
        m = _URL.search(output)
        return {"url": m.group(0)} if m else None

    def slot_env(self, slot: Path) -> Dict[str, str]:
        env = {"CLAUDE_CONFIG_DIR": str(slot)}
        if sys.platform != "win32":
            env["BROWSER"] = "true"        # 服务器上别试着开浏览器，链接交给网页
        return env

    async def quota(self, binary: str, slot: Optional[Path]) -> Snapshot:
        return await ClaudeQuota().fetch(binary, config_dir=str(slot) if slot else None)

    async def verify_live(self, binary: str) -> str:
        r = await proc.run(binary, ["auth", "status"], timeout=15)
        if r.timed_out:
            return "Claude Code 没在 15 秒内回答登录状态"
        data = proc.json_in(r.out)
        if isinstance(data, dict) and data.get("loggedIn") is True:
            return ""
        return "Claude Code 说没登录：" + (r.text[:200] or "没有输出")

    # ── 终端会话撞上限：StopFailure 钩子（async + asyncRewake，退出码 2 叫醒会话；2.1.347 本机实测）──

    def _settings(self) -> Path:
        return live_dir() / SETTINGS

    def _read_settings(self) -> Dict[str, Any]:
        path = self._settings()
        data = vault.read_json(path)
        if path.exists() and not isinstance(data, dict):
            raise ValueError(f"{path} 不是完整的 JSON，先修好它再打开这个开关")
        return data if isinstance(data, dict) else {}

    def hook_state(self, marker: str) -> Optional[bool]:
        if self.unsupported():
            return None
        try:
            hooks = self._read_settings().get("hooks") or {}
        except ValueError:
            return False
        groups = hooks.get("StopFailure") if isinstance(hooks, dict) else None
        return any(isinstance(g, dict) and any(marker in str((h or {}).get("command") or "") for h in g.get("hooks") or [])
                   for g in groups or [])

    def hook_install(self, command: str, marker: str) -> None:
        data = self._read_settings()
        hooks = data.get("hooks") if isinstance(data.get("hooks"), dict) else {}
        groups = _without_marker(hooks.get("StopFailure"), marker)
        groups.append({"matcher": "rate_limit", "hooks": [{
            "type": "command", "command": command, "async": True, "asyncRewake": True,
            "timeout": HOOK_TIMEOUT_S}]})
        data["hooks"] = {**hooks, "StopFailure": groups}
        vault.write_json(self._settings(), data)

    def hook_remove(self, marker: str) -> None:
        data = self._read_settings()
        hooks = data.get("hooks")
        if not isinstance(hooks, dict) or "StopFailure" not in hooks:
            return
        groups = _without_marker(hooks.get("StopFailure"), marker)
        if groups:
            hooks["StopFailure"] = groups
        else:
            hooks.pop("StopFailure", None)
        if not hooks:
            data.pop("hooks", None)
        vault.write_json(self._settings(), data)
