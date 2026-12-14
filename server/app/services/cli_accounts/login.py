"""网页上登录新账号：在一个临时配置目录里起官方的 login 子命令。

Claude Code 2.1.346 本机核实过的行为（管道、非终端也一样）::

    Opening browser to sign in…
    If the browser didn't open, visit:
    https://claude.ai/oauth/authorize?...
    Paste code here if prompted >

贴对了验证码：退出码 0，临时目录里出现登录文件。贴错了：退出码 1，原因写在输出里
（「That code wasn't accepted…」），进程已经退出，要重新拿一次链接。

登录在**单独的临时目录**里做，当前生效的账号完全不碰 —— 先退出再登录的话，新版 Claude Code
会把要离开的那个账号的登录作废。
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import secrets
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from app.core.errors import ServiceError
from app.core.proc import child_env, no_window_kwargs

from . import vault
from .adapters.base import AccountAdapter

logger = logging.getLogger("ivyea.services.cli_accounts")

URL_WAIT_S = 30
CODE_WAIT_S = 60
EXPIRE_S = 15 * 60
#: 授权链接：https://…/oauth/authorize?…
_URL = re.compile(r"https://[^\s\"'<>]+/oauth/authorize\?[^\s\"'<>]+")


@dataclass
class Pending:
    token: str
    provider: str
    dir: Path
    proc: asyncio.subprocess.Process
    url: str = ""
    started: float = field(default_factory=time.time)
    out: List[str] = field(default_factory=list)
    reader: Optional[asyncio.Task] = None

    def text(self) -> str:
        return "".join(self.out)


_pending: Dict[str, Pending] = {}


def _clean_output(text: str) -> str:
    """去掉终端控制符，只留最后几行给人看（链接里的一次性参数不往外带）。"""
    text = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\a]*\a", "", text).replace("\r", "\n")
    lines = [ln.strip() for ln in text.splitlines() if ln.strip() and "oauth/authorize" not in ln]
    return " ".join(lines[-3:])[:300]


async def _drain(p: Pending) -> None:
    assert p.proc.stdout
    while chunk := await p.proc.stdout.read(1024):
        if sum(map(len, p.out)) < 32_000:
            p.out.append(chunk.decode("utf-8", "replace"))


async def _stop(p: Pending) -> None:
    """杀掉登录进程并等它真正退出（不留僵尸、不留没关的管道）。"""
    if p.proc.returncode is None:
        with contextlib.suppress(ProcessLookupError, OSError):
            p.proc.kill()
    with contextlib.suppress(asyncio.TimeoutError, ProcessLookupError):
        await asyncio.wait_for(p.proc.wait(), 3)
    if p.reader:
        p.reader.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await p.reader


async def _drop(token: str) -> None:
    p = _pending.pop(token, None)
    if p:
        await _stop(p)
        vault.remove_tree(p.dir)


def provider_of(token: str) -> Optional[str]:
    p = _pending.get(token)
    return p.provider if p else None


def open_count() -> int:
    return len(_pending)


async def sweep() -> None:
    """清掉超时没贴验证码的登录。"""
    for token, p in list(_pending.items()):
        if time.time() - p.started > EXPIRE_S:
            await _drop(token)


async def start(adapter: AccountAdapter, binary: str) -> Dict[str, str]:
    from app.services.agent_backends import locate
    await sweep()
    token = secrets.token_urlsafe(9)
    d = vault.login_dir(adapter.id, token)
    env = child_env(extra={"PATH": locate.path_env(binary), "NO_COLOR": "1", "TERM": "dumb", **adapter.slot_env(d)})
    kw = dict(no_window_kwargs())
    if sys.platform != "win32":
        kw["start_new_session"] = True
    proc = await asyncio.create_subprocess_exec(
        *adapter.login_argv(binary), cwd=str(d), env=env, stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, **kw)
    p = Pending(token=token, provider=adapter.id, dir=d, proc=proc)
    p.reader = asyncio.create_task(_drain(p))
    _pending[token] = p
    deadline = time.time() + URL_WAIT_S
    while time.time() < deadline:
        m = _URL.search(p.text())
        if m:
            p.url = m.group(0)
            return {"login_id": token, "url": p.url}
        if proc.returncode is not None:
            break
        await asyncio.sleep(0.2)
    detail = _clean_output(p.text())
    await _drop(token)
    raise ServiceError(502, "没拿到登录链接" + (f"：{detail}" if detail else "（命令行没有输出）"))


async def submit(token: str, code: str) -> Path:
    """喂验证码，等登录完成。成功回临时目录（调用方把它收进账号库后负责删）。"""
    p = _pending.get(token)
    if p is None:
        raise ServiceError(410, "这次登录已经过期或结束了，重新获取登录链接")
    code = (code or "").strip()
    if not code:
        raise ServiceError(400, "验证码是空的")
    if p.proc.returncode is not None:
        detail = _clean_output(p.text())
        await _drop(token)
        raise ServiceError(410, "登录进程已经退出" + (f"：{detail}" if detail else "") + "。重新获取登录链接")
    assert p.proc.stdin
    try:
        p.proc.stdin.write((code + "\n").encode("utf-8"))
        await p.proc.stdin.drain()
    except (BrokenPipeError, ConnectionResetError):
        pass
    try:
        rc = await asyncio.wait_for(p.proc.wait(), CODE_WAIT_S)
    except asyncio.TimeoutError:
        await _drop(token)
        raise ServiceError(504, f"贴了验证码 {CODE_WAIT_S} 秒还没登录完成，重新获取登录链接再试") from None
    if p.reader:
        with contextlib.suppress(asyncio.TimeoutError, asyncio.CancelledError):
            await asyncio.wait_for(p.reader, 2)
    _pending.pop(token, None)
    if rc != 0:
        detail = _clean_output(p.text())
        vault.remove_tree(p.dir)
        raise ServiceError(400, "登录没成功" + (f"：{detail}" if detail else f"（退出码 {rc}）")
                           + "。验证码只能用一次，重新获取登录链接")
    return p.dir


async def cancel(token: str) -> None:
    await _drop(token)
