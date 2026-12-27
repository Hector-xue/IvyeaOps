"""命令行 Agent 的公共部分：起进程、逐行读输出、超时、取消、并发上限、环境清洗。

各家适配器只负责「拼参数」和「把一行输出翻译成文字/事件」，进程的生老病死全在这里，
这样四家不会各自漏掉一种死法（超时不杀、取消不杀、孙进程不杀、stderr 读满了卡死）。

几个非显然的点
--------------
- **杀整棵进程树**：claude/codex 是 node 脚本，自己还会起 MCP 子进程。只杀父进程，孙进程
  会变孤儿继续烧额度。POSIX 用新会话 + killpg，Windows 用 ``taskkill /T``。
- **stderr 单独排空**：不读的话管道缓冲区满了子进程会卡在写 stderr 上，看起来像「Agent 不回话」。
- **行长上限调到 32MB**：stream-json 里一条工具结果就可能几 MB，asyncio 默认 64KB 会直接抛
  ``LimitOverrunError``。
- **并发上限按事件循环分**：asyncio.Semaphore 绑定事件循环，而 ops 里有在线程里
  ``asyncio.run(...)`` 的调用方（起会话标题），共用一个信号量会抛「bound to a different loop」。
- **环境变量默认剥凭据**（core.proc.child_env），每家只放行自己要的那几个。
"""
from __future__ import annotations

import asyncio
import collections
import logging
import os
import signal
import subprocess
import sys
import time
import weakref
from pathlib import Path
from typing import AsyncIterator, Iterable, Optional

from app.core.proc import child_env, no_window_kwargs

from .locate import path_env
from .protocol import AgentError

logger = logging.getLogger("ivyea.services.agent_backends.cli_stream")

_LINE_LIMIT = 32 * 1024 * 1024
_STDERR_KEEP = 4000
#: 同一家 Agent 同时最多几个子进程。一个 claude 进程常驻 200MB+，报告批量重跑时不设上限会把小机器吃满。
_DEFAULT_CONCURRENCY = 3

_LIMITERS: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, asyncio.Semaphore]]" = (
    weakref.WeakKeyDictionary())


def _concurrency() -> int:
    try:
        from app.core import hub_settings
        n = int(hub_settings.get("agent_cli_concurrency") or _DEFAULT_CONCURRENCY)
    except (TypeError, ValueError):
        n = _DEFAULT_CONCURRENCY
    except Exception:  # noqa: BLE001
        logger.debug("读并发上限失败（旁路）", exc_info=True)
        n = _DEFAULT_CONCURRENCY
    return max(1, min(n, 16))


def _limiter(agent_id: str) -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    per_loop = _LIMITERS.setdefault(loop, {})
    sem = per_loop.get(agent_id)
    if sem is None:
        sem = per_loop[agent_id] = asyncio.Semaphore(_concurrency())
    return sem


def build_env(binary: str, *, allow: Iterable[str] = (), extra: Optional[dict] = None) -> dict:
    """子进程环境：剥掉凭据（只放行 ``allow``）、补 PATH、补 HOME。"""
    env = child_env(allow=allow, extra=extra or {})
    env["PATH"] = path_env(binary, env)
    env.setdefault("HOME", str(Path.home()))
    env.setdefault("PYTHONUNBUFFERED", "1")
    # 非交互：别让任何一家弹分页器 / 彩色转义 / 更新提示
    env.setdefault("NO_COLOR", "1")
    env.setdefault("CI", "1")
    return env


async def _wait_io(awaitable, *, timeout):
    """进程 I/O 就绪与请求取消同一轮发生时，仍将取消交给调用方。"""
    if sys.version_info >= (3, 12):
        return await asyncio.wait_for(awaitable, timeout=timeout)
    # 旧版 wait_for 在等待对象刚完成时可能把外层取消转换成正常返回。
    task = asyncio.ensure_future(awaitable)
    try:
        if timeout <= 0 and not task.done():
            raise asyncio.TimeoutError
        done, _ = await asyncio.wait((task,), timeout=max(0, timeout))
        if not done:
            raise asyncio.TimeoutError
        return task.result()
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        elif not task.cancelled():
            task.exception()  # 同轮异常也要回收，不能覆盖外层的取消。


def _kill_tree(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is not None:
        return
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True,
                           timeout=15, **no_window_kwargs())
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError, subprocess.SubprocessError):
        try:
            proc.kill()
        except ProcessLookupError:
            pass


class CliRun:
    """一次命令行调用。``async for line in run.lines(): ...``，结束后看 ``returncode`` / ``stderr``。"""

    def __init__(self, agent_id: str, label: str, argv: list[str], *, env: dict,
                 cwd: Optional[str] = None, stdin_data: Optional[bytes] = None,
                 timeout: float = 300.0, keep_stdin: bool = False) -> None:
        self.agent_id = agent_id
        self.label = label
        self.argv = argv
        self.env = env
        self.cwd = cwd
        self.stdin_data = stdin_data
        self.timeout = timeout
        #: True = 写完 stdin_data 不关 stdin，之后还能 send()（控制协议、跑着时插话）。
        #: 调用方负责在合适的时候 close_stdin()，否则进程会一直等输入，直到超时。
        self.keep_stdin = keep_stdin
        self._proc: Optional[asyncio.subprocess.Process] = None
        self.returncode: Optional[int] = None
        self._stderr: collections.deque[str] = collections.deque()
        self._stderr_len = 0

    @property
    def stderr(self) -> str:
        return "".join(self._stderr)[-_STDERR_KEEP:]

    def _keep_stderr(self, text: str) -> None:
        self._stderr.append(text)
        self._stderr_len += len(text)
        while self._stderr_len > _STDERR_KEEP * 2 and len(self._stderr) > 1:
            self._stderr_len -= len(self._stderr.popleft())

    async def _drain_stderr(self, stream: asyncio.StreamReader) -> None:
        while True:
            chunk = await stream.read(65536)
            if not chunk:
                return
            self._keep_stderr(chunk.decode("utf-8", errors="replace"))

    def stdin_open(self) -> bool:
        p = self._proc
        return bool(p and p.stdin is not None and not p.stdin.is_closing() and p.returncode is None)

    async def send(self, data: bytes) -> bool:
        """往还开着的 stdin 写一段。进程没起来 / stdin 已关 / 写失败都回 False（不抛）。"""
        if not self.stdin_open():
            return False
        try:
            self._proc.stdin.write(data)  # type: ignore[union-attr]
            await self._proc.stdin.drain()  # type: ignore[union-attr]
            return True
        except (BrokenPipeError, ConnectionResetError, RuntimeError):
            return False

    def close_stdin(self) -> None:
        if self.stdin_open():
            try:
                self._proc.stdin.close()  # type: ignore[union-attr]
            except (BrokenPipeError, ConnectionResetError, RuntimeError):
                pass

    async def lines(self) -> AsyncIterator[str]:
        async with _limiter(self.agent_id):
            try:
                proc = await asyncio.create_subprocess_exec(
                    *self.argv,
                    stdin=asyncio.subprocess.PIPE if self.stdin_data is not None else asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    cwd=self.cwd,
                    env=self.env,
                    limit=_LINE_LIMIT,
                    start_new_session=sys.platform != "win32",
                    **no_window_kwargs(),
                )
            except FileNotFoundError as exc:
                raise AgentError(self.agent_id, f"{self.label} 没装好：找不到 {self.argv[0]}", kind="unavailable") from exc
            except OSError as exc:
                raise AgentError(self.agent_id, f"{self.label} 启动失败：{exc}", kind="unavailable") from exc
            self._proc = proc
            stderr_task = asyncio.create_task(self._drain_stderr(proc.stderr))  # type: ignore[arg-type]
            deadline = time.monotonic() + self.timeout
            try:
                if self.stdin_data is not None and proc.stdin is not None:
                    try:
                        proc.stdin.write(self.stdin_data)
                        try:
                            await _wait_io(proc.stdin.drain(), timeout=deadline - time.monotonic())
                        except asyncio.TimeoutError:
                            raise AgentError(self.agent_id, f"{self.label} 写入输入超时，已停止，请核对任务记录",
                                             kind="timeout") from None
                    finally:
                        if not self.keep_stdin:
                            proc.stdin.close()
                assert proc.stdout is not None
                while True:
                    left = deadline - time.monotonic()
                    if left <= 0:
                        raise AgentError(self.agent_id, f"{self.label} 超过 {self.timeout:g} 秒没干完，已停止",
                                         kind="timeout")
                    try:
                        raw = await _wait_io(proc.stdout.readline(), timeout=left)
                    except asyncio.TimeoutError:
                        raise AgentError(self.agent_id, f"{self.label} 超过 {self.timeout:g} 秒没干完，已停止",
                                         kind="timeout") from None
                    if not raw:
                        break
                    yield raw.decode("utf-8", errors="replace").rstrip("\r\n")
                self.returncode = await _wait_io(proc.wait(), timeout=max(0.0, deadline - time.monotonic()))
            except asyncio.TimeoutError:
                raise AgentError(self.agent_id, f"{self.label} 输出完了但进程不退出，已停止", kind="timeout") from None
            finally:
                if proc.returncode is None:
                    _kill_tree(proc)
                    try:
                        await asyncio.wait_for(proc.wait(), timeout=10)
                    except asyncio.TimeoutError:
                        logger.warning("%s 进程 %s 杀不掉", self.label, proc.pid)
                try:
                    await asyncio.wait_for(stderr_task, timeout=3)
                except (asyncio.TimeoutError, asyncio.CancelledError):
                    stderr_task.cancel()
                self.returncode = proc.returncode


#: 写配置这类一次性命令（mcp add / config set）的超时
CONFIG_TIMEOUT = 60.0


def run_sync(agent_id: str, label: str, binary: str, args: list[str], *, allow: Iterable[str] = (),
             timeout: float = CONFIG_TIMEOUT) -> subprocess.CompletedProcess:
    """同步跑一次这家的命令行（写配置、列配置用）。找不到 / 起不来抛 AgentError，退出码不检查。"""
    if not binary:
        raise AgentError(agent_id, f"本机没装 {label}", kind="unavailable")
    try:
        return subprocess.run([binary, *args], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout, stdin=subprocess.DEVNULL,
                              env=build_env(binary, allow=allow), **no_window_kwargs())
    except FileNotFoundError as exc:
        raise AgentError(agent_id, f"{label} 没装好：找不到 {binary}", kind="unavailable") from exc
    except subprocess.TimeoutExpired as exc:
        raise AgentError(agent_id, f"{label} 的命令 {' '.join(args[:3])} 超过 {timeout:g} 秒没返回",
                         kind="timeout") from exc
    except OSError as exc:
        raise AgentError(agent_id, f"{label} 启动失败：{exc}", kind="unavailable") from exc


def check(proc: subprocess.CompletedProcess, agent_id: str, what: str) -> None:
    """退出码非 0 就抛：带上它自己的报错原文（那正是要给用户看的）。"""
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()[-300:]
        raise AgentError(agent_id, f"{what}失败（退出码 {proc.returncode}）：{detail}")
