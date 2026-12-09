"""多 agent 中心的对话：把一条用户消息交给会话里的 agent，流式产出事件。

三种跑法按 agent 定义选：stream-json（结构化，能看到工具调用）/ 一次性子进程 /
往会话 PTY 里写。原来整段写在 routers/agent_hub.py 里，直接拼 SSE 字节；
现在这里只产出 ``(事件名, 数据)``，SSE 编码留在路由（2026-12-08 解耦整改，见 ADR-0062）。
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import os as _os
import re
import time
from typing import Any, AsyncGenerator

from app.core.errors import ServiceError
from app.services import agent_registry as registry
from app.services import agent_session_service as svc
from app.services import compactor
from app.services.pty_manager import manager as pty_manager
from app.services.pty_manager import split_ansi_safe, strip_ansi

logger = logging.getLogger("ivyea.services.agent_hub_chat")


# Conservative end-of-turn detection. We watch for the agent's interactive
# prompt regex; if that doesn't match within READ_TURN_TIMEOUT we still
# return whatever we have so the client doesn't hang forever.
READ_TURN_TIMEOUT = 240.0  # seconds — long enough for tool runs
QUIET_PERIOD = 1.5         # if no output for this long, treat as turn end


def _build_chat_context(sid: str, user_text: str) -> str:
    """Build a single self-contained prompt that re-states the task context
    plus the new user turn.  Used in oneshot chat mode so each subprocess
    call is stateless (the agent doesn't need to remember earlier turns).

    The prompt is intentionally explicit ("[Task summary]", "[Recent
    messages]", "[New user message]") so the agent treats this as a single
    coherent input rather than thinking it's mid-conversation.
    """
    parts: list[str] = []
    try:
        resume = compactor.build_resume_prompt(sid, max_recent=8)
        if resume.strip():
            parts.append(resume)
    except Exception:
        # build_resume_prompt may fail on a brand-new session with no
        # summary and no prior messages; that's fine.
        logger.debug("compactor.build_resume_prompt 失败（旁路，已忽略）", exc_info=True)
    parts.append(f"[New user message]\n{user_text}")
    return "\n\n".join(parts)


async def start_chat(sid: str, content: str, attachments: list[str], reset_pty: bool = False) -> AsyncGenerator[tuple[str, Any], None]:
    """发一条消息给会话里的 agent，返回 (事件名, 数据) 的异步流。

    参数 / 命令 / 进程起不来这类错误在**开始流之前**就以 ServiceError 抛出（路由照常回 4xx），
    流开始之后的问题以 warning / error 事件给出。
"""
    sess = svc.get_session(sid)
    agent_id = sess["agent_id"]
    try:
        adef = registry.get_agent_def(agent_id)
    except KeyError:
        raise ServiceError(400, "未知 agent")

    # Persist the user message AFTER constructing the prompt context, so the
    # context (which reads recent messages from DB) doesn't include this same
    # turn twice. We also add it before the subprocess starts so the row is
    # visible if the client cancels mid-stream.
    full_prompt_context = _build_chat_context(sid, content)
    # Non-multimodal agents can't ingest images structurally; mention the
    # paths in the prompt so they can Read them.
    if attachments and not adef.chat_stream_json:
        full_prompt_context += "\n\n[附件]\n" + "\n".join(f"- {a}" for a in attachments)
    user_msg = svc.add_message(
        sid, role="user", kind="text", source="chat", content=content,
        meta={"attachments": attachments} if attachments else None,
    )

    # Pick implementation:
    #   stream-json  -> structured handler surfacing tool calls/results (claude).
    #   Has chat_args -> oneshot subprocess (clean stdout, stateless).
    #   No chat_args  -> fall back to writing into the per-session PTY.
    if adef.chat_stream_json:
        return await _chat_stream_json(sid, sess, adef, content, user_msg, attachments)
    if adef.chat_args is not None:
        return await _chat_oneshot(sid, sess, adef, content, user_msg, full_prompt_context)
    return await _chat_via_pty(sid, sess, adef, content, user_msg, reset_pty)


async def _chat_oneshot(
    sid: str,
    sess: dict[str, Any],
    adef: registry.AgentDef,
    user_text: str,
    user_msg: dict[str, Any],
    full_prompt: str,
) -> AsyncGenerator[tuple[str, Any], None]:
    """Run the agent as a one-shot subprocess and stream stdout to the client.

    Each invocation is stateless: we re-ship the current task summary and
    recent turns as part of the prompt so the agent has the context.  This
    mirrors how a stateless OpenAI-style API call works and avoids the
    fragility of trying to pin a TUI's prompt boundary.
    """
    try:
        argv, env_extra = registry.build_argv(
            adef.id,
            mode="chat",
            model=sess.get("model"),
            prompt=full_prompt,
        )
    except Exception as e:
        raise ServiceError(400, f"无法构造命令: {e}")

    # Spawn the subprocess with a captured stdout so we can stream tokens
    # to the SSE client as they arrive.  stderr is folded into stdout via
    # PIPE so error messages also surface.
    env = _os.environ.copy()
    env.update(env_extra)
    env.setdefault("TERM", "dumb")  # most agents respect this and skip ANSI
    env.setdefault("FORCE_COLOR", "0")
    env.setdefault("NO_COLOR", "1")
    # Ensure the agent's binary directory and any sibling node runtime are
    # reachable on PATH.  Some agents (codex) are #!/usr/bin/env node shell
    # scripts that need `node` to be discoverable.  systemd defaults to a
    # minimal PATH so we augment it here.
    bin_dir = _os.path.dirname(argv[0])
    from app.core import integrations
    extra_paths = [bin_dir, *integrations.extra_path_dirs()]
    cur_path = env.get("PATH", "")
    env["PATH"] = os.pathsep.join([p for p in extra_paths if p] + ([cur_path] if cur_path else []))
    cwd = sess.get("workdir") if sess.get("workdir") and _os.path.isdir(sess["workdir"]) else _os.path.expanduser("~")

    try:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            cwd=cwd,
            env=env,
        )
    except FileNotFoundError as e:
        raise ServiceError(400, f"agent binary 不存在: {e}")

    accumulated: list[str] = []

    async def gen() -> Any:
        yield ("user_message", user_msg)
        # Stream by line so the user sees progress without waiting for EOF.
        # We hold back any incomplete trailing ANSI escape across reads so
        # strip_ansi sees complete sequences and doesn't leak `\x1B[` into
        # the user-visible chat bubble.
        hold = ""
        try:
            assert proc.stdout is not None
            while True:
                chunk = await proc.stdout.read(4096)
                if not chunk:
                    break
                text = hold + chunk.decode("utf-8", errors="replace")
                safe, hold = split_ansi_safe(text)
                if not safe:
                    continue
                cleaned = strip_ansi(safe)
                accumulated.append(cleaned)
                yield ("token", {"text": cleaned})
            # flush any leftover (probably a stray bare ESC at EOF).
            if hold:
                cleaned = strip_ansi(hold)
                if cleaned:
                    accumulated.append(cleaned)
                    yield ("token", {"text": cleaned})
        except asyncio.CancelledError:
            proc.terminate()
            raise
        rc = await proc.wait()
        # Apply per-agent post-processing.  These regexes operate on the
        # full assembled text (not per-chunk), so multi-line patterns work.
        full = "".join(accumulated)
        if adef.chat_extract_pattern:
            m = re.search(adef.chat_extract_pattern, full, flags=re.DOTALL)
            if m:
                full = m.group("answer")
        for pat in adef.chat_strip_patterns:
            full = re.sub(pat, "", full, flags=re.MULTILINE)
        full = full.strip()
        if full:
            asst = svc.add_message(
                sid,
                role="assistant",
                kind="text",
                source="chat",
                content=full,
                meta={"return_code": rc, "argv0": argv[0]},
            )
            yield ("assistant_message", asst)
        if rc != 0:
            yield ("warning", {"detail": f"agent 进程返回非 0 退出码 ({rc})"})
        try:
            comp = compactor.maybe_auto_compact(sid)
            if comp:
                yield ("auto_compacted", {"summary_id": comp["id"]})
        except Exception:
            logger.debug("compactor.maybe_auto_compact 失败（旁路，已忽略）", exc_info=True)
        yield ("done", {"ok": True})

    return gen()


def _flatten_tool_result(content: Any) -> str:
    """A stream-json tool_result `content` is either a plain string or a list
    of content blocks ({type:text,text:...}); normalize to displayable text."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for b in content:
            if isinstance(b, dict):
                if b.get("type") == "text":
                    parts.append(b.get("text", ""))
                elif b.get("content") is not None:
                    parts.append(str(b.get("content")))
            else:
                parts.append(str(b))
        return "\n".join(p for p in parts if p)
    return str(content)


async def _spawn_chat_proc(
    argv: list[str], env_extra: dict[str, str], sess: dict[str, Any],
    stdin_pipe: bool = False,
) -> "asyncio.subprocess.Process":
    """Spawn an agent chat subprocess with a sane env/PATH/cwd. stderr is
    folded into stdout. stdin_pipe=True opens a writable stdin (used to feed
    stream-json input). Mirrors the spawn logic used by _chat_oneshot."""
    env = os.environ.copy()
    env.update(env_extra)
    env.setdefault("TERM", "dumb")
    env.setdefault("FORCE_COLOR", "0")
    env.setdefault("NO_COLOR", "1")
    bin_dir = os.path.dirname(argv[0])
    from app.core import integrations
    extra_paths = [bin_dir, *integrations.extra_path_dirs()]
    cur_path = env.get("PATH", "")
    env["PATH"] = os.pathsep.join([p for p in extra_paths if p] + ([cur_path] if cur_path else []))
    cwd = sess.get("workdir") if sess.get("workdir") and os.path.isdir(sess["workdir"]) else os.path.expanduser("~")
    return await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.PIPE if stdin_pipe else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        cwd=cwd,
        env=env,
    )


_IMAGE_MEDIA_TYPES = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".gif": "image/gif", ".webp": "image/webp",
}


def _build_input_message(user_text: str, attachments: list[str] | None) -> dict[str, Any]:
    """Build a stream-json `user` message. Image attachments become real
    base64 image content blocks; non-images are mentioned as text paths."""
    content: list[dict[str, Any]] = [{"type": "text", "text": user_text}]
    for path in attachments or []:
        media_type = _IMAGE_MEDIA_TYPES.get(os.path.splitext(path)[1].lower())
        if media_type:
            try:
                with open(path, "rb") as f:
                    data = base64.standard_b64encode(f.read()).decode()
                content.append({"type": "image", "source": {
                    "type": "base64", "media_type": media_type, "data": data}})
                continue
            except Exception:
                logger.debug("base64.standard_b64encode 失败（旁路，已忽略）", exc_info=True)
        content.append({"type": "text", "text": f"[附件文件: {path}]"})
    return {"type": "user", "message": {"role": "user", "content": content}}


async def _chat_stream_json(
    sid: str,
    sess: dict[str, Any],
    adef: registry.AgentDef,
    user_text: str,
    user_msg: dict[str, Any],
    attachments: list[str] | None = None,
) -> AsyncGenerator[tuple[str, Any], None]:
    """Run claude with `--output-format stream-json` and translate its
    newline-delimited event stream into structured chat messages:

      system/init   -> persist claude's native session_id (for --resume)
      assistant text-> stream as tokens, flushed to a `text` message
      assistant tool_use  -> a `tool_call` message
      user tool_result    -> a `tool_result` message
      result        -> flush trailing text + finish

    Continuity is claude-native: we pass --resume <session_id> so claude keeps
    its own history instead of us stuffing prior turns into the prompt.
    """
    meta = sess.get("meta") or {}
    resume_id = meta.get("claude_session_id")
    try:
        argv, env_extra = registry.build_argv(
            adef.id, mode="chat", model=sess.get("model"),
            prompt=user_text, resume_id=resume_id,
        )
    except Exception as e:
        raise ServiceError(400, f"无法构造命令: {e}")
    # Per-session permission mode (default acceptEdits keeps prior behavior).
    _VALID_MODES = {"acceptEdits", "plan", "default", "bypassPermissions", "auto", "dontAsk"}
    pmode = meta.get("permission_mode") or "acceptEdits"
    if pmode not in _VALID_MODES:
        pmode = "acceptEdits"
    argv.extend(["--permission-mode", pmode])
    # Per-session tool restrictions (empty = all tools available).
    disallowed = meta.get("disallowed_tools") or []
    if isinstance(disallowed, list) and disallowed:
        argv.extend(["--disallowedTools", *[str(t) for t in disallowed]])
    try:
        proc = await _spawn_chat_proc(argv, env_extra, sess, stdin_pipe=True)
    except FileNotFoundError as e:
        raise ServiceError(400, f"agent binary 不存在: {e}")

    # Feed the turn as a stream-json user message (text + any image blocks),
    # then close stdin so claude processes it and exits.
    try:
        input_msg = _build_input_message(user_text, attachments)
        assert proc.stdin is not None
        proc.stdin.write((json.dumps(input_msg, ensure_ascii=False) + "\n").encode("utf-8"))
        await proc.stdin.drain()
        proc.stdin.close()
    except Exception as e:
        raise ServiceError(500, f"写入 agent 输入失败: {e}")

    async def gen() -> Any:
        yield ("user_message", user_msg)
        cur_text: list[str] = []  # buffer for the current assistant text run

        def flush_text() -> dict[str, Any] | None:
            joined = "".join(cur_text).strip()
            cur_text.clear()
            if not joined:
                return None
            return svc.add_message(sid, role="assistant", kind="text", source="chat", content=joined)

        assert proc.stdout is not None
        try:
            while True:
                raw = await proc.stdout.readline()
                if not raw:
                    break
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                etype = ev.get("type")

                if etype == "system" and ev.get("subtype") == "init":
                    csid = ev.get("session_id")
                    if csid:
                        try:
                            svc.update_session(sid, meta_patch={"claude_session_id": csid})
                        except Exception:
                            logger.debug("svc.update_session 失败（旁路，已忽略）", exc_info=True)

                elif etype == "assistant":
                    for block in ev.get("message", {}).get("content", []) or []:
                        bt = block.get("type")
                        if bt == "thinking":
                            # Extended-thinking text. In -p mode the final
                            # message often carries an empty `thinking` (the
                            # prose streams only as partial deltas), so we only
                            # surface it when non-empty — graceful degradation.
                            think = (block.get("thinking") or "").strip()
                            if think:
                                flushed = flush_text()
                                if flushed:
                                    yield ("assistant_message", flushed)
                                kmsg = svc.add_message(
                                    sid, role="assistant", kind="text", source="chat",
                                    content=think, meta={"thinking": True},
                                )
                                yield ("assistant_message", kmsg)
                        elif bt == "text":
                            t = block.get("text", "")
                            if t:
                                cur_text.append(t)
                                yield ("token", {"text": t})
                        elif bt == "tool_use":
                            flushed = flush_text()
                            if flushed:
                                yield ("assistant_message", flushed)
                            tmsg = svc.add_message(
                                sid, role="assistant", kind="tool_call", source="chat",
                                content=block.get("name", ""),
                                meta={"tool_use_id": block.get("id"),
                                      "name": block.get("name"),
                                      "input": block.get("input")},
                            )
                            yield ("tool_call", tmsg)

                elif etype == "user":
                    for block in ev.get("message", {}).get("content", []) or []:
                        if block.get("type") == "tool_result":
                            rmsg = svc.add_message(
                                sid, role="system", kind="tool_result", source="chat",
                                content=_flatten_tool_result(block.get("content")),
                                meta={"tool_use_id": block.get("tool_use_id"),
                                      "is_error": bool(block.get("is_error"))},
                            )
                            yield ("tool_result", rmsg)

                elif etype == "result":
                    flushed = flush_text()
                    if flushed:
                        yield ("assistant_message", flushed)
                    if ev.get("is_error"):
                        yield ("warning", {"detail": ev.get("result") or "agent 返回错误"})
        except asyncio.CancelledError:
            proc.terminate()
            raise

        # Drain any trailing text if the process ended without a result event.
        flushed = flush_text()
        if flushed:
            yield ("assistant_message", flushed)
        rc = await proc.wait()
        if rc != 0:
            yield ("warning", {"detail": f"agent 进程返回非 0 退出码 ({rc})"})
        try:
            comp = compactor.maybe_auto_compact(sid)
            if comp:
                yield ("auto_compacted", {"summary_id": comp["id"]})
        except Exception:
            logger.debug("compactor.maybe_auto_compact 失败（旁路，已忽略）", exc_info=True)
        yield ("done", {"ok": True})

    return gen()


async def _chat_via_pty(
    sid: str,
    sess: dict[str, Any],
    adef: registry.AgentDef,
    user_text: str,
    user_msg: dict[str, Any],
    reset_pty: bool,
) -> AsyncGenerator[tuple[str, Any], None]:
    """Fallback for agents without a non-interactive mode.  Writes to the
    per-session PTY and streams its output, terminating the turn on quiet
    period or prompt regex.
    """
    resume_prompt: str | None = None
    if not pty_manager.is_live(sid):
        try:
            resume_prompt = compactor.build_resume_prompt(sid)
        except Exception:
            resume_prompt = None
    if reset_pty and pty_manager.is_live(sid):
        await pty_manager._kill(sid, reason="user_reset")
    try:
        await pty_manager.start(
            sid,
            agent_id=adef.id,
            model=sess.get("model"),
            workdir=sess.get("workdir"),
            resume_prompt=resume_prompt,
        )
    except Exception as e:
        raise ServiceError(400, f"无法启动 agent: {e}")

    queue = pty_manager.subscribe(sid)
    prompt_regex = re.compile(adef.prompt_regex)
    accumulated: list[str] = []

    async def gen() -> Any:
        yield ("user_message", user_msg)
        try:
            await pty_manager.write(sid, user_text + "\n")
        except RuntimeError as e:
            yield ("error", {"detail": str(e)})
            return

        deadline = time.time() + READ_TURN_TIMEOUT
        try:
            while True:
                remaining = deadline - time.time()
                if remaining <= 0:
                    yield ("warning", {"detail": "回复超时"})
                    break
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=min(remaining, QUIET_PERIOD))
                except asyncio.TimeoutError:
                    if accumulated:
                        break
                    continue
                if item["type"] == "exit":
                    yield ("exit", {"code": item.get("code")})
                    break
                if item["type"] == "snapshot":
                    continue
                if item["type"] == "output":
                    cleaned = strip_ansi(item["data"])
                    accumulated.append(cleaned)
                    yield ("token", {"text": cleaned})
                    tail = "".join(accumulated)[-200:]
                    if prompt_regex.search(tail):
                        break
        finally:
            pty_manager.unsubscribe(sid, queue)

        full = "".join(accumulated)
        head = user_text.strip()
        if head and full.lstrip().startswith(head):
            full = full.lstrip()[len(head):].lstrip("\n\r")
        m = prompt_regex.search(full[-200:])
        if m:
            full = full[: len(full) - 200 + m.start()].rstrip()
        full = full.strip()
        if full:
            asst = svc.add_message(sid, role="assistant", kind="text", source="chat", content=full)
            yield ("assistant_message", asst)
        try:
            comp = compactor.maybe_auto_compact(sid)
            if comp:
                yield ("auto_compacted", {"summary_id": comp["id"]})
        except Exception:
            logger.debug("compactor.maybe_auto_compact 失败（旁路，已忽略）", exc_info=True)
        yield ("done", {"ok": True})

    return gen()
