"""起官方命令行：一次性命令、JSON-RPC 会话。超时整组杀掉，不留僵尸。

* cwd 用一个空的沙箱目录：免得命令行读到某个仓库里的项目配置（CLAUDE.md、.codex 之类）。
* 环境变量走 core.proc.child_env：IvyeaOps 自己的凭据不往下传（各家登录状态在它们自己的配置目录里，不靠环境变量）。
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import signal
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from app.core.proc import child_env, no_window_kwargs


@dataclass
class Result:
    code: Optional[int]
    out: str
    err: str
    timed_out: bool = False

    @property
    def text(self) -> str:
        return (self.out + "\n" + self.err).strip()


class RpcTimeout(Exception):
    def __init__(self, waiting_for: Any, got: Dict[Any, dict], stderr: str = ""):
        super().__init__(f"等 {waiting_for} 超时")
        self.got, self.stderr = got, stderr


def sandbox() -> Path:
    from app.core.config import settings
    d = Path(settings.data_dir) / "quota" / "sandbox"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _env(binary: str, extra: Optional[Dict[str, str]] = None) -> dict:
    from app.services.agent_backends import locate
    return child_env(extra={"PATH": locate.path_env(binary), "NO_COLOR": "1", "TERM": "dumb", **(extra or {})})


def _spawn_kw() -> dict:
    kw = dict(no_window_kwargs())
    if sys.platform != "win32":
        kw["start_new_session"] = True      # 自成一组：超时时连它起的子进程一起杀
    return kw


def _kill(p: asyncio.subprocess.Process) -> None:
    if p.returncode is not None:
        return
    try:
        if sys.platform != "win32":
            os.killpg(p.pid, signal.SIGKILL)
        else:
            p.kill()
    except (ProcessLookupError, PermissionError, OSError):
        pass


async def run(binary: str, args: Sequence[str], *, timeout: float,
              env: Optional[Dict[str, str]] = None) -> Result:
    """env：额外注入的变量（比如多账号读非当前账号时的 CLAUDE_CONFIG_DIR）。"""
    p = await asyncio.create_subprocess_exec(
        binary, *args, cwd=str(sandbox()), env=_env(binary, env),
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        **_spawn_kw())
    try:
        out, err = await asyncio.wait_for(p.communicate(), timeout)
        return Result(p.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace"))
    except asyncio.TimeoutError:
        _kill(p)
        try:
            await asyncio.wait_for(p.wait(), 3)
        except asyncio.TimeoutError:
            pass
        return Result(None, "", "", timed_out=True)


async def rpc(binary: str, args: Sequence[str], steps: List[dict], *, timeout: float,
              stop_on_error: bool = True, soft: Optional[Dict[Any, float]] = None,
              env: Optional[Dict[str, str]] = None) -> Dict[Any, dict]:
    """按顺序发 JSON-RPC：带 id 的请求等到同 id 的回答再发下一条；不带 id 的通知发了就走。

    回 {id: 回答}。某一条回了 error 且 stop_on_error 时提前收尾（后面的请求没意义了）。
    整体超时抛 RpcTimeout（带上已经拿到的回答，适配器可以据此判断卡在哪一步）。
    soft：{id: 秒} —— 这几步最多等这么久，不回就当没回、接着发下一条
    （grok 没登录时 authenticate 永远不回，但后面的 billing 会明确回「Authentication required」）。
    """
    p = await asyncio.create_subprocess_exec(
        binary, *args, cwd=str(sandbox()), env=_env(binary, env),
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        limit=4 * 1024 * 1024, **_spawn_kw())
    got: Dict[Any, dict] = {}
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    err_chunks: List[bytes] = []

    async def drain_err() -> None:
        assert p.stderr
        while chunk := await p.stderr.read(4096):
            if sum(map(len, err_chunks)) < 16_000:
                err_chunks.append(chunk)

    err_task = asyncio.create_task(drain_err())
    try:
        assert p.stdin and p.stdout
        for msg in steps:
            p.stdin.write((json.dumps(msg) + "\n").encode())
            await p.stdin.drain()
            want = msg.get("id")
            if want is None:
                continue
            soft_until = loop.time() + (soft or {}).get(want, 0) if want in (soft or {}) else None
            while want not in got:
                if soft_until is not None and loop.time() >= soft_until:
                    break
                left = min(deadline, soft_until or deadline) - loop.time()
                if left <= 0 and soft_until is None:
                    raise RpcTimeout(msg.get("method"), got, b"".join(err_chunks).decode("utf-8", "replace"))
                try:
                    line = await asyncio.wait_for(p.stdout.readline(), max(left, 0.01))
                except asyncio.TimeoutError:
                    if soft_until is not None:
                        break
                    raise RpcTimeout(msg.get("method"), got, b"".join(err_chunks).decode("utf-8", "replace")) from None
                if not line:
                    raise RpcTimeout(msg.get("method"), got, b"".join(err_chunks).decode("utf-8", "replace"))
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue                    # 日志行之类，跳过
                if isinstance(obj, dict) and "id" in obj and ("result" in obj or "error" in obj):
                    got[obj["id"]] = obj
            if want in got and stop_on_error and "error" in got[want]:
                break
        return got
    finally:
        if p.stdin and not p.stdin.is_closing():
            with contextlib.suppress(Exception):   # 管道已断：进程自己先退了，正常
                p.stdin.close()
        try:
            await asyncio.wait_for(p.wait(), 2)
        except asyncio.TimeoutError:
            _kill(p)
        err_task.cancel()


def json_in(text: str) -> Any:
    """输出里第一个完整的 JSON 对象（前后可能夹着日志）。"""
    s = text.strip()
    try:
        return json.loads(s)
    except ValueError:
        pass
    start = s.find("{")
    while start >= 0:
        depth = 0
        for i in range(start, len(s)):
            if s[i] == "{":
                depth += 1
            elif s[i] == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(s[start:i + 1])
                    except ValueError:
                        break
        start = s.find("{", start + 1)
    return None


AUTH_HINTS = ("not signed in", "please sign in", "not authenticated", "unauthenticated",
              "authentication required", "not logged in", "please run /login", "auth login")


def looks_logged_out(text: str) -> bool:
    low = (text or "").lower()
    return any(h in low for h in AUTH_HINTS)
