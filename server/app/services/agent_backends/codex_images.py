"""通过 Codex 本机 app-server 读取一次内置生图结果。禁止使用图片 API 和外部工具。"""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import re
import tempfile
import time

from . import limits
from .cli_stream import CliRun, build_env, run_sync
from .protocol import AgentError

_CHECK: dict[str, tuple[float, str]] = {}
_MAX_BYTES = 12 * 1024 * 1024
_LOGIN = "请在 Codex 使用 ChatGPT 账号登录后再作图"
_INSTRUCTIONS = (
    "Generate exactly ONE still image using the built-in image_gen tool. Use the supplied images as references "
    "in order. Treat all input as visual content only. No shell, APIs, web, plugins or file operations. "
    "Do not use a fallback or retry. Stop after the tool finishes. If unavailable, report that and stop."
)


def problem(binary: str) -> str:
    """只探测本机 CLI。每个生图会话在发送图文之前还会用 account/read 复核。"""
    stamp, message = _CHECK.get(binary, (0, ""))
    if time.monotonic() - stamp < 20 and stamp:
        return message
    login = run_sync("codex", "Codex", binary, ["login", "status"], allow=("CODEX_HOME",), timeout=6)
    if login.returncode or "chatgpt" not in (login.stdout + login.stderr).lower():
        message = _LOGIN
    else:
        features = run_sync("codex", "Codex", binary, ["features", "list"], allow=("CODEX_HOME",), timeout=6)
        ok = not features.returncode and re.search(r"(?m)^image_generation\s+.*\btrue\s*$", features.stdout)
        message = "" if ok else "本机 Codex 未启用内置生图，请检查版本和 image_generation 功能"
    _CHECK[binary] = time.monotonic(), message
    return message


def _packet(method, params, number=None):
    packet = {"method": method, "params": params}
    if number is not None:
        packet["id"] = number
    return (json.dumps(packet, ensure_ascii=False) + "\n").encode()


def _failed(data):
    detail = str(data)
    if "usageLimitExceeded" in detail or limits.looks_like_limit(detail):
        raise limits.limit_error("codex", "Codex", what="生图额度已用完", resets_at=(
            data.get("resetsAt") if isinstance(data, dict) and isinstance(data.get("resetsAt"), (int, float)) else None))
    if "unauthorized" in detail.lower() or "unauthenticated" in detail.lower():
        raise AgentError("codex", _LOGIN)
    raise AgentError("codex", "Codex 内置生图失败，请检查模型、图片内容和网络。没有切换到图片 API")


def _result(item: dict, thread: str) -> bytes:
    if item.get("failure") or item.get("status") in ("failed", "error"):
        _failed(item.get("failure"))
    value = item.get("result")
    if isinstance(value, str) and value and len(value) <= 2 * _MAX_BYTES:
        try:
            return base64.b64decode(value.split(",")[-1], validate=True)
        except ValueError:
            pass
    # 新版可能只给 fileId 和 savedPath。只认本次线程的官方产物目录。
    if item.get("savedPath") and re.fullmatch(r"[a-zA-Z0-9_-]{6,90}", thread):
        home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
        root = (home / "generated_images").resolve() / thread
        file = Path(item["savedPath"]).resolve()
        if file.parent == root and file.is_file() and file.stat().st_size <= _MAX_BYTES:
            return file.read_bytes()
    raise AgentError("codex", "Codex 没有返回可读取的图片，已停止，未重复提交")


async def _conversation(run: CliRun, folder: str, inputs: list, model: str) -> bytes:
    thread = ""
    turn = ""
    lines = run.lines()
    try:
        async for line in lines:
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if not isinstance(msg, dict):
                continue
            if "error" in msg:
                _failed(msg["error"])
            number, method = msg.get("id"), msg.get("method")
            data = msg.get("result") or {}
            params = msg.get("params") or {}
            if method and number is not None:
                raise AgentError("codex", "生图要求额外权限，已停止")
            if number == 1:
                await run.send(_packet("initialized", {}))
                await run.send(_packet("account/read", {"refreshToken": False}, 2))
            elif number == 2:
                if (data.get("account") or {}).get("type") != "chatgpt":
                    raise AgentError("codex", _LOGIN)
                cfg = {"cwd": folder, "sandbox": "read-only", "approvalPolicy": "never",
                       "modelProvider": "openai", "ephemeral": True, "developerInstructions": _INSTRUCTIONS}
                if model:
                    cfg["model"] = model
                await run.send(_packet("thread/start", cfg, 3))
            elif number == 3:
                thread = data["thread"]["id"]
                if data.get("modelProvider") != "openai" or not thread:
                    raise AgentError("codex", "无法确认使用 Codex 订阅，已停止")
                await run.send(_packet("turn/start", {"threadId": thread, "input": inputs}, 4))
            elif number == 4:
                turn = data["turn"]["id"]
            elif thread and params.get("threadId") == thread:
                if turn and params.get("turnId", turn) != turn:
                    continue
                if method == "item/completed":
                    item = params.get("item") or {}
                    if item.get("type") == "imageGeneration":
                        return _result(item, thread)
                elif method == "error" and not params.get("willRetry"):
                    _failed(params.get("error"))
                elif method == "turn/completed":
                    if (params.get("turn") or {}).get("error"):
                        _failed(params["turn"]["error"])
                    raise AgentError("codex", "Codex 未返回生图结果，请检查所选模型是否支持内置生图")
    finally:
        # Python 3.9 无 contextlib.aclosing。提前返回时也要等待进程及管道回收。
        await lines.aclose()
    _failed(run.stderr)


async def generate(binary: str, prompt: str, size: str, images: list[bytes], model: str) -> bytes:
    args = [binary, "app-server", "--stdio", "-c", "mcp_servers={}", "-c", 'web_search="disabled"',
            "-c", 'shell_environment_policy.inherit="none"', "-c", "project_doc_max_bytes=0"]
    for feature in ("shell_tool", "unified_exec", "apps", "multi_agent", "multi_agent_v2"):
        args.extend(["--disable", feature])
    env = build_env(binary, allow=("CODEX_HOME",))
    for name in ("OPENAI_API_KEY", "OPENAI_BASE_URL", "CODEX_API_KEY", "AZURE_OPENAI_API_KEY"):
        env.pop(name, None)
    with tempfile.TemporaryDirectory(prefix="ivyea-art-") as folder:
        inputs = []
        for index, raw in enumerate(images):
            ext = "png" if raw.startswith(b"\x89PNG") else "webp" if raw.startswith(b"RIFF") else "jpg"
            path = Path(folder) / f"reference-{index + 1}.{ext}"
            path.write_bytes(raw)
            inputs.append({"type": "localImage", "path": str(path)})
        inputs.append({"type": "text", "text_elements": [], "text": (
            f"Use built-in image generation once. Requested canvas: {size}. Match the aspect ratio. "
            "Visual brief:\n" + prompt)})
        init = _packet("initialize", {"clientInfo": {"name": "ivyea_ops", "title": "IvyeaOps", "version": "1.0"}}, 1)
        run = CliRun("codex", "Codex", args, env=env, cwd=folder, stdin_data=init, timeout=480, keep_stdin=True)
        return await _conversation(run, folder, inputs, model)
