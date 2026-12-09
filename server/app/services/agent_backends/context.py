"""纯文本生成时，把共享知识库带给不是 IvyeaAgent 的 Agent。

IvyeaAgent 自己会在每轮前检索知识库（``inject_retrieval``）。换成 Claude / Codex 之后，
板块的纯文本生成没有工具可调，知识库就够不着了 —— 「切换 Agent 不丢知识」在这条路上会落空。
所以由 ops 先检索、把命中的条目作为参考材料放在提示词前面，效果对齐。

失败不挡正事：知识库是增补材料，IvyeaAgent 没起来时照常生成，只记一条日志。
"""
from __future__ import annotations

import asyncio
import logging
import re

from .protocol import TextRequest

logger = logging.getLogger("ivyea.services.agent_backends.context")

#: 用提示词的前这么多字检索。报告提示词后半段是一大坨原始数据，拿去检索只会全是噪音。
_QUERY_CHARS = 600
_LIMIT = 4
_SNIPPET = 500


def _query_from(prompt: str) -> str:
    head = prompt[:_QUERY_CHARS]
    # 去掉 Markdown 标记和 JSON 符号，剩下的才是「这件事是关于什么的」
    return re.sub(r"[#*`>{}\[\]\"|]+", " ", head).strip()


def _block(results: list) -> str:
    lines = ["## 参考知识（本机亚马逊运营知识库，可引用；与下文数据冲突时以数据为准）"]
    for r in results[:_LIMIT]:
        if not isinstance(r, dict):
            continue
        title = str(r.get("title") or r.get("id") or "").strip()
        body = str(r.get("snippet") or r.get("summary") or r.get("text") or "").strip()[:_SNIPPET]
        src = str(r.get("source_url") or "").strip()
        lines.append(f"- {title}{f'（{src}）' if src else ''}：{body}")
    return "\n".join(lines) if len(lines) > 1 else ""


async def with_knowledge(req: TextRequest) -> str:
    """返回要发给模型的提示词：需要检索时在前面加参考知识块。"""
    if not req.retrieval:
        return req.prompt
    query = _query_from(req.prompt)
    if len(query) < 4:
        return req.prompt
    try:
        from app.services import ivyea_agent_service as ia
        data = await asyncio.wait_for(asyncio.to_thread(ia.knowledge_search, query, _LIMIT), timeout=8)
    except Exception as exc:  # noqa: BLE001
        logger.info("知识库检索没成（这次不带参考知识生成）：%s", exc)
        return req.prompt
    block = _block((data or {}).get("results") or [])
    return f"{block}\n\n---\n\n{req.prompt}" if block else req.prompt
