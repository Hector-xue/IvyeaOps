"""Bot 的对外入口：Webhook / 飞书 relay 带着令牌打进来（ADR-0081）。

**不挂登录**（调用方是 GitHub、脚本、飞书 relay，不是浏览器）：URL 里的令牌就是凭据，
只存哈希、可停用、可重置；令牌对应的是建触发器的那个人，所有操作按他的权限做。
CSRF 豁免在 main.py（和 MCP、bridge 同理：不认 Cookie，没有跨站伪造面）。
"""
from __future__ import annotations

import json
import time
from typing import Any, Dict

from fastapi import APIRouter, HTTPException, Request

from app.services.bots import hooks, triggers

router = APIRouter()
#: 每个令牌每分钟最多几次（防脚本写错死循环把额度烧光）
RATE_PER_MIN = 20
_hits: dict[str, list[float]] = {}


def _rate(tid: str) -> None:
    now = time.time()
    hits = [t for t in _hits.get(tid, []) if now - t < 60]
    if len(hits) >= RATE_PER_MIN:
        raise HTTPException(status_code=429, detail="太频繁了，一分钟后再试")
    hits.append(now)
    _hits[tid] = hits


@router.post("/{token}")
async def hook(token: str, request: Request) -> Dict[str, Any]:
    t = triggers.by_token(token)
    if t is None or not t.get("enabled"):
        raise HTTPException(status_code=404, detail="这个地址无效（令牌不对、已重置或已停用）")
    _rate(t["id"])
    raw = await request.body()
    body: Dict[str, Any] = {}
    if raw:
        try:
            data = json.loads(raw[:200_000].decode("utf-8", "replace"))
            body = data if isinstance(data, dict) else {"text": json.dumps(data, ensure_ascii=False)[:4000]}
        except ValueError:
            body = {"text": raw[:4000].decode("utf-8", "replace")}
    if isinstance(body.get("command"), str):
        # 飞书 relay：/bot 后面那段原样转过来
        body = hooks.parse_command(body["command"])
    elif "action" not in body and "text" not in body and "goal" not in body and body:
        # 别家系统（GitHub 之类）的原样回调：整段当作这次触发带来的内容
        body = {"action": "create", "text": json.dumps(body, ensure_ascii=False)[:4000]}
    return await hooks.handle(t, body)
