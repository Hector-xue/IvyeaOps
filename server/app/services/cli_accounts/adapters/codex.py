"""Codex 的多账号适配器。

Codex（0.177 本机核实）把 ChatGPT 登录整个放在 ``$CODEX_HOME/auth.json``（默认 ``~/.codex``）：
``auth_mode=chatgpt``、``tokens{id_token, access_token, refresh_token, account_id}``。认账号看
id_token 里的用户 id + 工作区 id（同一个 Team 工作区的不同成员共用 account_id，只看它会认错人）。

对话记录、记忆、配置都在 CODEX_HOME 的别处，切号只换 auth.json，进度不动。副本目录的结构和
CODEX_HOME 一样，命令行可以直接拿它登录、读额度。

注意：``codex login`` 一启动就删掉所在 CODEX_HOME 里现有的登录 —— 所以只在临时目录里登录。
配了 ``cli_auth_credentials_store = "keyring"`` 的登录在系统钥匙串里，这里不碰，直接说做不了。
"""
from __future__ import annotations

import base64
import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from ...quota import proc
from ...quota.model import Snapshot
from ...quota.providers.codex import Codex as CodexQuota
from .. import vault
from ..model import Identity

AUTH = "auth.json"
_CLAIMS = "https://api.openai.com/auth"
#: 设备码登录页和一次性码（形如 3H8O-7X9YU）
_DEVICE_URL = re.compile(r"https://[^\s\"'<>]+/codex/device\b[^\s\"'<>]*")
_DEVICE_CODE = re.compile(r"\b([A-Z0-9]{4}-[A-Z0-9]{4,6})\b")


def live_dir() -> Path:
    base = os.environ.get("CODEX_HOME")
    return Path(base) if base else Path.home() / ".codex"


def _claims(id_token: Any) -> Dict[str, Any]:
    """只解 JWT 的载荷（不校验签名：这里只用来认是哪个账号，不拿它做鉴权）。"""
    try:
        part = str(id_token).split(".")[1]
        part += "=" * (-len(part) % 4)
        data = json.loads(base64.urlsafe_b64decode(part))
    except (IndexError, ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def _identity(path: Path) -> Optional[Identity]:
    d = vault.read_json(path)
    if not isinstance(d, dict):
        return None
    tokens = d.get("tokens") if isinstance(d.get("tokens"), dict) else {}
    if not tokens.get("refresh_token") and not tokens.get("access_token"):
        return None                                  # API Key 登录 / 没登录：不是订阅账号
    claims = _claims(tokens.get("id_token"))
    auth = claims.get(_CLAIMS) if isinstance(claims.get(_CLAIMS), dict) else {}
    workspace = str(tokens.get("account_id") or auth.get("chatgpt_account_id") or "").strip()
    user = str(auth.get("chatgpt_user_id") or auth.get("user_id") or claims.get("sub") or "").strip()
    uid = ":".join(x for x in (user, workspace) if x)
    if not uid:
        return None
    return Identity(uid=uid, email=str(claims.get("email") or ""), org=str(auth.get("chatgpt_plan_type") or ""))


class CodexAccounts:
    id, label = "codex", "Codex"
    login_kind = "device"
    login_hint = "登录页说不支持设备码登录的话，先到 ChatGPT 的「设置 → 安全」里打开 Codex 的设备码授权。"

    def unsupported(self) -> str:
        if (os.environ.get("OPENAI_API_KEY") or os.environ.get("CODEX_API_KEY") or "").strip():
            return "这台服务器给 Codex 配了 API Key（按量计费），订阅账号切换不起作用"
        try:
            cfg = (live_dir() / "config.toml").read_text(encoding="utf-8")
        except OSError:
            cfg = ""
        if re.search(r'^\s*cli_auth_credentials_store\s*=\s*"keyring"', cfg, re.M):
            return "Codex 配置成把登录存在系统钥匙串里（cli_auth_credentials_store = \"keyring\"），这里不碰钥匙串"
        return ""

    def live_identity(self) -> Optional[Identity]:
        return _identity(live_dir() / AUTH)

    def slot_identity(self, slot: Path) -> Optional[Identity]:
        return _identity(slot / AUTH)

    def capture(self, slot: Path) -> None:
        vault.copy_json(live_dir() / AUTH, slot / AUTH)

    def install(self, slot: Path) -> None:
        if not (slot / AUTH).exists():
            raise ValueError("这个账号的登录副本不见了，重新登录一次")
        live_dir().mkdir(parents=True, exist_ok=True)
        vault.copy_json(slot / AUTH, live_dir() / AUTH)

    def transfer(self, src: Path, dst: Path) -> None:
        vault.copy_json(src / AUTH, dst / AUTH)

    def login_argv(self, binary: str) -> List[str]:
        return [binary, "login", "--device-auth"]

    def parse_login(self, output: str) -> Optional[Dict[str, str]]:
        url = _DEVICE_URL.search(output)
        if not url:
            return None
        code = _DEVICE_CODE.search(output[url.end():])
        if not code:
            return None
        return {"url": url.group(0), "user_code": code.group(1)}

    def slot_env(self, slot: Path) -> Dict[str, str]:
        return {"CODEX_HOME": str(slot)}

    async def quota(self, binary: str, slot: Optional[Path]) -> Snapshot:
        return await CodexQuota().fetch(binary, codex_home=str(slot) if slot else None)

    async def verify_live(self, binary: str) -> str:
        r = await proc.run(binary, ["login", "status"], timeout=20)
        if r.timed_out:
            return "Codex 没在 20 秒内回答登录状态"
        if "logged in" in r.text.lower() and "not logged in" not in r.text.lower():
            return ""
        return "Codex 说没登录：" + (r.text[:200] or "没有输出")

    # 终端里的 Codex 没有「撞上限时叫醒会话」的钩子：这一项做不了
    def hook_state(self, marker: str) -> Optional[bool]:
        return None

    def hook_install(self, command: str, marker: str) -> None:
        raise ValueError("Codex 不支持撞上限时叫醒终端会话")

    def hook_remove(self, marker: str) -> None:
        return None
