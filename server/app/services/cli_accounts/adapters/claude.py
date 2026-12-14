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


class ClaudeAccounts:
    id, label = "claude", "Claude Code"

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
