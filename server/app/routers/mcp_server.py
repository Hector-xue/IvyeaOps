"""对外 MCP 服务：把 IvyeaOps 的亚马逊能力开放给别的 Agent。

对标贝狸的 Amazon Seller MCP，**但方向是反的**：贝狸发的令牌指向贝狸的云，用户
要用就得把店铺授权交出去；我们发的令牌指向**用户自己的机器** —— Claude Desktop、
Cursor 或任何别的 Agent 连过来，数据从头到尾没离开过他那台服务器。

这也是这个产品无法被 SaaS 复制的位置：同样是"一手数据 + AI 分析"，
信任成本完全不同。

协议
----
走 JSON-RPC over HTTP（MCP 的 Streamable HTTP 形态）。**只读工具**开放，写操作
（改真实广告活动）需要 write scope，而 write 令牌默认不发 ——
一个用来做分析的令牌，不该顺带具备改人家投放的能力。
"""
from __future__ import annotations

import logging
import time
from collections import deque
from threading import Lock
from typing import Any, Deque, Dict, Optional

from fastapi import APIRouter, Header, HTTPException, Request, Response
from pydantic import BaseModel

from app.services import mcp_tokens
from app.services.shared_layer import business, tools as shared_tools

logger = logging.getLogger("ivyea.routers.mcp_server")
router = APIRouter()

PROTOCOL_VERSION = "2025-06-18"
SERVER_INFO = {"name": "ivyea-ops", "version": "1"}

# 每令牌每分钟的调用上限。挡的不是攻击（令牌泄漏了限速也救不了），是**失控的
# Agent 循环** —— 对面一个写坏的 while 循环能把这台自托管机器的 CPU 和上游
# API 配额一起烧光，而用户往往到收到账单才发现。
_RATE_PER_MIN = 60
_hits: Dict[str, Deque[float]] = {}
_hits_lock = Lock()


# 工具清单与实现在 services/shared_layer/tools.py（2026-12-09 从这里搬走：路由只收参、
# 鉴权、调服务）。所有本机 Agent 共用的知识库 / 记忆 / 技能 / 数据源都从那里来。


def _rate_ok(token_id: str) -> bool:
    now = time.time()
    with _hits_lock:
        if len(_hits) >= 256:
            for key in [k for k, v in _hits.items() if not v or now - v[-1] > 60]:
                del _hits[key]
        q = _hits.setdefault(token_id, deque())
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= _RATE_PER_MIN:
            return False
        q.append(now)
        return True


def _auth(request: Request, authorization: Optional[str], need: str = "read") -> dict:
    token = ""
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    ip = request.client.host if request.client else ""
    row = business.resolve(token) if business.is_turn(token) else mcp_tokens.verify(token, need=need, ip=ip)
    if not row or need not in row.get("scopes", "").split(","):
        # 不区分"过期""不存在""scope 不够" —— 那个区别对攻击者有用，对正常用户没用。
        raise HTTPException(401, "无效的 MCP 令牌")
    if not _rate_ok(str(row["id"])):
        raise HTTPException(429, f"超过每分钟 {_RATE_PER_MIN} 次调用上限")
    return row


class RpcBody(BaseModel):
    jsonrpc: str = "2.0"
    id: Any = None
    method: str
    params: Optional[dict] = None


@router.post("")
@router.post("/")
async def rpc(body: RpcBody, request: Request,
              authorization: Optional[str] = Header(None)) -> Any:
    """MCP JSON-RPC 入口。"""
    method = body.method
    params = body.params or {}

    if method in ("initialize", "ping"):
        _auth(request, authorization)
        if method == "ping":
            return {"jsonrpc": "2.0", "id": body.id, "result": {}}
        return {"jsonrpc": "2.0", "id": body.id, "result": {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": SERVER_INFO,
        }}

    if method.startswith("notifications/"):
        _auth(request, authorization)
        # Streamable HTTP 通知没有请求 id，客户端不能接收 id=null 的 RPC 帧。
        return Response(status_code=202)

    if method == "tools/list":
        row = _auth(request, authorization)
        scopes = set((row.get("scopes") or "").split(","))
        # **只列这个令牌调得动的工具**。列出一个调用必然 401 的工具，
        # 对面的 Agent 只会反复重试然后给用户一个说不清的失败。
        return {"jsonrpc": "2.0", "id": body.id, "result": {
            "tools": [t for t in shared_tools.listed(scopes) if business.allow_shared(row, t["name"])]
                     + (business.listed(business.catalog(row)) if "turn" in row else []),
        }}

    if method == "tools/call":
        name = str(params.get("name") or "")
        spec = shared_tools.TOOLS.get(name)
        scope = spec.scope if spec else "read"
        row = _auth(request, authorization, need=scope)
        from app.core import audit
        args = params.get("arguments", {})
        if spec and business.allow_shared(row, name):
            from app.services.shared_layer import datasources
            reset = datasources.turn_result.set(row.get("turn"))
            try:
                result = await shared_tools.call(name, args)
            finally:
                datasources.turn_result.reset(reset)
        elif "turn" in row and (entry := business.catalog(row).get(name)):
            result = await business.call(row, entry, args)
        else:
            raise HTTPException(404, "未授权或未知的工具")
        audit.record("mcp", "tools/call", target=name, actor_name=str(row.get("name") or ""),
                     outcome="error" if result["isError"] else "ok")
        # 只核验，不重复写最后使用时间或扣第二次限流额度。外部已发送的动作不能回撤。
        key = (authorization or "")[7:].strip()
        active = business.resolve(key) if "turn" in row else mcp_tokens.peek(key)
        if (not active or active["id"] != row["id"]
                or scope not in (active.get("scopes") or "").split(",")):
            raise HTTPException(401, "MCP 授权已变化，已发送操作请另行核实")
        return {"jsonrpc": "2.0", "id": body.id,
                "result": result}

    raise HTTPException(400, f"不支持的方法：{method}")
