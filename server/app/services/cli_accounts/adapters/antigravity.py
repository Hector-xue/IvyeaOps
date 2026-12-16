"""Antigravity（agy）的多账号适配器。

agy 1.5.x（2026-12-15 本机核实）在 Linux 上先试系统钥匙串，没有就退回文件（日志里那句
「Failed to load stored token from keyring, falling back to file」）。文件是
``$HOME/.gemini/antigravity-cli/antigravity-oauth-token``：``{token{access_token, refresh_token, expiry…},
auth_method, id_token_email}``。认账号只看 ``id_token_email``（文件里没有别的稳定标识），不碰令牌。

对话、记忆、项目都在同一个目录的别处（conversations/ brain/ …），切号只换这一个文件，进度不动。
副本目录按 HOME 的样子放（``<副本>/.gemini/antigravity-cli/…``），命令行设 ``HOME=<副本>`` 就能直接
拿它登录、读额度 —— 在临时 HOME 里 ``agy login --no-browser`` 打印 Google 授权链接、等贴回授权码，
真实 HOME 里的登录文件完全不碰（校验和前后一致）。

做不了的情况：macOS / Windows 上登录存在系统钥匙串 / 凭据管理器里，不是文件；Linux 桌面上有
钥匙串服务时也一样。这里不碰钥匙串，直接说做不了。副本操作时把 DBUS 会话地址置空，保证它只走文件，
不会把新号写进系统钥匙串、顶掉当前账号。
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional

from ...quota import proc
from ...quota.model import Snapshot
from ...quota.providers.antigravity import Antigravity as AntigravityQuota
from .. import vault
from ..model import Identity

TOKEN = Path(".gemini") / "antigravity-cli" / "antigravity-oauth-token"
#: 授权链接：https://accounts.google.com/o/oauth2/auth?…
_URL = re.compile(r"https://accounts\.google\.com/o/oauth2/[^\s\"'<>]*auth\?[^\s\"'<>]+")


def live_file() -> Path:
    return Path.home() / TOKEN


def _identity(path: Path) -> Optional[Identity]:
    d = vault.read_json(path)
    if not isinstance(d, dict):
        return None
    tok = d.get("token") if isinstance(d.get("token"), dict) else {}
    email = str(d.get("id_token_email") or "").strip()
    if not email or not (tok.get("refresh_token") or tok.get("access_token")):
        return None
    return Identity(uid=email.lower(), email=email, org=str(d.get("auth_method") or ""))


class AntigravityAccounts:
    id, label = "antigravity", "Antigravity"
    login_kind = "code"
    login_hint = "用 Google 账号登录后，浏览器会跳到一个显示授权码的页面（或地址栏里带 code=），把授权码或整条地址贴回来。"

    def unsupported(self) -> str:
        if sys.platform in ("darwin", "win32"):
            return "这个系统上 Antigravity 把登录存在系统钥匙串里，不是文件，这里不碰钥匙串，暂不支持切换账号"
        if os.environ.get("DBUS_SESSION_BUS_ADDRESS") and not live_file().exists():
            return "这台机器的 Antigravity 登录可能存在桌面钥匙串里（没找到登录文件），这里不碰钥匙串，暂不支持切换账号"
        return ""

    def live_identity(self) -> Optional[Identity]:
        return _identity(live_file())

    def slot_identity(self, slot: Path) -> Optional[Identity]:
        return _identity(slot / TOKEN)

    def capture(self, slot: Path) -> None:
        vault.copy_json(live_file(), slot / TOKEN)

    def install(self, slot: Path) -> None:
        if not (slot / TOKEN).exists():
            raise ValueError("这个账号的登录副本不见了，重新登录一次")
        vault.copy_json(slot / TOKEN, live_file())

    def transfer(self, src: Path, dst: Path) -> None:
        vault.copy_json(src / TOKEN, dst / TOKEN)

    def login_argv(self, binary: str) -> List[str]:
        return [binary, "login", "--no-browser"]

    def parse_login(self, output: str) -> Optional[Dict[str, str]]:
        m = _URL.search(output)
        return {"url": m.group(0)} if m else None

    def slot_env(self, slot: Path) -> Dict[str, str]:
        # HOME 指到副本：它的整套状态目录都在 $HOME/.gemini 下。DBUS 置空：只走文件，不碰系统钥匙串。
        env = {"HOME": str(slot), "DBUS_SESSION_BUS_ADDRESS": "disabled:"}
        if sys.platform != "win32":
            env["BROWSER"] = "true"
        return env

    async def quota(self, binary: str, slot: Optional[Path]) -> Snapshot:
        return await AntigravityQuota().fetch(binary, env=self.slot_env(slot) if slot else None)

    async def verify_live(self, binary: str) -> str:
        r = await proc.run(binary, ["login", "--status"], timeout=20)
        if r.timed_out:
            return "Antigravity 没在 20 秒内回答登录状态"
        low = r.text.lower()
        if "signed in as" in low and "not signed in" not in low:
            return ""
        return "Antigravity 说没登录：" + (r.text[-200:] or "没有输出")

    # 终端里的 agy 没有「撞上限时叫醒会话」的钩子：这一项做不了
    def hook_state(self, marker: str) -> Optional[bool]:
        return None

    def hook_install(self, command: str, marker: str) -> None:
        raise ValueError("Antigravity 不支持撞上限时叫醒终端会话")

    def hook_remove(self, marker: str) -> None:
        return None
