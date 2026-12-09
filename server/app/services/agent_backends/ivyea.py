"""IvyeaAgent 适配器：走本机 agent serve 的 HTTP（``/v1/chat/stream``）。

从 ai_synthesis_service 原样搬来（2026-12-09），行为不变：
- 纯文本：``use_tools=False``、``persist=False``、``defer_citation_text=True``（引用重写不会把
  报告流两遍）；
- 看图：serve 内部有三档（主脑直读 / 看图模型旁路 / 本地 CV+OCR 量化），本次实际用的档位从
  ``vision_tier`` 事件拿，不信 /health 快照（旁路中途失败会就地降到 T3）；
- 带工具任务：``plan_mode=False``（计划模式拒绝 mcp_call_tool），跑完从**落盘会话**里捞完整正文
  —— token 流只是最后一轮，正文常在更早一轮（实测 823 秒只流回 159 字的收尾句）。
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import AsyncIterator, Optional

import httpx

from . import catalog
from .protocol import (
    AgentError,
    Capabilities,
    Detection,
    TaskRequest,
    TaskResult,
    TextRequest,
    VisionRequest,
)

logger = logging.getLogger("ivyea.services.agent_backends.ivyea")

_TEXT_SYSTEM = ("你正在作为 IvyeaOps 的内置文本生成引擎。"
                "直接基于输入数据生成最终成品，不要输出查数据/找工具一类的过程叙述。")

_CAPS = Capabilities(text=True, vision=True, tools=True, sessions=True, permissions=True,
                     questions=True, rewind=True, inject=True, native_skills=True)

# vision_chain 缓存窗口只覆盖一次请求内部的扇出（vision_tier / label 会连环调）。
# 再长会让「刚配好看图模型」的用户刷新后仍看到旧档位。
_VISION_CHAIN_TTL = 5.0


async def _sse(client: httpx.AsyncClient, url: str, payload: dict, headers: dict) -> AsyncIterator[tuple[str, dict]]:
    """agent serve 的 SSE：逐个 yield (event, data)。坏行跳过；error 事件抛 AgentError。"""
    event = "message"
    async with client.stream("POST", url, json=payload, headers=headers) as resp:
        if resp.status_code >= 400:
            body = (await resp.aread()).decode("utf-8", errors="replace")[:300]
            raise AgentError("ivyea", f"IvyeaAgent 返回 HTTP {resp.status_code}：{body}")
        async for line in resp.aiter_lines():
            line = line.strip()
            if not line:
                event = "message"
                continue
            if line.startswith("event:"):
                event = line[6:].strip() or "message"
                continue
            if not line.startswith("data:"):
                continue
            try:
                data = json.loads(line[5:].strip() or "{}")
            except ValueError:
                continue
            if not isinstance(data, dict):
                continue
            if event == "error":
                raise AgentError("ivyea", f"IvyeaAgent 出错：{data.get('detail') or data.get('error') or data}")
            yield event, data


class IvyeaBackend:
    id = "ivyea"
    label = catalog.label("ivyea")

    def __init__(self) -> None:
        self._vision_cache: tuple[float, dict] = (0.0, {})

    # ── 能力 / 状态 ─────────────────────────────────────────────────────────
    def capabilities(self) -> Capabilities:
        return _CAPS

    def detect(self) -> Detection:
        from app.services import ivyea_agent_service as svc

        from . import locate
        path = locate.find("ivyea") or ""
        det = Detection(id=self.id, label=self.label, installed=bool(path), path=path, capabilities=_CAPS)
        try:
            st = svc.availability()
        except Exception as exc:  # noqa: BLE001
            logger.debug("ivyea availability 失败（旁路）", exc_info=True)
            st = {"available": False, "error": str(exc)}
        health = st.get("health") if isinstance(st.get("health"), dict) else {}
        model = health.get("model") if isinstance(health.get("model"), dict) else {}
        det.version = str(health.get("version") or "") or (locate.version(path) if path else "")
        det.model = str(model.get("model") or "")
        key_missing = str(model.get("key_status") or "").startswith("missing")
        det.logged_in = bool(det.model) and not key_missing if st.get("available") else None
        det.installed = det.installed or bool(st.get("available"))
        if not st.get("available"):
            det.problem = "IvyeaAgent 服务没连上" + (f"：{str(st.get('error'))[:160]}" if st.get("error") else "")
            det.fix = "系统配置 → 智能体 → IvyeaAgent「启动服务」"
        elif not det.model:
            det.problem = "IvyeaAgent 还没配主脑模型"
            det.fix = "系统配置 → AI 模型 → 主脑"
        elif key_missing:
            det.problem = "IvyeaAgent 主脑缺 API Key"
            det.fix = "系统配置 → AI 模型 → 主脑"
        det.ready = not det.problem
        return det

    # ── 看图档位 ───────────────────────────────────────────────────────────
    def vision_chain(self, *, fresh: bool = False) -> dict:
        """agent 自报的视觉三档链（/health 的 vision_chain）。老 serve 没这个字段 → {}。"""
        now = time.monotonic()
        if not fresh:
            stamp, cached = self._vision_cache
            if now - stamp < _VISION_CHAIN_TTL:
                return cached
        try:
            from app.services import ivyea_agent_service as svc
            avail = svc.availability()
            chain = (avail.get("health") or {}).get("vision_chain") if avail.get("available") else None
            result = chain if isinstance(chain, dict) else {}
        except Exception:  # noqa: BLE001
            logger.debug("读 vision_chain 失败（旁路）", exc_info=True)
            result = {}
        self._vision_cache = (now, result)
        return result

    def can_see(self) -> bool:
        """整条链能不能接带图任务（不是只看主脑）。老 serve 没 vision_chain → 退回只看主脑。"""
        chain = self.vision_chain()
        if chain:
            return bool(chain.get("effective"))
        try:
            from app.services import ivyea_agent_service as svc
            avail = svc.availability()
            if not avail.get("available"):
                return False
            caps = (((avail.get("health") or {}).get("model") or {}).get("capabilities") or {})
            return bool(caps.get("vision"))
        except Exception:  # noqa: BLE001
            return False

    def vision_tier(self) -> int:
        """1 主脑直读 / 2 旁路 / 3 本地 CV / 0 无。"""
        if not self.can_see():
            return 0
        tier = self.vision_chain().get("tier")
        return tier if isinstance(tier, int) and tier > 0 else 1

    def vision_detail(self) -> str:
        tier = self.vision_tier()
        if tier == 2:
            return ((self.vision_chain().get("sidecar") or {}).get("model") or "").strip()
        if tier == 3:
            ocr = ((self.vision_chain().get("local_cv") or {}).get("ocr_engine") or "").strip()
            return f"OCR：{ocr}" if ocr else "无 OCR"
        return ""

    # ── 公共 ───────────────────────────────────────────────────────────────
    @staticmethod
    async def _ready() -> tuple[str, dict]:
        from app.services import ivyea_agent_service as svc
        status = await asyncio.to_thread(svc.ensure_available)
        if not status.get("available"):
            raise AgentError("ivyea", f"IvyeaAgent 服务没连上：{status.get('error') or '未知原因'}",
                             kind="unavailable")
        headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
        token = svc._token()  # noqa: SLF001 —— 桥接鉴权，密钥不出后端
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return f"{svc.base_url()}/v1/chat/stream", headers

    # ── 四种活 ─────────────────────────────────────────────────────────────
    async def generate(self, req: TextRequest) -> AsyncIterator[str]:
        url, headers = await self._ready()
        payload = {
            "message": req.prompt, "max_steps": 3, "use_tools": False, "plan_mode": True,
            # 内部文本引擎，不是用户会话：落盘会污染任务台和悬浮球共读的会话历史
            "persist": False,
            "inject_retrieval": req.retrieval,
            # 只消费 token 流、不收 final：引用重写会让模型整篇重写一遍带 [K#] 的版本，
            # 不开这个面板上会出现两份报告
            "defer_citation_text": True,
            "system": req.system or _TEXT_SYSTEM,
        }
        got, final_text = False, ""
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(req.timeout, connect=30)) as client:
                async for event, data in _sse(client, url, payload, headers):
                    if event == "token":
                        text = str(data.get("text") or "")
                        if text:
                            got = True
                            yield text
                    elif event == "final":
                        final_text = str(data.get("text") or "")
        except httpx.HTTPError as exc:
            raise AgentError("ivyea", f"IvyeaAgent 连接中断：{type(exc).__name__} {exc}") from exc
        if not got and final_text:
            yield final_text

    async def see(self, req: VisionRequest, observed: Optional[dict] = None) -> AsyncIterator[str]:
        url, headers = await self._ready()
        payload = {
            "message": req.prompt,
            "images": [u for u in req.images[:4] if str(u).startswith("data:image/")],
            "max_steps": 1, "plan_mode": True, "persist": False, "inject_retrieval": False,
        }
        got, final_text = False, ""
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(req.timeout, connect=15)) as client:
                async for event, data in _sse(client, url, payload, headers):
                    if event == "token":
                        text = str(data.get("text") or "")
                        if text:
                            got = True
                            yield text
                    elif event == "vision_tier":
                        if observed is not None:
                            observed.update(data)
                    elif event == "final":
                        final_text = str(data.get("text") or "")
                        if observed is not None and isinstance(data.get("vision_tier"), dict):
                            observed.update(data["vision_tier"])
        except httpx.HTTPError as exc:
            raise AgentError("ivyea", f"IvyeaAgent 连接中断：{type(exc).__name__} {exc}") from exc
        if not got and final_text:
            yield final_text

    async def run_task(self, req: TaskRequest) -> TaskResult:
        if req.cwd or req.write:
            return await self._run_task_cli(req)
        url, headers = await self._ready()
        payload = {
            "message": req.prompt, "max_steps": req.max_steps, "use_tools": True,
            "plan_mode": False,       # 计划模式拒绝 mcp_call_tool，取不到真实数据
            "persist": True,          # 必须落盘，下面才捞得回正文
            "inject_retrieval": False, "system": req.system,
        }
        streamed: list[str] = []
        final_text, session_id = "", ""
        final_messages: list[dict] = []
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(req.timeout, connect=30)) as client:
                async for event, data in _sse(client, url, payload, headers):
                    if not session_id and data.get("session_id"):
                        session_id = str(data["session_id"])
                    if event == "token":
                        streamed.append(str(data.get("text") or ""))
                    elif event == "final":
                        final_text = str(data.get("text") or "")
                        if isinstance(data.get("messages"), list):
                            final_messages = data["messages"]
        except httpx.HTTPError as exc:
            raise AgentError("ivyea", f"IvyeaAgent 连接中断：{type(exc).__name__} {exc}") from exc
        from .ivyea_cli import best_report_from_messages as _best_report_from_messages
        from .ivyea_cli import report_from_session as _report_from_session
        candidates = [
            _report_from_session(session_id) if session_id else "",
            _best_report_from_messages(final_messages),
            final_text,
            "".join(streamed),
        ]
        # 取最长的：正文一定比「已输出完毕」的收尾句长得多
        return TaskResult(text=max((c or "" for c in candidates), key=len).strip(), session_id=session_id)

    async def _run_task_cli(self, req: TaskRequest) -> TaskResult:
        """要在某个目录里改文件（自动修复）：serve 没有工作目录概念，走 ``ivyea chat -p``。"""
        from .ivyea_cli import StreamJsonParser as IvyeaStreamJsonParser
        from .ivyea_cli import stream_json_supported as ivyea_stream_json_supported

        from . import locate
        from .cli_stream import CliRun, build_env
        binary = locate.find("ivyea")
        if not binary:
            raise AgentError("ivyea", "没找到 ivyea 命令", kind="unavailable")
        # 不许写：default 档（写工具一出现就终止整轮），比 policy 更保守，不依赖用户配没配 policy.json
        argv = [binary, "chat", "-p", f"{req.system}\n\n{req.prompt}" if req.system else req.prompt,
                "--permission-mode", "approve-all" if req.write else "default"]
        structured = await asyncio.to_thread(ivyea_stream_json_supported, binary)
        if structured:
            argv += ["--output-format", "stream-json"]
        run = CliRun(self.id, self.label, argv, env=build_env(binary), cwd=req.cwd, timeout=req.timeout)
        parser = IvyeaStreamJsonParser()
        raw: list[str] = []
        async for line in run.lines():
            raw.append(line)
            parser.feed(line + "\n")
        parser.close()
        if parser.result_event is not None:
            return TaskResult(text=parser.final_text, session_id=parser.session_id, events=parser.events)
        text = "\n".join(raw).strip()
        if run.returncode not in (0, None) and not text:
            raise AgentError("ivyea", f"IvyeaAgent 退出码 {run.returncode}：{run.stderr[-300:]}")
        return TaskResult(text=text)
