"""IvyeaAgent 作为「知识库的家」的那几件事（protocol.KnowledgeHome 的实现）。

以前散在 brain_front / brain_chat_service 里，外面用 ``registry.current_id() == "ivyea"`` 判断要
不要走它 —— 换一家实现同样能力的智能体就得去改知识库板块。现在知识库板块只问
``capabilities().native_knowledge`` 和这组方法。

- 在线：``/v1/chat/stream`` 只读一轮（plan_mode、不落盘 —— 会话由 ops 自己存），它自己检索、自己答；
- 离线：本机 ``ivyea chat -p``，ops 已经把检索出来的片段拼进提示词，纯文本出（不要 stream-json：
  这里的输出是直接流给用户看的正文）；
- 同步一问一答：给不走流式的老入口用，失败返回空串由调用方兜底。
"""
from __future__ import annotations

import asyncio
import logging
import tempfile
from typing import AsyncIterator

from . import locate
from .cli_stream import CliRun, build_env
from .protocol import AgentError, KnowledgeFrame

logger = logging.getLogger("ivyea.services.agent_backends.ivyea_knowledge")

_ID = "ivyea"
_LABEL = "IvyeaAgent"


def online() -> bool:
    from app.services import ivyea_agent_service as svc
    try:
        return bool(svc.chat_available())
    except Exception:  # noqa: BLE001 —— 探活不能把对话弄挂
        return False


def offline() -> bool:
    return bool(locate.find(_ID))


def label() -> str:
    """主脑的显示名（「DeepSeek」这种）；拿不到就叫 IvyeaAgent。"""
    from app.services import ivyea_agent_service as svc
    try:
        health = svc.availability().get("health") or {}
        return str(((health.get("model") or {}) if isinstance(health, dict) else {}).get("label") or _LABEL)
    except Exception:  # noqa: BLE001
        return _LABEL


async def stream(question: str, session_id: str = "") -> AsyncIterator[KnowledgeFrame]:
    """在线答一轮。serve 的客户端是阻塞的（stdlib urllib），放线程里跑，帧经队列送回事件循环。

    serve 报 error 帧时抛 AgentError（调用方据此退到兜底），不吞。
    """
    from app.services import ivyea_agent_service as svc
    queue: asyncio.Queue = asyncio.Queue()
    done = object()
    loop = asyncio.get_running_loop()
    payload = {"message": question, "session_id": session_id or "", "plan_mode": True, "persist": False}

    def produce() -> None:
        try:
            for event, data in svc.chat_stream_events(payload):
                loop.call_soon_threadsafe(queue.put_nowait, (event, data))
        except Exception as exc:  # noqa: BLE001 —— 变成 error 帧交给下面统一处理
            loop.call_soon_threadsafe(queue.put_nowait, ("error", {"detail": str(exc)}))
        finally:
            loop.call_soon_threadsafe(queue.put_nowait, done)

    worker = loop.run_in_executor(None, produce)
    got = False
    try:
        while True:
            item = await queue.get()
            if item is done:
                break
            event, data = item
            data = data if isinstance(data, dict) else {}
            if event == "token":
                text = str(data.get("text") or "")
                if text:
                    got = True
                    yield KnowledgeFrame("token", text)
            elif event == "event":
                yield KnowledgeFrame("busy")          # 工具 / 思考的叙述：只用来保活，不进正文
            elif event == "final":
                full = str(data.get("text") or "")
                if full and not got:
                    got = True
                    yield KnowledgeFrame("token", full)
            elif event == "error":
                raise AgentError(_ID, f"{_LABEL} 出错：{data.get('detail') or data.get('error') or data}")
    finally:
        await worker


async def offline_stream(prompt: str, *, timeout: float) -> AsyncIterator[KnowledgeFrame]:
    """离线答一轮：``ivyea chat -p``，纯文本逐行流出。超时抛 kind=timeout 的 AgentError。"""
    from .ivyea_cli import permission_args
    binary = locate.find(_ID)
    if not binary:
        raise AgentError(_ID, "没找到 ivyea 命令", kind="unavailable")
    perm = await asyncio.to_thread(permission_args, binary, write=False)
    with tempfile.TemporaryDirectory(prefix="ivyea-knowledge-") as cwd:
        run = CliRun(_ID, _LABEL, [binary, "chat", "-p", prompt, *perm], env=build_env(binary), cwd=cwd,
                     timeout=timeout)
        first = True
        async for line in run.lines():
            if line.strip().startswith("session_id:"):
                continue                                   # 命令行偶尔在末尾带一行会话 id
            yield KnowledgeFrame("token", line if first else "\n" + line)
            first = False


def answer(question: str) -> str:
    """同步一问一答（只读、不落盘）。失败返回空串，由调用方兜底。"""
    from app.services import ivyea_agent_service as svc
    try:
        resp = svc.chat({"message": question, "plan_mode": True, "persist": False})
    except Exception:  # noqa: BLE001
        logger.debug("IvyeaAgent 知识库问答失败（调用方会兜底）", exc_info=True)
        return ""
    return str((resp or {}).get("text") or "").strip()
