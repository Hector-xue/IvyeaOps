"""IvyeaAgent integration endpoints for IvyeaOps."""
from __future__ import annotations

import asyncio

import logging
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import quote
from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from app.core.security import require_user, require_user_info, require_admin
from app.services import agent_mcp
from app.services import console_sessions
from app.services import ivyea_agent_service as svc
from app.services import ivyea_ops_tools
from app.services import file_preview as _file_preview
from app.services.agent_console import (
    _host_capabilities,
    CodeBundleBody,
    CodeApplyLoopBody,
    ServiceStartBody,
    ServiceStopBody,
    ServiceAutostartBody,
    ProviderProbeBody,
    ModelCatalogBody,
    ChatBody,
    ChatSessionCreateBody,
    KnowledgeUpdateBody,
    KnowledgeUploadApplyBody,
    KnowledgeImportDirectoryBody,
    KnowledgeReviewBody,
    KnowledgeVersionRollbackBody,
    KnowledgeChangeDraftBody,
    KnowledgeChangeApplyBody,
    KnowledgeSyncBody,
    OpsToolsListBody,
    OpsToolCallBody,
    OpsToolPrepareBody,
    _call,
    _payload,
    _UPGRADE_STATE,
    _tee_session_events,
    _tee_files_only,
    _resolve_workspace,
    ChatPermissionBody,
    ChatRewindBody,
    ChatInjectBody,
    ChatQuestionBody,
    ChatCancelBody,
    _principal_info,
    ConsoleSessionPatch,
    ConsoleWorkspaceBody,
    ConsoleImportBody,
    ConsolePresetBody,
    _INLINE_MIME,
    _owned_file,
    VisionDescribeBody,
    AgentMCPBody,
    MemoryWriteBody,
    MemoryNameBody,
    MemoryIrrelevantBody,
    MemoryCoreBody,
    MemoryPruneBody,
    AuthActionBody,
    _checked_auth_provider,
    _SESSION_FILE_MAX_BYTES,
    _bridge_ctx,
)


from app.services.capabilities.receipts import OpsToolResultBody, OpsToolTaskBody
from app.routers import _sse
from app.services import agent_console as _svc
from app.services.console_bridge import store as _ext_store
from app.services.console_bridge import turns as _bridge

logger = logging.getLogger("ivyea.routers.ivyea_agent")


def _bridge_base_url(request: Request) -> str:
    import os
    configured = (os.getenv("IVYEA_OPS_BRIDGE_URL") or "").strip()
    if configured:
        return configured.rstrip("/")
    # agent 就在本机时走回环，不绕公网域名：绕出去那一跳的 nginx 有 300 秒读超时，
    # 报告还在跑、连接先断了。uvicorn 的 scope["server"] 是真实监听地址，不受反代影响。
    server = request.scope.get("server") if hasattr(request, "scope") else None
    local = svc.is_loopback() and server and len(server) == 2 and server[1]
    if local and str(server[0]) in ("127.0.0.1", "::1", "0.0.0.0", "::"):
        host = "[::1]" if str(server[0]) == "::1" else "127.0.0.1"
        return f"http://{host}:{server[1]}/api/ivyea-agent-bridge"
    return str(request.base_url).rstrip("/") + "/api/ivyea-agent-bridge"


def _with_ops_bridge(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    payload = dict(payload)
    if payload.get("reasoning_effort"):
        from app.services.agent_backends import registry, tuning
        opts = tuning.options(registry.builtin(), str(payload.get("model") or ""))
        if payload["reasoning_effort"] == "adaptive":
            payload["reasoning_effort"] = tuning.difficulty(str(payload.get("message") or ""),
                                                            **tuning.chat_signals(payload))[0]
        if payload["reasoning_effort"] not in opts.levels:
            raise HTTPException(status_code=400, detail="当前主脑或服务版本不支持这个推理档位，请重新选择。")
    payload["ops_bridge"] = {
        "base_url": _bridge_base_url(request),
        "token": ivyea_ops_tools.issue_bridge_token(
            ivyea_ops_tools.mode_from_payload(payload)),
        "version": 2,
    }
    ctx = payload.get("ops_context")
    if not isinstance(ctx, dict):
        ctx = {}
        payload["ops_context"] = ctx
    # **把这台机器上真正配好的能力如实告诉 agent。**
    #
    # 起因：用户在任务台说"帮我生成一张主图"，agent 回了一句"我目前没有图像生成
    # 能力"—— 而这台机器上生图链路早就配好了（系统配置 → AI 生图）。板块工具要靠
    # agent 主动调 ivyea_ops_list_tools 才发现得了，而没有任何东西提示它去查，
    # 它就直接下了否定结论。
    #
    # 只报**当前真的可用**的（读配置，不写死）—— 报一个没配 key 的能力，
    # 换来的是 agent 兴冲冲调用然后失败，比不报更糟。
    ctx.setdefault("host_capabilities", _host_capabilities())
    return payload


router = APIRouter(dependencies=[Depends(require_user)])
bridge_router = APIRouter()


@router.get("/status")
def status() -> dict[str, Any]:
    return svc.ensure_available()


@router.get("/version")
def agent_version() -> dict[str, Any]:
    """IvyeaAgent 版本卡片：当前版本 + GitHub 最新版 + 是否有更新（供系统配置显示/更新按钮）。
    frozen=True 时 IvyeaAgent 是打包进 IvyeaOpsServer.exe 的、随 IvyeaOps 一起更新（无法独立升级）。
    latest_known=False 表示这次没能连上 GitHub 查到最新版（别当成"已是最新"，要提示无法检查）。"""
    return _svc.agent_version()


@router.post("/upgrade")
def upgrade(_admin: str = Depends(require_admin)) -> dict[str, Any]:
    """Start a background IvyeaAgent upgrade (pip -U from git + serve restart) and
    return immediately. The UI polls /ivyea-agent/upgrade/progress for a progress
    bar — no more blocking the request until a slow pip times out."""
    return _svc.upgrade()


@router.get("/upgrade/progress")
def upgrade_progress(_admin: str = Depends(require_admin)) -> dict[str, Any]:
    return dict(_UPGRADE_STATE)


@router.get("/bootstrap")
def bootstrap() -> dict[str, Any]:
    return _call(svc.bootstrap)


@router.get("/manifest")
def manifest() -> dict[str, Any]:
    return _call(svc.manifest)


@router.post("/chat")
def chat(body: ChatBody, request: Request,
         user: str = Depends(require_user)) -> dict[str, Any]:
    if _bridge.handles(body.session_id):
        # 一次性的纯文本小活仍返回原有字段，也要把不落盘要求交给适配器。
        if not (body.use_tools or body.persist or body.session_id or body.model
                or body.reasoning_effort or body.attachments):
            result = _svc.external_chat(body, user)
            if not result.get("ok"):
                raise HTTPException(status_code=502, detail=result.get("detail") or "没有收到回复")
            return {"ok": True, "text": result["text"]}
        return _svc.external_chat(body, user)
    payload, _ = _resolve_workspace(body, user)
    return _call(svc.chat, _with_ops_bridge(payload, request))


@router.post("/chat/stream")
def chat_stream(body: ChatBody, request: Request,
                user: str = Depends(require_user)) -> StreamingResponse:
    if _bridge.handles(body.session_id):
        # 全局智能体不是 IvyeaAgent（或续一条外部智能体的会话）：ops 自己跑，见 services/console_bridge
        return _sse.streaming_response(_sse.encode_named(_svc.external_chat_stream(body, user)))
    status = svc.ensure_available()
    if not status.get("available"):
        raise HTTPException(status_code=503, detail=f"IvyeaAgent 不可用：{status.get('error') or '服务未连接'}")
    payload, ws_name = _resolve_workspace(body, user)
    return StreamingResponse(
        _tee_session_events(
            svc.chat_stream(_with_ops_bridge(payload, request)),
            user, ws_name, body.source, body.persist,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/chat/permission")
def chat_permission(body: ChatPermissionBody,
                    user: str = Depends(require_user)) -> dict[str, Any]:
    """回送一次写操作审批决策，解开 agent 侧阻塞的那一步。"""
    return _svc.chat_permission(body=body, user=user)


@router.post("/chat/rewind")
def chat_rewind(body: ChatRewindBody,
                info: dict[str, Any] = Depends(require_user_info)) -> dict[str, Any]:
    """回到某一轮之前：对话截断，这之后 Agent 改过的文件恢复原样。"""
    return _svc.chat_rewind(body=body, info=info)


@router.post("/chat/inject")
def chat_inject(body: ChatInjectBody,
                info: dict[str, Any] = Depends(require_user_info)) -> dict[str, Any]:
    """把一条追加指令送进这条会话**正在跑的那一轮**。

    这是"任务跑起来之后还能补一句"的落点：agent 在两个工具步之间把它作为一条
    真实的用户消息插进当前上下文，模型下一步就看得见。

    没有活轮时回 `accepted: false`（不是错误）—— 前端据此把这句话当成下一轮发出去。
    """
    return _svc.chat_inject(body=body, info=info)


@router.post("/chat/question")
def chat_question(body: ChatQuestionBody,
                  info: dict[str, Any] = Depends(require_user_info)) -> dict[str, Any]:
    """回送一次选项卡的选择。

    **归属按会话判，不按内存里的 request_id 登记表判。** 那张表是给写操作审批用的：
    批准一次真实写入必须认准"按下确认的就是发起这轮的人"，所以它宁可严格到 ops
    一重启就全部失效。选项卡不是写操作，用同一套的代价是：ops 重启之后，用户面前
    那张卡片就点不动了（agent 那边还老老实实等着人选），只能干等五分钟超时。

    会话归属是落在库里的，重启还在；而"这张卡还有效吗"本来就该由 agent 说了算
    （它超时之后自己按推荐项继续，回 404）。两边各管各的那一半。
    """
    return _svc.chat_question(body=body, info=info)


@router.post("/chat/cancel")
def chat_cancel(body: ChatCancelBody,
                info: dict[str, Any] = Depends(require_user_info)) -> dict[str, Any]:
    """真的停掉这条会话正在跑的那一轮。

    此前任务台的「停止」只是前端 abort 掉自己那条事件流 —— 轮次在 agent 那边照跑、
    照烧 token。用户的原话："有的任务不想做了却无法终止，难道要一直烧 token 吗"。

    这里让它真停：agent 在模型流的下一个事件或下一个工具步边界收摊，已经跑出来的
    正文和执行过程照常落盘。正在执行中的那一个工具调用不会被打断（写文件、跑命令
    中途砸断只会留下半个现场）。
    """
    return _svc.chat_cancel(body=body, info=info)


@router.get("/chat/live-sessions")
def chat_live_sessions(info: dict[str, Any] = Depends(require_user_info)) -> dict[str, Any]:
    """此刻真的有一轮在跑的会话（只回你自己的）。左栏的闪烁标记读它。

    agent 不在或版本太老时回 `available: false` 而不是空列表：**"问不到"不等于
    "没有在跑的"**，前端据此不显示标记，而不是把正在执行的会话画成已停。
    """
    return _svc.chat_live_sessions(info=info)


@router.get("/chat/sessions")
def chat_sessions(limit: int = Query(20, ge=1, le=100)) -> dict[str, Any]:
    return _call(svc.chat_sessions, limit)


@router.get("/chat/sessions/{session_id}")
def chat_session(session_id: str,
                 turns: int = Query(8, ge=1, le=100),
                 before: int | None = Query(None, ge=0),
                 info: dict[str, Any] = Depends(require_user_info)) -> dict[str, Any]:
    """历史会话详情，**按轮**分页。

    按条分页是这个板块吃过的亏：一次提问能产生几十条消息，按条切必然把用户自己
    发的那句话挤出窗口（agent 侧此前固定末 30 条，413 条消息的会话刷新后 15 次
    提问只剩 1 次）。before 是"从第几轮往前取"，翻更早的对话时传上一页的 from。
    """
    if _ext_store.is_external(session_id):
        return _svc.external_session_detail(session_id, turns, before, info)
    return _call(svc.chat_session, session_id, turns, before)


@router.get("/chat/sessions/{session_id}/live")
def chat_session_live(session_id: str,
                      from_seq: int = Query(0, alias="from", ge=0),
                      info: dict[str, Any] = Depends(require_user_info)) -> StreamingResponse:
    """订阅这条会话正在跑的那一轮。

    任务台切走再切回来、刷新、甚至换台机器打开同一条会话，都从这里把执行过程接上
    —— 此前那份进度只活在发起它的那个标签页的内存里，页面一卸载就没了，用户看到的
    是"只剩自己发的那句话，后台明明在跑却什么都看不到"。

    **要鉴权**：这条流里跑的是整轮对话的正文和执行细节。
    """
    principal, is_admin = _principal_info(info)
    if not console_sessions.can_access(session_id, principal, is_admin):
        raise HTTPException(status_code=403, detail="这条会话不属于你")
    if _ext_store.is_external(session_id):
        # 外部智能体的轮次没有可回放的活轮日志：404 让前端退回「等落盘的回答」
        raise HTTPException(status_code=404, detail="外部智能体的会话不支持接进活轮")
    return StreamingResponse(
        # 记产物：发起那一轮的标签页可能早关了，那条 tee 已经停了（见 _tee_files_only）
        _tee_files_only(svc.chat_session_live(session_id, from_seq), principal),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.delete("/chat/sessions/{session_id}")
def chat_session_delete(session_id: str) -> dict[str, Any]:
    return _call(svc.chat_session_delete, session_id)


@router.post("/chat/sessions")
def chat_create(body: ChatSessionCreateBody) -> dict[str, Any]:
    return _call(svc.chat_create, _payload(body))


@router.get("/skills")
def skills() -> dict[str, Any]:
    return _call(svc.skills)


@router.get("/skills/search")
def skills_search(
    q: str = Query("", max_length=1000),
    limit: int = Query(8, ge=1, le=50),
) -> dict[str, Any]:
    return _svc.skills_search(q=q, limit=limit)


@router.get("/console/agent")
async def console_agent(
    session_id: Annotated[str, Query(max_length=200)] = "",
    model: Annotated[str, Query(max_length=200)] = "",
    _user: str = Depends(require_user),
) -> dict[str, Any]:
    """任务台模型位：这条会话（空 = 新开的任务）由谁跑、显示成什么、能不能逐轮选模型
    （见 global_agent.console_brief）。"""
    from app.services import global_agent
    return await asyncio.to_thread(global_agent.console_brief, session_id, model, principal=_user)


# 用 Annotated 而不是 `x: str = Query("")`：后者的**默认值是 Query 对象本身**，
# 直接调用这个函数（测试就是这么调的）会把它原样传下去，然后在 SQL 绑定处炸成
# "unsupported type"。踩过两次 —— 每加一个查询参数就连坐一批测试。
@router.get("/console/sessions")
def console_session_list(
    workspace: Annotated[str, Query(max_length=120)] = "",
    source: Annotated[str, Query(max_length=20)] = "",
    q: Annotated[str, Query(max_length=120)] = "",
    offset: Annotated[int, Query(ge=0, le=5000)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 60,
    info: dict[str, Any] = Depends(require_user_info),
) -> dict[str, Any]:
    """任务台左栏的会话列表：agent 那边的正文摘要 + ops 这边的归属/工作区/自定义标题。

    **按归属过滤**：agent 的会话库是整机共享的，原样端出来等于把同事的对话摆在
    每个人眼前。管理员看全部（那是他自己的机器），普通用户只看自己开的；
    索引里没有的历史会话对普通用户不可见。

    **搜索和分页都在服务端**：左栏一次只显示一页，纯前端过滤只能过滤"已经拿到的
    那一页"，搜早期的会话会一无所获 —— 那比没有搜索更糟，因为它看着像是真的没有。
    """
    return _svc.console_session_list(info=info, workspace=workspace, source=source, q=q, offset=offset, limit=limit)


@router.patch("/console/sessions/{session_id}")
def console_session_patch(session_id: str, body: ConsoleSessionPatch,
                          info: dict[str, Any] = Depends(require_user_info)) -> dict[str, Any]:
    return _svc.console_session_patch(session_id=session_id, body=body, info=info)


@router.delete("/console/sessions/{session_id}")
def console_session_delete(session_id: str,
                           info: dict[str, Any] = Depends(require_user_info)) -> dict[str, Any]:
    """删会话：先删 agent 那边的正文，再清掉索引。"""
    return _svc.console_session_delete(session_id=session_id, info=info)


@router.post("/console/sessions/import")
def console_session_import(body: ConsoleImportBody,
                           info: dict[str, Any] = Depends(require_user_info)) -> dict[str, Any]:
    """把外部会话搬进 agent 的会话库（不跑模型，只落盘）。

    **幂等**靠 id 前缀做到：同一条来源会话每次都算出同一个 agent id，
    agent 的 import 是按 id 覆盖写 —— 重复导入是覆盖，不会生出第二条。
    所以浏览器上重复点、或者两个标签页同时点，结果都一样。

    前缀还顺带把导入来的 id 和 agent 自己生成的（时间戳-毫秒-随机）分开，
    互相撞不上。
    """
    return _svc.console_session_import(body=body, info=info)


@router.get("/console/approvals/pending")
def console_pending_approvals(info: dict[str, Any] = Depends(require_user_info)) -> dict[str, Any]:
    """我名下所有还没决定的审批，跨会话。

    这是"手机上点同意/拒绝"的入口。按会话查的那个接口在手机上用不了 ——
    要先知道是哪个会话、点进去、再在长对话里找到那张卡片。

    **只返回自己的**：principal 直接取自会话身份，不接受查询参数指定别人。
    """
    return _svc.console_pending_approvals(info=info)


@router.get("/console/sessions/{session_id}/approvals")
def console_session_approvals(session_id: str,
                              info: dict[str, Any] = Depends(require_user_info)) -> dict[str, Any]:
    """一条会话的审批留痕。刷新页面、隔天回来翻，记录都还在。"""
    return _svc.console_session_approvals(session_id=session_id, info=info)


@router.get("/console/sessions/{session_id}/files")
def console_session_files(session_id: str,
                          info: dict[str, Any] = Depends(require_user_info)) -> dict[str, Any]:
    """这条会话产出过的文件。刷新、隔天回来都还在 —— 索引落在服务端。"""
    return _svc.console_session_files(session_id=session_id, info=info)


@router.get("/console/files/{file_id}/text")
def console_file_text(file_id: str,
                      info: dict[str, Any] = Depends(require_user_info)) -> dict[str, Any]:
    """预览用的文本。**不做任何渲染**，只把字节按 utf-8 解出来交给前端。

    HTML 也走这条路（而不是 inline 一个 text/html 响应）：前端拿到的是字符串，
    塞进 sandbox iframe 的 srcdoc 里渲染，脚本一行都跑不了。
    """
    return _svc.console_file_text(file_id=file_id, info=info)


@router.get("/console/files/{file_id}/raw")
def console_file_raw(file_id: str, download: int = Query(1),
                     info: dict[str, Any] = Depends(require_user_info)) -> FileResponse:
    """把文件本体给出去。

    `download=1`（默认）→ `octet-stream + attachment`，浏览器只会存盘。
    `download=0` → 只对图片 / PDF inline，其余一律退回强制下载：
    **不在自己的域上打开来路不明的内容**（和 assistant 的 session-file 同一条规矩）。
    """
    row = _owned_file(file_id, info)
    path = Path(str(row.get("path") or ""))
    if not path.is_file():
        raise HTTPException(status_code=404, detail="文件已不在磁盘上")
    name = str(row.get("name") or path.name)
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    inline_mime = _INLINE_MIME.get(ext) if not download else None
    if inline_mime:
        return FileResponse(
            path, media_type=inline_mime,
            headers={
                # 沙箱化 + nosniff：即便哪天误放行了一个能执行的类型，它也跑不了脚本、拿不到同源身份
                # （头的内容只在 file_preview.INLINE_HEADERS 定一份，Bot 的产出下载共用）。
                **_file_preview.INLINE_HEADERS,
                "Content-Disposition": f"inline; filename*=UTF-8''{quote(name)}",
            },
        )
    return FileResponse(path, media_type="application/octet-stream",
                        filename=Path(name).name[:200] or path.name)


@router.get("/console/presets")
def console_preset_list(info: dict[str, Any] = Depends(require_user_info)) -> dict[str, Any]:
    return _svc.console_preset_list(info=info)


@router.post("/console/presets")
def console_preset_save(body: ConsolePresetBody,
                        info: dict[str, Any] = Depends(require_user_info)) -> dict[str, Any]:
    return _svc.console_preset_save(body=body, info=info)


@router.delete("/console/presets/{name}")
def console_preset_delete(name: str,
                          info: dict[str, Any] = Depends(require_user_info)) -> dict[str, Any]:
    return _svc.console_preset_delete(name=name, info=info)


@router.get("/console/workspaces")
def console_workspace_list(info: dict[str, Any] = Depends(require_user_info)) -> dict[str, Any]:
    return _svc.console_workspace_list(info=info)


@router.post("/console/workspaces")
def console_workspace_create(body: ConsoleWorkspaceBody,
                             info: dict[str, Any] = Depends(require_user_info)) -> dict[str, Any]:
    return _svc.console_workspace_create(body=body, info=info)


@router.delete("/console/workspaces/{name}")
def console_workspace_delete(name: str,
                             info: dict[str, Any] = Depends(require_user_info)) -> dict[str, Any]:
    return _svc.console_workspace_delete(name=name, info=info)


@router.post("/vision/describe")
async def vision_describe(body: VisionDescribeBody,
                          _user: str = Depends(require_user)) -> dict[str, Any]:
    """把图片读成文字 —— 任务台的"贴图"靠它。

    为什么在 ops 这边读而不是把图直接丢给 agent：ops 这边的视觉链（系统配置里的
    vision_*）是 Listing、技能商店一直在用的那条，配没配、好不好使有据可依；
    agent 侧另有一条自己的三档降级链（主脑直读 / 视觉旁路 / 本地 CV 度量），
    两条链的配置互相独立，用户机器上很可能只配了一边。合并成一条是另一个决定，
    见 ADR-0020，别顺手在这里改。

    代价要说清楚：Agent 拿到的是**图片的描述**而不是图片本身，精细看图会有损耗。
    读出来的文字走 chat 的 `attachments` 字段（不是 `system`）—— 理由同见 ADR-0020。
    """
    return await _svc.vision_describe(body=body)


@router.get("/mcp/servers")
def agent_mcp_servers() -> dict[str, Any]:
    """agent 的 MCP 注册表 + Claude Code 的（只读）。

    两套注册表长期被混为一谈：ops 原有的 /api/mcp/servers 管的是 Claude 的
    ~/.claude.json，管不到 agent —— 而真正决定「工作台里的 Agent 能连哪些数据源」
    的是 ~/.ivyea/mcp.json。这里一次把两边都摆出来，分区展示。
    """
    return {
        "ok": True,
        "servers": agent_mcp.list_servers(),
        "claude_servers": agent_mcp.claude_servers(),
        "managed": sorted(agent_mcp.MANAGED_SERVERS),
    }


@router.get("/memory/list")
def memory_list(scope: str = "", include_expired: bool = False,
                _user: str = Depends(require_user)) -> dict[str, Any]:
    return _call(svc.request_json, "GET",
                 f"/v1/memory/list?scope={quote(scope)}"
                 f"&include_expired={'1' if include_expired else '0'}")


@router.get("/memory/get")
def memory_get(name: str, category: str = "",
               _user: str = Depends(require_user)) -> dict[str, Any]:
    return _call(svc.request_json, "GET",
                 f"/v1/memory/get?name={quote(name)}&category={quote(category)}")


@router.get("/memory/history")
def memory_history(name: str, category: str = "",
                   _user: str = Depends(require_user)) -> dict[str, Any]:
    return _call(svc.request_json, "GET",
                 f"/v1/memory/history?name={quote(name)}&category={quote(category)}")


@router.get("/memory/pending")
def memory_pending(_user: str = Depends(require_user)) -> dict[str, Any]:
    return _call(svc.request_json, "GET", "/v1/memory/pending")


@router.get("/memory/stats")
def memory_stats(_user: str = Depends(require_user)) -> dict[str, Any]:
    return _call(svc.request_json, "GET", "/v1/memory/stats")


@router.get("/memory/core")
def memory_core(block: str = "", _user: str = Depends(require_user)) -> dict[str, Any]:
    return _call(svc.request_json, "GET", f"/v1/memory/core?block={quote(block)}")


@router.get("/memory/episodes")
def memory_episodes(query: str = "", limit: int = 30,
                    _user: str = Depends(require_user)) -> dict[str, Any]:
    return _call(svc.request_json, "GET",
                 f"/v1/memory/episodes?query={quote(query)}&limit={int(limit)}")


@router.post("/memory/write")
def memory_write(body: MemoryWriteBody,
                 _admin: str = Depends(require_admin)) -> dict[str, Any]:
    """人工增改删。写进去的会被标成"用户亲口说的"（满置信），
    而且从此 agent 的反思不许再改它。"""
    return _call(svc.request_json, "POST", "/v1/memory/write", _payload(body))


@router.post("/memory/confirm")
def memory_confirm(body: MemoryNameBody,
                   _admin: str = Depends(require_admin)) -> dict[str, Any]:
    """确认一条推断。这是**唯一**能让置信度越过"不确定线"的路径 ——
    自动攒够观察次数也只是转正，仍然标着推断。"""
    return _call(svc.request_json, "POST", "/v1/memory/confirm", _payload(body))


@router.post("/memory/reject")
def memory_reject(body: MemoryNameBody,
                  _admin: str = Depends(require_admin)) -> dict[str, Any]:
    return _call(svc.request_json, "POST", "/v1/memory/reject", _payload(body))


@router.post("/memory/irrelevant")
def memory_irrelevant(body: MemoryIrrelevantBody,
                      _admin: str = Depends(require_admin)) -> dict[str, Any]:
    """「这条跟我问的没关系」。

    界面上每轮都画着"回忆了哪几条"，顺手点一下的成本几乎为零 —— 这是误召唯一
    可持续的发现渠道。agent 那边会扣掉那次不该记的命中，并按次数在遗忘打分里降权。
    """
    return _call(svc.request_json, "POST", "/v1/memory/irrelevant", _payload(body))


@router.post("/memory/core")
def memory_core_write(body: MemoryCoreBody,
                      _admin: str = Depends(require_admin)) -> dict[str, Any]:
    """改核心记忆。它每轮都进上下文，改错的影响面比普通记忆大得多。"""
    return _call(svc.request_json, "POST", "/v1/memory/core", _payload(body))


@router.post("/memory/reflect")
def memory_reflect(_admin: str = Depends(require_admin)) -> dict[str, Any]:
    return _call(svc.request_json, "POST", "/v1/memory/reflect", {"force": True})


@router.post("/memory/prune")
def memory_prune(body: MemoryPruneBody,
                 _admin: str = Depends(require_admin)) -> dict[str, Any]:
    """清理过期对话记录。**不可逆**，所以默认 dry_run，且 agent 侧首次真删前会备份 DB。"""
    return _call(svc.request_json, "POST", "/v1/memory/prune", _payload(body))


@router.post("/mcp/servers")
def agent_mcp_upsert(body: AgentMCPBody, _admin: str = Depends(require_admin)) -> dict[str, Any]:
    """新增/更新一台 MCP 服务器。

    仅管理员：stdio 型的 command 会被 agent 拿去起进程，等于赋予执行能力。
    """
    return _svc.agent_mcp_upsert(body=body)


@router.delete("/mcp/servers/{name}")
def agent_mcp_delete(name: str, _admin: str = Depends(require_admin)) -> dict[str, Any]:
    return _svc.agent_mcp_delete(name=name)


@router.get("/model/providers")
def model_providers() -> dict[str, Any]:
    return _call(svc.model_providers)


@router.get("/model/providers/{provider_id}/models")
def provider_models(provider_id: str, refresh: bool = False) -> dict[str, Any]:
    return _call(svc.provider_models, provider_id, refresh)


@router.get("/auth")
def auth_status(_admin: str = Depends(require_admin)) -> dict[str, Any]:
    return _call(svc.auth_status)


@router.post("/auth/{provider_id}/start")
def auth_start(provider_id: str, _admin: str = Depends(require_admin)) -> dict[str, Any]:
    return _call(svc.auth_start, _checked_auth_provider(provider_id))


@router.post("/auth/{provider_id}/poll")
def auth_poll(provider_id: str, body: AuthActionBody,
              _admin: str = Depends(require_admin)) -> dict[str, Any]:
    return _call(svc.auth_poll, _checked_auth_provider(provider_id), body.session)


@router.post("/auth/{provider_id}/complete")
def auth_complete(provider_id: str, body: AuthActionBody,
                  _admin: str = Depends(require_admin)) -> dict[str, Any]:
    return _call(svc.auth_complete, _checked_auth_provider(provider_id), body.session, body.value)


@router.post("/auth/{provider_id}/logout")
def auth_logout(provider_id: str, _admin: str = Depends(require_admin)) -> dict[str, Any]:
    return _call(svc.auth_logout, _checked_auth_provider(provider_id))


@router.post("/model/catalog")
def model_catalog(body: ModelCatalogBody) -> dict[str, Any]:
    return _call(svc.model_catalog, _payload(body))


@router.post("/model/providers/{provider_id}/probe")
def provider_probe(provider_id: str, body: ProviderProbeBody) -> dict[str, Any]:
    return _call(svc.provider_probe, provider_id, {"model": body.model, "timeout": body.timeout})


@router.get("/ops-tools")
def ops_tools(module: str = "", query: str = "") -> dict[str, Any]:
    # 界面只拿它画中文名和"要确认"标记，参数结构不下发（全量有十几万字符）
    return _svc.ops_tools(module=module, query=query)


@router.post("/ops-tools/call")
async def ops_tool_call(body: OpsToolCallBody) -> dict[str, Any]:
    return await ivyea_ops_tools.call_tool(body.name, body.arguments)


@router.get("/retrieval/status")
def retrieval_status() -> dict[str, Any]:
    return _call(svc.retrieval_status)


@router.get("/retrieval/embeddings")
def retrieval_embeddings() -> dict[str, Any]:
    return _call(svc.retrieval_embeddings)


@router.post("/retrieval/sync")
def retrieval_sync() -> dict[str, Any]:
    return _call(svc.retrieval_sync)


@router.get("/knowledge/watchlist")
def knowledge_watchlist() -> dict[str, Any]:
    return _call(svc.knowledge_watchlist)


@router.get("/knowledge/governance")
def knowledge_governance() -> dict[str, Any]:
    return _call(svc.knowledge_governance)


@router.get("/knowledge/coverage")
def knowledge_coverage() -> dict[str, Any]:
    return _call(svc.knowledge_coverage)


@router.get("/knowledge/freshness")
def knowledge_freshness() -> dict[str, Any]:
    return _call(svc.knowledge_freshness)


@router.get("/knowledge/quality")
def knowledge_quality() -> dict[str, Any]:
    return _call(svc.knowledge_quality)


@router.get("/knowledge/changes")
def knowledge_changes(
    limit: int = Query(50, ge=1, le=500),
    status: str = Query(default="", pattern="^(|pending|approved|rejected|superseded)$"),
) -> dict[str, Any]:
    return _call(svc.knowledge_changes, limit, status)


@router.get("/knowledge/reviews")
def knowledge_reviews(
    limit: int = Query(100, ge=1, le=1000), event_id: str = Query(default="", max_length=120),
) -> dict[str, Any]:
    return _call(svc.knowledge_reviews, limit, event_id)


@router.get("/knowledge/publications")
def knowledge_publications(
    limit: int = Query(100, ge=1, le=1000), event_id: str = Query(default="", max_length=120),
) -> dict[str, Any]:
    return _call(svc.knowledge_publications, limit, event_id)


@router.get("/knowledge/versions")
def knowledge_versions(
    card_id: str = Query(default="", max_length=240), limit: int = Query(100, ge=1, le=1000),
) -> dict[str, Any]:
    return _call(svc.knowledge_versions, card_id, limit)


@router.get("/knowledge/evidence")
def knowledge_evidence(limit: int = Query(100, ge=1, le=1000)) -> dict[str, Any]:
    return _call(svc.knowledge_evidence, limit)


@router.get("/knowledge/evidence/schema")
def knowledge_evidence_schema() -> dict[str, Any]:
    return _call(svc.knowledge_evidence_schema)


@router.get("/knowledge/changes/{event_id}/packet")
def knowledge_change_packet(
    event_id: str, card_id: str = Query(default="", max_length=240),
) -> dict[str, Any]:
    return _call(svc.knowledge_change_packet, event_id, card_id)


@router.post("/knowledge/changes/review")
def knowledge_review_change(
    body: KnowledgeReviewBody, _admin: str = Depends(require_admin),
) -> dict[str, Any]:
    return _svc.knowledge_review_change(body=body, actor=_admin)


@router.post("/knowledge/versions/rollback")
def knowledge_version_rollback(
    body: KnowledgeVersionRollbackBody, _admin: str = Depends(require_admin),
) -> dict[str, Any]:
    return _svc.knowledge_version_rollback(body=body, actor=_admin)


@router.post("/knowledge/evidence/draft")
def knowledge_evidence_draft(
    body: dict[str, Any], _admin: str = Depends(require_admin),
) -> dict[str, Any]:
    return _svc.knowledge_evidence_draft(body=body, actor=_admin)


@router.post("/knowledge/evidence/apply")
def knowledge_evidence_apply(
    body: dict[str, Any], _admin: str = Depends(require_admin),
) -> dict[str, Any]:
    return _svc.knowledge_evidence_apply(body=body, actor=_admin)


@router.post("/knowledge/changes/draft")
def knowledge_change_draft(
    body: KnowledgeChangeDraftBody, _admin: str = Depends(require_admin),
) -> dict[str, Any]:
    return _call(svc.knowledge_change_draft, _payload(body))


@router.post("/knowledge/changes/apply")
def knowledge_change_apply(
    body: KnowledgeChangeApplyBody, _admin: str = Depends(require_admin),
) -> dict[str, Any]:
    return _call(svc.knowledge_change_apply, _payload(body))


@router.post("/knowledge/sync")
def knowledge_sync(
    body: KnowledgeSyncBody, _admin: str = Depends(require_admin),
) -> dict[str, Any]:
    return _call(svc.knowledge_sync, _payload(body))


@router.get("/knowledge/cards")
def knowledge_cards(limit: int = Query(200, ge=1, le=1000)) -> dict[str, Any]:
    return _call(svc.knowledge_cards, limit)


@router.get("/knowledge/cards/{card_id:path}")
def knowledge_card(card_id: str) -> dict[str, Any]:
    """一张知识卡的原文。供任务台里「引用知识」那几条内部协议地址跳转过来。"""
    return _call(svc.knowledge_card, card_id)


@router.get("/knowledge/search")
def knowledge_search(q: str = Query("", max_length=1000), limit: int = Query(8, ge=1, le=50)) -> dict[str, Any]:
    return _call(svc.knowledge_search, q, limit)


@router.get("/knowledge/files")
def knowledge_files(limit: int = Query(500, ge=1, le=1000)) -> dict[str, Any]:
    return _call(svc.knowledge_files, limit)


@router.get("/knowledge/uploads")
def knowledge_uploads(limit: int = Query(50, ge=1, le=200)) -> dict[str, Any]:
    return _call(svc.knowledge_uploads, limit)


@router.get("/knowledge/file")
def knowledge_file(path: str = Query(..., min_length=1, max_length=1000)) -> dict[str, Any]:
    return _call(svc.knowledge_file, path)


@router.delete("/knowledge/file")
def knowledge_delete_file(path: str = Query(..., min_length=1, max_length=1000)) -> dict[str, Any]:
    return _call(svc.knowledge_delete_file, path)


@router.post("/knowledge/update/draft")
def knowledge_update_draft(body: KnowledgeUpdateBody) -> dict[str, Any]:
    return _call(svc.knowledge_update_draft, _payload(body))


@router.post("/knowledge/update/apply")
def knowledge_update_apply(body: KnowledgeUpdateBody) -> dict[str, Any]:
    return _call(svc.knowledge_update_apply, _payload(body))


@router.post("/knowledge/upload")
async def knowledge_upload(
    file: UploadFile = File(...),
    title: str = Form(""),
    id: str = Form(""),
    source_url: str = Form(""),
    source_type: str = Form("user"),
    confidence: str = Form(""),
    license: str = Form("user_supplied"),
    tags: str = Form(""),
    confirm: bool = Form(False),
    rebuild: bool = Form(True),
) -> dict[str, Any]:
    data = await file.read(25 * 1024 * 1024 + 1)
    return _svc.knowledge_upload(file.filename, data, title=title, card_id=id, source_url=source_url,
                                 source_type=source_type, confidence=confidence, license=license,
                                 tags=tags, confirm=confirm, rebuild=rebuild)


@router.post("/session-files")
async def session_file_extract(
    file: UploadFile = File(...),
    _user: str = Depends(require_user),
) -> dict[str, Any]:
    """把一份文档抽成正文，**只给这一轮对话用，不进知识库**。

    此前任务台上传任何文件都直接走 knowledge/upload 进了知识库并重建索引 ——
    用户的原话是"有些文件只是会话的时候用，并不需要纳入知识库"。这条路就是那个
    "只用一次"的出口：不落盘、不建索引、不留档，抽完正文就把字交给前端，随下一条
    消息作为 attachment 带给 agent。

    想长期留着的，仍然走 knowledge/upload（界面上是一个显式的勾选）。
    """
    data = await file.read(_SESSION_FILE_MAX_BYTES + 1)
    return _svc.extract_session_file(file.filename, data)


@router.post("/knowledge/uploads/apply")
def knowledge_upload_apply(body: KnowledgeUploadApplyBody) -> dict[str, Any]:
    return _call(svc.knowledge_upload_apply, _payload(body))


@router.post("/knowledge/import-directory")
def knowledge_import_directory(body: KnowledgeImportDirectoryBody) -> dict[str, Any]:
    return _call(svc.knowledge_import_directory, _payload(body))


@router.post("/code/bundle")
def code_bundle(body: CodeBundleBody) -> dict[str, Any]:
    return _call(
        svc.code_bundle,
        {
            "root": body.root,
            "goal": body.goal,
            "test_output": body.test_output,
            "limit": body.limit,
        },
    )


@router.post("/code/apply-loop")
def code_apply_loop(body: CodeApplyLoopBody) -> dict[str, Any]:
    return _call(
        svc.code_apply_loop,
        {
            "root": body.root,
            "spec": body.spec,
            "test_command": body.test_command,
            "execute": body.execute,
            "timeout": body.timeout,
            "persist": body.persist,
        },
    )


@router.get("/service/status")
def service_status(host: str = "", port: int | None = None) -> dict[str, Any]:
    return _call(svc.service_status, host, port)


@router.get("/service/logs")
def service_logs(lines: int = 80) -> dict[str, Any]:
    return _call(svc.service_logs, lines)


@router.post("/service/start")
def service_start(body: ServiceStartBody) -> dict[str, Any]:
    return _call(
        svc.service_start,
        {
            "host": body.host,
            "port": body.port,
            "allow_remote": body.allow_remote,
            "api_token": body.api_token,
            "wait": body.wait,
            "timeout": body.timeout,
        },
    )


@router.post("/service/stop")
def service_stop(body: ServiceStopBody) -> dict[str, Any]:
    return _call(svc.service_stop, {"timeout": body.timeout, "force": body.force})


@router.post("/service/autostart")
def service_autostart(body: ServiceAutostartBody) -> dict[str, Any]:
    return _call(svc.service_autostart, {"host": body.host, "port": body.port})


@bridge_router.post("/tools")
def bridge_tools(body: OpsToolsListBody, authorization: str = Header(default="")) -> dict[str, Any]:
    ctx = _bridge_ctx(authorization)
    return ivyea_ops_tools.list_tools(module=body.module, query=body.query, principal=ctx.principal,
                                      limit=body.limit, brief=body.brief)


@bridge_router.post("/prepare")
async def bridge_prepare(body: OpsToolPrepareBody, authorization: str = Header(default="")) -> dict[str, Any]:
    """这一步放不放行、要不要审批。要审批就发一张凭据（凭据号 = 审批卡编号）。"""
    return ivyea_ops_tools.prepare_call(body.name, body.arguments, _bridge_ctx(authorization))


@bridge_router.post("/call")
async def bridge_call(body: OpsToolCallBody, authorization: str = Header(default="")) -> dict[str, Any]:
    ctx = _bridge_ctx(authorization)
    return await ivyea_ops_tools.call_tool(body.name, body.arguments, ctx=ctx, grant=body.grant, wait=body.wait)


@bridge_router.post("/task")
async def bridge_task(body: OpsToolTaskBody, authorization: str = Header(default="")) -> dict[str, Any]:
    from app.services.capabilities import tasks
    ctx = _bridge_ctx(authorization)
    owner = ivyea_ops_tools.result_owner(ctx.principal)
    result = await tasks.collect(owner, body.task_id, body.wait)
    if ivyea_ops_tools.result_owner(_bridge_ctx(authorization).principal) != owner:
        return {"ok": False, "error": "permission_denied", "detail": "授权已变化，请核对操作回执"}
    return result


@bridge_router.post("/result")
def bridge_result(body: OpsToolResultBody, authorization: str = Header(default="")) -> dict[str, Any]:
    """翻页读一份存档的大结果。"""
    from app.services.capabilities import results
    ctx = _bridge_ctx(authorization)
    try:
        owner = ivyea_ops_tools.result_owner(ctx.principal)
        page = results.read(owner, body.result_id, path=body.path, offset=body.offset, limit=body.limit, query=body.query)
        if ivyea_ops_tools.result_owner(_bridge_ctx(authorization).principal) != owner:
            return {"ok": False, "error": "permission_denied", "detail": "授权已变化，请重新核对"}
        return {"ok": True, **page}
    except ValueError as exc:
        return {"ok": False, "error": "bad_request", "detail": str(exc)}


@bridge_router.post("/release")
def bridge_release(authorization: str = Header(default="")) -> dict[str, Any]:
    """轮次结束，agent 主动归还令牌。"""
    from app.services.capabilities import grants
    ctx = _bridge_ctx(authorization)
    grants.revoke(ctx.jti)
    return {"ok": True}
