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

from . import catalog, ivyea_knowledge, steps, tuning
from .protocol import (
    AgentError,
    Capabilities,
    Detection,
    KnowledgeFrame,
    TaskRequest,
    TaskResult,
    TextRequest,
    VisionRequest,
    report_progress,
)

logger = logging.getLogger("ivyea.services.agent_backends.ivyea")

_TEXT_SYSTEM = ("你正在作为 IvyeaOps 的内置文本生成引擎。"
                "直接基于输入数据生成最终成品，不要输出查数据/找工具一类的过程叙述。")

# 它随 ops 打包：共享层是它自己的一部分（builtin_shared）、模型在它自己的「IvyeaAgent 设置」里管（不在智能体页
# 单独选）、任务台直接说它的协议、知识库就住在它里面、自带三档看图链。
def _serve_step(data: dict) -> list[dict]:
    """serve 的 step 事件 → 通用的 tool_use / tool_result。同一个 id 先来「开始」再来「ok / error」。"""
    name = str(data.get("name") or data.get("tool") or "")
    sid = str(data.get("id") or "")
    status = str(data.get("status") or "")
    if status in ("ok", "error"):
        if not sid:
            return []
        return [{"type": "tool_result", "tool_use_id": sid, "is_error": status == "error",
                 "content": str(data.get("summary") or data.get("result") or "")}]
    return [{"type": "tool_use", "name": name, "input": data.get("args") or {}, "id": sid}]


_CAPS = Capabilities(isolated_text=True, text=True, vision=True, tools=True, sessions=True, permissions=True,
                     questions=True, rewind=True, inject=True, native_skills=True,
                     builtin_shared=True, model_override=False, native_console=True,
                     native_knowledge=True, vision_chain=True)

#: 带工具任务时告诉它怎么找数据源（它的 MCP 是两步：先列、再调）
_TOOLS_HINT = ("数据源工具先用 mcp_list_tools 发现、再用 mcp_call_tool 调用；没有真实工具数据时标注为推断，"
               "不要去扫本地文件系统找数据。")
#: last_call 里服务端报的错误类别 → 连接中心的类别
_CALL_KINDS = {"auth": "auth", "model": "model", "balance": "quota", "rate": "ratelimit",
               "forbidden": "permission", "network": "network"}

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
    def tuning(self, selected: str = "", *, task: bool = False) -> tuning.Options:
        from urllib.parse import urlencode
        from app.services import ivyea_agent_service as svc
        from . import locate
        from .ivyea_cli import chat_help

        try:
            path = "/v1/model" + ("?" + urlencode({"model": selected}) if selected else "")
            model = svc.request_json("GET", path, timeout=2.0).get("model") or {}
        except svc.IvyeaAgentError:
            return tuning.Options()
        levels = tuple(x for x in tuning.BASIC if x in (model.get("reasoning_levels") or []))
        if levels and task:
            binary = locate.find(self.id)
            if not binary or "--effort" not in chat_help(binary):
                levels = ()
        return tuning.Options(levels, str(model.get("model") or ""))

    def capabilities(self) -> Capabilities:
        return _CAPS

    def detect(self) -> Detection:
        from app.services import ivyea_agent_service as svc

        from . import locate
        from .ivyea_cli import has_trusted_data_source
        path = locate.find("ivyea") or ""
        det = Detection(id=self.id, label=self.label, installed=bool(path), path=path, capabilities=_CAPS,
                        settings_panel="ivyea-agent")
        try:
            st = svc.availability()
            # 老用户只配过「全局兜底」：把那套账号补给主脑（只发生一次，补完重读）
            if svc.adopt_legacy_brain(st):
                st = svc.availability()
        except Exception as exc:  # noqa: BLE001
            logger.debug("ivyea availability 失败（旁路）", exc_info=True)
            st = {"available": False, "error": str(exc)}
        health = st.get("health") if isinstance(st.get("health"), dict) else {}
        model = health.get("model") if isinstance(health.get("model"), dict) else {}
        det.version = str(health.get("version") or "") or (locate.version(path) if path else "")
        det.model = str(model.get("model") or "")
        det.provider = str(model.get("label") or model.get("provider") or "")
        key_missing = str(model.get("key_status") or "").startswith("missing")
        det.logged_in = bool(det.model) and not key_missing if st.get("available") else None
        det.installed = det.installed or bool(st.get("available"))
        last = health.get("model_health") if isinstance(health.get("model_health"), dict) else None
        if last and last.get("ok") is False:
            det.last_call = {"ok": False, "error": str(last.get("error") or last.get("label") or "最近一次调用失败"),
                             "kind": _CALL_KINDS.get(str(last.get("kind") or ""), "")}
        elif last:
            det.last_call = {"ok": True, "error": "", "kind": ""}
        if not st.get("available"):
            det.problem = "IvyeaAgent 服务没连上" + (f"：{str(st.get('error'))[:160]}" if st.get("error") else "")
            det.fix = "系统配置 → IvyeaAgent 设置 → 服务"
            # ops 这边填过主脑 = 坏了（服务没起来）；一项没填 = 还没配，不算坏
            det.problem_kind = "network" if self._brain_configured_in_ops() else "setup"
        elif not det.model:
            det.problem, det.problem_kind = "IvyeaAgent 还没配主脑模型", "setup"
            det.fix = "系统配置 → IvyeaAgent 设置 → 模型"
        elif key_missing:
            det.problem, det.problem_kind = "IvyeaAgent 主脑缺 API Key", "setup"
            det.fix = "系统配置 → IvyeaAgent 设置 → 模型"
        det.ready = not det.problem
        if det.ready and not has_trusted_data_source():
            det.notice = ("没有免审批（trusted）的数据源 MCP：审计抓不到真实页面 / 评论数据，会写成推断版。"
                          "用 `ivyea mcp add` 配一个数据源并选「信任 / 免审批」。")
        return det

    @staticmethod
    def _brain_configured_in_ops() -> bool:
        try:
            from app.core import hub_settings
            cfg = hub_settings.load()
            return bool(str(cfg.get("ivyea_agent_provider") or cfg.get("ivyea_agent_api_key") or "").strip())
        except Exception:  # noqa: BLE001
            return False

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

    def vision_refresh(self) -> None:
        """顶掉看图链的 5 秒缓存（「重新检测」要真的重测）。"""
        self.vision_chain(fresh=True)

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
            **({"reasoning_effort": req.reasoning_effort} if req.reasoning_effort else {}),
        }
        got, final_text, closed = False, "", False
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(req.timeout, connect=30)) as client:
                async for event, data in _sse(client, url, payload, headers):
                    if req.isolated and (event.startswith("tool") or event in ("approval", "permission", "ask")
                                         or (closed and event in ("token", "final"))):
                        raise AgentError(self.id, "隔离文字响应包含意外事件", kind="unconfirmed")
                    if event == "token":
                        text = str(data.get("text") or "")
                        if text:
                            got = True
                            yield text
                    elif event == "final":
                        closed = True
                        final_text = str(data.get("text") or "")
        except httpx.HTTPError as exc:
            raise AgentError("ivyea", f"IvyeaAgent 连接中断：{type(exc).__name__} {exc}") from exc
        if req.isolated and not closed:
            raise AgentError(self.id, "IvyeaAgent 未交回完整终帧", kind="unconfirmed")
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
            "inject_retrieval": req.retrieval,
            "system": "\n\n".join(x for x in (req.system.strip(), _TOOLS_HINT) if x),
        }
        if req.reasoning_effort:
            payload["reasoning_effort"] = req.reasoning_effort
        if req.goal_mode:
            payload["goal_mode"] = True
        if req.builtin_skill:
            payload["skill"] = req.builtin_skill
        streamed: list[str] = []
        final_text, session_id = "", ""
        final_messages: list[dict] = []
        states: dict[str, str] = {}
        names: dict[str, str] = {}
        confirmed = False
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(req.timeout, connect=30)) as client:
                async for event, data in _sse(client, url, payload, headers):
                    if not session_id and data.get("session_id"):
                        session_id = str(data["session_id"])
                    if event == "token":
                        text = str(data.get("text") or "")
                        streamed.append(text)
                        report_progress(req.on_progress, "text", text)
                    elif event == "step":
                        key = str(data.get("id") or "")
                        status = str(data.get("status") or "unknown")
                        if data.get("name") or data.get("tool"):
                            names[key] = str(data.get("name") or data.get("tool"))
                        states[key] = status if states.get(key) in (None, "running", status) else "unknown"
                        steps.relay(req.on_progress, _serve_step(data), cwd=req.cwd or "")
                    elif event == "cancelled":
                        raise AgentError("ivyea", "任务已取消，请核对已提交的操作", kind="unconfirmed")
                    elif event == "final":
                        from app.services.agent_backends.receipts import final_state
                        final_text = str(data.get("text") or "")
                        confirmed = final_state({**data, "text": final_text or "".join(streamed)}, states, names) == "done"
                        if isinstance(data.get("messages"), list):
                            final_messages = data["messages"]
        except asyncio.CancelledError:
            # 断开连接不等于停：serve 断开后照跑（断链续跑是它的设计）。要它真停得调停止接口。
            if session_id:
                await asyncio.shield(asyncio.to_thread(self._cancel_session, session_id))
            raise
        except AgentError as exc:
            if states:
                raise AgentError("ivyea", "已调用工具，结果未确认，请先核对回执", kind="unconfirmed") from exc
            raise
        except httpx.HTTPError as exc:
            raise AgentError("ivyea", "连接中断，请先核对回执", kind="unconfirmed") from exc
        if not confirmed:
            raise AgentError("ivyea", "执行未确认成功，请先核对历史或工具回执", kind="unconfirmed")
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

    @staticmethod
    def _cancel_session(session_id: str) -> None:
        from app.services import ivyea_agent_service as svc
        try:
            svc.chat_cancel({"session_id": session_id})
        except Exception:  # noqa: BLE001 —— 老 serve 没这个端点：连接已经断了，只能到此为止
            logger.warning("叫 IvyeaAgent 停止会话 %s 失败", session_id, exc_info=True)

    async def _run_task_cli(self, req: TaskRequest) -> TaskResult:
        """要在某个目录里改文件（自动修复）：serve 没有工作目录概念，走 ``ivyea chat -p``。"""
        from . import locate
        from .cli_stream import CliRun, build_env
        from .ivyea_cli import StreamJsonParser, chat_help, permission_args, stream_json_supported
        binary = locate.find("ivyea")
        if not binary:
            raise AgentError("ivyea", "没找到 ivyea 命令", kind="unavailable")
        system = "\n\n".join(x for x in (req.system.strip(), _TOOLS_HINT) if x)
        prompt = f"{system}\n\n{req.prompt}"
        if req.builtin_skill:
            prompt = f"（这次任务对应内置技能 {req.builtin_skill}，先按它的流程做。）\n\n{prompt}"
        argv = [binary, "chat", "-p", prompt, *await asyncio.to_thread(permission_args, binary, write=req.write)]
        argv += tuning.effort_args(req)
        if req.goal_mode and "--goal" in (await asyncio.to_thread(chat_help, binary)).split():
            argv.append("--goal")
        structured = await asyncio.to_thread(stream_json_supported, binary)
        if structured:
            argv += ["--output-format", "stream-json"]
        run = CliRun(self.id, self.label, argv, env=build_env(binary), cwd=req.cwd, timeout=req.timeout)
        parser = StreamJsonParser()
        raw: list[str] = []
        async for line in run.lines():
            raw.append(line)
            seen, progress = len(parser.events), parser.progress
            parser.feed(line + "\n")
            for ev in parser.events[seen:]:
                if ev.get("type") == "text":
                    report_progress(req.on_progress, "text", str(ev.get("text") or "") + "\n\n")
            if parser.progress != progress:
                report_progress(req.on_progress, "step", parser.progress)
            if not structured:
                report_progress(req.on_progress, "text", line + "\n")
        parser.close()
        result = parser.result_event
        if result is not None:
            subtype = result.get("subtype")
            if result.get("cancelled") or subtype == "cancelled":
                raise AgentError("ivyea", "任务已取消，请核对已提交的操作", kind="unconfirmed")
            if result.get("is_error") or result.get("error") or subtype not in (None, "success"):
                detail = result.get("error") or parser.final_text or run.stderr.strip() or "执行失败"
                raise AgentError("ivyea", f"IvyeaAgent 任务未确认（{subtype or 'error'}）：{str(detail)[:400]}。"
                                 "请先核对历史", kind="unconfirmed")
        if run.returncode not in (0, None):
            detail = run.stderr.strip()[-300:] or "进程异常结束"
            raise AgentError("ivyea", f"IvyeaAgent 任务未确认（退出码 {run.returncode}）：{detail}。请先核对历史",
                             kind="unconfirmed")
        if result is not None:
            return TaskResult(text=parser.final_text, session_id=parser.session_id, events=parser.events,
                              cost_cny=parser.cost_cny)
        # 只让旧版纯文本 CLI 回退到原文。中途断开的事件流不能当作业务结果。
        text = "\n".join(raw).strip()
        if structured or parser.saw_json or not text:
            detail = run.stderr.strip()[-300:] or "缺少完整的任务回执"
            raise AgentError("ivyea", f"IvyeaAgent 任务未确认：{detail}。请先核对历史", kind="unconfirmed")
        return TaskResult(text=text)

    # ── 知识库的家（KnowledgeHome）：实现在 ivyea_knowledge ────────────────
    def knowledge_online(self) -> bool:
        return ivyea_knowledge.online()

    def knowledge_offline(self) -> bool:
        return ivyea_knowledge.offline()

    def knowledge_label(self) -> str:
        return ivyea_knowledge.label()

    def knowledge_stream(self, question: str, session_id: str = "") -> AsyncIterator[KnowledgeFrame]:
        return ivyea_knowledge.stream(question, session_id)

    def knowledge_offline_stream(self, prompt: str, *, timeout: float) -> AsyncIterator[KnowledgeFrame]:
        return ivyea_knowledge.offline_stream(prompt, timeout=timeout)

    def knowledge_answer(self, question: str) -> str:
        return ivyea_knowledge.answer(question)
