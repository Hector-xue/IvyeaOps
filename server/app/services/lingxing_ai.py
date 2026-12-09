"""领星板块的 AI 出口：复核 / 建议用哪个模型生成，以及板块告警 webhook。

原来写在 lingxing_operate 里，lingxing_automation 生成建议时要回头借用它，而 operate
又要读 automation 的运行记录，两者绕成循环（2026-12-08 解耦整改，见 ADR-0062）。
现在依赖是单向的：automation → lingxing_ai ← operate → automation。
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Dict, List

import httpx

from app.core import hub_settings as _hs
from app.core.proc import no_window_kwargs
from app.services import ai_synthesis_service as _ai

logger = logging.getLogger("ivyea.services.lingxing_ai")


async def send_alert(text: str) -> None:
    url = (_hs.get("alert_webhook") or "").strip()
    if not url:
        return
    try:
        async with httpx.AsyncClient(timeout=8) as c:
            await c.post(url, json={"msg_type": "text", "content": {"text": f"[领星操作] {text}"}})
    except Exception:
        logger.debug("c.post 失败（旁路，已忽略）", exc_info=True)


# 可手动选择的 CLI 复核 agent。2026-08-06：ivyea-agent 走上面的 http/agent 分支，
# 这里只列外部 CLI；hermes 保留为手动可选项，但已不是任何默认。
_CLI_AGENTS = ("claude", "codex", "hermes")
#: 已经下线的几个槽，老配置里还写着它们（以前的默认值就是）：都是主脑
_LEGACY_REVIEWERS = {"assistant": "ivyea-agent", "deepseek": "ivyea-agent", "apimart": "ivyea-agent", "": "ivyea-agent"}


def _custom_models() -> Dict[str, Dict[str, Any]]:
    try:
        arr = json.loads(_hs.get("lingxing_custom_models") or "[]")
        return {str(m.get("id")): m for m in arr if m.get("id")}
    except Exception:
        return {}


def available_providers() -> List[Dict[str, Any]]:
    """All selectable review providers + availability (for the config UI)."""
    from app.services.runners import _find_bin
    from app.services import ivyea_agent_service as _ivyea
    ivyea_status = _ivyea.availability()
    out = [
        {"id": "ivyea-agent", "label": "IvyeaAgent", "kind": "agent", "ok": bool(ivyea_status.get("available"))},
    ]
    for a in _CLI_AGENTS:
        out.append({"id": a, "label": f"{a}(智能体)", "kind": "cli", "ok": bool(_find_bin(a))})
    for cid, m in _custom_models().items():
        out.append({"id": f"custom:{cid}", "label": m.get("label") or cid, "kind": "custom",
                    "ok": bool(m.get("base_url") and m.get("model"))})
    return out


async def _run_cli_agent(runner: str, prompt: str) -> str:
    from app.services.runners import _find_bin, _build_runner_cmd, build_child_env
    binary = _find_bin(runner)
    if not binary:
        raise RuntimeError(f"{runner} 未安装")
    cmd = _build_runner_cmd(runner, binary, prompt)
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        stdin=asyncio.subprocess.DEVNULL, env=build_child_env(binary),
        **no_window_kwargs())
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=180)
    except asyncio.TimeoutError:
        proc.kill()
        raise RuntimeError(f"{runner} 复核超时")
    text = (out or b"").decode("utf-8", "replace").strip()
    if not text:
        raise RuntimeError(f"{runner} 返回空")
    return text


async def _review_generate(provider: str, prompt: str) -> str:
    """Route a review prompt to its provider: http builtin / CLI agent / custom."""
    p = _LEGACY_REVIEWERS.get((provider or "").strip(), (provider or "").strip())
    if p in _CLI_AGENTS:
        return await _run_cli_agent(p, prompt)
    if p.startswith("custom:"):
        m = _custom_models().get(p.split(":", 1)[1])
        if not m:
            raise RuntimeError(f"未找到自定义模型 {p}")
        return await _ai.generate_openai_compat(m.get("base_url"), m.get("api_key"), m.get("model"), prompt)
    return await _ai.generate_text_provider(p, prompt)
