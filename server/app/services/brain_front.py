"""知识库（/brain）的业务层：IvyeaAgent 知识库为前门，GBrain / hermes 为回退。

原来全部写在 routers/brain.py（984 行）；路由现在只解析参数、包响应，
流式对话在这里产出事件字典，SSE 编码在路由（2026-12-08 解耦整改，见 ADR-0062）。
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, AsyncGenerator
from pydantic import BaseModel, Field
from app.core.streaming import HEARTBEAT
from app.services import brain_chat_service as bc
from app.services import brain_files as bf
from app.services import console_sessions
from app.services import ivyea_agent_service as ia
from app.core.errors import ServiceError

logger = logging.getLogger("ivyea.services.brain_front")


class SearchBody(BaseModel):
    query: str = Field(..., min_length=1, max_length=bf.MAX_QUERY_CHARS)
    mode: str = Field("search", pattern="^(search|query)$")


class FileWriteBody(BaseModel):
    path: str = Field(..., min_length=1, max_length=240)
    content: str = Field(..., max_length=bf.MAX_WRITE_BYTES)


class PageBody(BaseModel):
    slug: str = Field(..., min_length=1, max_length=200)


class ChatSessionCreateBody(BaseModel):
    title: str | None = Field(default=None, max_length=80)
    mode: str = Field(default="knowledge", pattern="^(knowledge|general|amazon_operator)$")


class ChatSessionUpdateBody(BaseModel):
    title: str | None = Field(default=None, max_length=80)
    archived: bool | None = None


class ChatMessageBody(BaseModel):
    content: str = Field(..., min_length=1, max_length=bc.MAX_CHAT_CHARS)


class ChatStreamBody(BaseModel):
    content: str = Field("", max_length=bc.MAX_CHAT_CHARS)
    regenerate: bool = False
    category: str | None = Field(None, max_length=40)


class IngestTextBody(BaseModel):
    text: str = Field(..., min_length=1, max_length=bc.MAX_INGEST_TEXT_CHARS)
    import_after_save: bool = True


class IngestUrlBody(BaseModel):
    url: str = Field(..., min_length=8, max_length=2000)
    import_after_save: bool = True


def _handle(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except (bf.BrainFilesError, bc.BrainChatError) as e:
        raise ServiceError(status_code=400, detail=str(e)) from e


def _ivyea_front_door() -> bool:
    """The governed IvyeaAgent knowledge base is the front door for search and
    pages; the legacy GBrain markdown store is only a fallback when the local
    IvyeaAgent service is down."""
    return bc.ivyea_chat_available()


def _ia_search(query: str, mode: str) -> dict[str, Any]:
    # 适配器下沉到 brain_chat_service：搜索端点和对话引用检索必须用**同一个**，
    # 否则又会出现"搜索走 agent、引用走 GBrain"这种一半迁完的状态。
    return bc.ia_search(query, mode)


def _ia_stats() -> dict[str, Any]:
    """知识库统计，取自 IvyeaAgent 的 /health（卡片数）+ retrieval 状态。

    字段名沿用 GBrain 那套（前端已经在读），值换成 agent 的真实数字。
    """
    health = (ia.availability().get("health") or {})
    know = health.get("knowledge") or {}
    retr = health.get("retrieval") or {}
    return {
        "documents": int(know.get("cards") or 0),
        "user_documents": int(know.get("user_cards") or 0),
        "chunks": int(retr.get("knowledge_cards") or know.get("cards") or 0),
        "sources": retr.get("sources") or [],
        "mode": retr.get("mode") or "",
    }


def _ia_doctor() -> dict[str, Any]:
    """把 agent 的检索/嵌入就绪状态整理成体检报告。

    GBrain 的 `doctor` 检的是它自己那套（pglite 库、embedding provider、
    git 仓状态）。摘除之后这里改检真正在用的东西：agent 是否在线、语义检索
    后端是否就绪、知识库有没有内容。
    """
    checks: list[dict[str, Any]] = []
    avail = ia.availability()
    online = bool(avail.get("available"))
    checks.append({"name": "IvyeaAgent 服务", "status": "ok" if online else "fail",
                   "detail": avail.get("base_url") or "",
                   "fix": "" if online else "启动本地 IvyeaAgent 服务（systemctl start ivyea-agent）"})
    emb: dict[str, Any] = {}
    if online:
        try:
            emb = (ia.retrieval_embeddings().get("embeddings") or {})
        except Exception:  # noqa: BLE001
            emb = {}
    semantic = bool(emb.get("semantic_enabled"))
    checks.append({"name": "语义检索", "status": "ok" if semantic else "warn",
                   "detail": f"backend={emb.get('active_backend') or '-'}",
                   "fix": "" if semantic else "检查 IvyeaAgent 的 retrieval embeddings 配置"})
    cards = int(((avail.get("health") or {}).get("knowledge") or {}).get("cards") or 0)
    checks.append({"name": "知识卡片", "status": "ok" if cards else "warn",
                   "detail": f"{cards} 张", "fix": "" if cards else "上传文档或同步知识库"})
    bad = [c for c in checks if c["status"] == "fail"]
    return {"status": "fail" if bad else "ok", "checks": checks, "source": "ivyea-agent"}


def _ia_overview() -> dict[str, Any]:
    emb: dict[str, Any] = {}
    try:
        emb = (ia.retrieval_embeddings().get("embeddings") or {})
    except Exception:  # noqa: BLE001
        emb = {}
    doctor_status = "unknown"
    try:
        doctor_status = str(_ia_doctor().get("status") or "unknown")
    except Exception:  # noqa: BLE001 — 体检失败不该拖垮整个概览
        logger.debug("_ia_doctor 失败（旁路，已忽略）", exc_info=True)
    return {
        "brain_root": str(bf.BRAIN_ROOT),
        "gbrain_bin": "",                     # 已摘除：知识库不再依赖外部二进制
        "openai_configured": bool(emb.get("semantic_enabled")),   # 兼容旧键
        "embed_configured": bool(emb.get("semantic_enabled")),
        "embed_provider": str(emb.get("active_backend") or ""),
        "embed_model": str(emb.get("api_model") or "内置 bge-small-zh (ONNX int8)"),
        "search_mode": "local_hybrid_lexical_vector",
        "doctor_status": doctor_status,
        "git_dirty": False,
        "git_status": "",
        "stats": _ia_stats(),
        "source": "ivyea-agent",
    }


def _ia_page(slug: str) -> dict[str, Any]:
    res = ia.knowledge_card(slug)
    card = res.get("card") or {}
    body = str(card.get("body") or "")
    src = card.get("source_url") or ""
    header = f"> 来源：{src}\n\n" if src else ""
    return {"slug": slug, "content": (header + body) if body else body,
            "title": card.get("title") or "", "source_url": src, "source": "ivyea-agent"}


def _ia_list_files() -> dict[str, Any]:
    res = ia.knowledge_cards(limit=1000)
    files: list[dict[str, Any]] = []
    for c in (res.get("cards") or []):
        cid = c.get("id") or ""
        files.append({
            "path": cid,                       # card id doubles as the read key
            "name": c.get("title") or cid,
            "summary": (c.get("snippet") or "")[:100],
            "size": 0,
            "category": c.get("category") or "",
            "scope": c.get("scope") or "",
            "marketplaces": c.get("marketplaces") or [],
        })
    files.sort(key=lambda f: (str(f.get("category")), str(f.get("name"))))
    return {"files": files, "source": "ivyea-agent"}


def _ia_read_file(path: str) -> dict[str, Any]:
    # The pages tab is an editor; return the raw card body (no injected "> 来源"
    # header) so an edit round-trips cleanly through write_file.
    res = ia.knowledge_card(path)
    card = res.get("card") or {}
    return {"path": path, "content": str(card.get("body") or ""),
            "title": card.get("title") or "", "source_url": card.get("source_url") or "", "source": "ivyea-agent"}


def _strip_source_header(text: str) -> str:
    """Defensively drop a leading '> 来源：…' blockquote (added by _ia_page) if it
    slipped into an edited body."""
    lines = text.split("\n")
    i = 0
    while i < len(lines) and (lines[i].startswith("> 来源：") or not lines[i].strip()):
        if lines[i].startswith("> 来源："):
            i += 1
            while i < len(lines) and not lines[i].strip():
                i += 1
            return "\n".join(lines[i:])
        i += 1
    return text


def _ia_upload_result(resp: dict[str, Any], preview: str = "") -> dict[str, Any]:
    # With confirm=True the applied card lands under resp["apply"]["card"];
    # otherwise only a draft/upload record exists.
    apply = resp.get("apply") or {}
    card = apply.get("card") or resp.get("card") or {}
    up = resp.get("upload") or {}
    card_id = card.get("id") or ""
    saved = card.get("path") or card_id or up.get("extracted_path") or "已保存到 IvyeaAgent 知识库"
    # The applied card only carries a body_hash, not the body, so fall back to the
    # source text the caller ingested for the preview/summary.
    body = str(card.get("body") or preview or "")
    # Align with BrainUploadResponse so the RESULT panel renders (the frontend
    # reads warnings/markdown_preview/analysis unconditionally).
    return {
        "saved_path": saved,
        "import_status": "ok",
        "card_id": card_id,
        "warnings": list(apply.get("warnings") or []),
        "markdown_preview": body[:4000],
        "analysis": {
            "title": card.get("title") or "",
            "directory": card.get("category") or "inbox",
            "tags": card.get("tags") or [],
            "summary": (card.get("snippet") or body[:200]),
            "content_type": card.get("content_type") or "note",
            "confidence": 1.0,
            "source": "ivyea-agent",
        },
        "source": "ivyea-agent",
    }


def _ia_upload_bytes(
    filename: str,
    data: bytes,
    title: str | None,
    category: str | None = None,
    tags: list[str] | None = None,
    preview: str | None = None,
) -> dict[str, Any]:
    import base64
    tag_list = [str(t) for t in (tags or ([category] if category else [])) if str(t).strip()]
    payload = {
        "filename": filename or "upload.txt",
        "content_base64": base64.b64encode(data).decode("ascii"),
        "title": (title or "").strip(),
        "source_type": "user",
        "tags": tag_list,
        "confirm": True,   # save + apply into the governed knowledge base in one step
        "rebuild": True,
    }
    if preview is None:
        try:
            preview = data.decode("utf-8")  # text uploads; binary (pdf/xlsx) → no preview
        except UnicodeDecodeError:
            preview = ""
    return _ia_upload_result(ia.knowledge_upload(payload), preview=preview)


_ANALYSIS_FIELDS_SPEC = (
    "- title: 中文短标题，最多 40 字\n"
    "- directory: inbox / amazon/ads / amazon/products / amazon/messages / "
    "amazon/suppliers / amazon/market / compliance 之一\n"
    "- tags: 3-6 个短标签组成的数组\n"
    "- summary: 80-160 字中文摘要\n"
    "- content_type: note / amazon_ads / amazon_product / buyer_message / "
    "supplier_note / market_note / compliance\n"
    "- confidence: 0 到 1 的数字"
)


def _analysis_from_obj(obj: dict[str, Any], content: str) -> dict[str, Any]:
    """Merge a (possibly empty) model-produced analysis JSON with a rules-based
    fallback so every field is always present and sane."""
    fb = bc._fallback_ingest_analysis((content or "").strip())
    tags = obj.get("tags")
    if not isinstance(tags, list) or not tags:
        tags = fb["tags"]
    try:
        confidence = float(obj.get("confidence", fb["confidence"]))
    except (TypeError, ValueError):
        confidence = fb["confidence"]
    return {
        "title": (str(obj.get("title") or "").strip()[:80] or fb["title"]),
        "directory": (str(obj.get("directory") or "").strip() or fb["directory"]),
        "tags": [str(t).strip()[:40] for t in tags if str(t).strip()][:6],
        "summary": (str(obj.get("summary") or "").strip()[:500] or fb["summary"]),
        "content_type": (str(obj.get("content_type") or "").strip() or fb["content_type"]),
        "confidence": max(0.0, min(1.0, confidence)),
        "source": "ivyea-agent" if obj else "rules_fallback",
    }


async def _ia_ingest_analysis(text: str) -> dict[str, Any]:
    """Auto-analyze pasted/cleaned text into a title/tags/summary via the unified
    text chain (IvyeaAgent → global fallback → …), with a rules-based fallback so
    ingest never depends on the model being reachable."""
    from app.services import ai_synthesis_service

    clean = (text or "").strip()
    prompt = (
        "你是私有知识库的入库分类器。只返回严格 JSON，不要解释、不要用代码块。\n"
        "分析下面的文本，生成字段：\n"
        f"{_ANALYSIS_FIELDS_SPEC}\n\n"
        f"【待入库文本】\n{clean[:8000]}"
    )
    obj: dict[str, Any] = {}
    try:
        raw = (await ai_synthesis_service.generate_text(prompt)).strip()
        obj = bc._extract_json_object(raw) or {}
    except Exception:  # noqa: BLE001 — degrade to rules fallback below
        obj = {}
    return _analysis_from_obj(obj, clean)


async def _ia_ingest_analyzed(text: str, analysis: dict[str, Any] | None = None) -> dict[str, Any]:
    """Analyze (unless an analysis is provided) then store the text as a governed
    user card, returning a result the RESULT panel can render."""
    if analysis is None:
        analysis = await _ia_ingest_analysis(text)
    stem = (analysis.get("title") or "note").strip()[:40] or "note"
    result = _ia_upload_bytes(
        f"{stem}.md", text.encode("utf-8"),
        title=analysis.get("title"), tags=analysis.get("tags"), preview=text,
    )
    # The AI analysis is richer than what the applied card echoes back — surface it.
    result["analysis"] = analysis
    if not result.get("markdown_preview"):
        result["markdown_preview"] = text[:4000]
    return result


def _migration_marker_path():
    from app.core.config import settings as ops_settings
    return ops_settings.data_dir / "brain_chat_migrated.json"


def _load_migration_map() -> dict[str, str]:
    import json as _json
    p = _migration_marker_path()
    try:
        return _json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except Exception:  # noqa: BLE001 — a corrupt marker just re-migrates
        return {}


def _save_migration_map(mapping: dict[str, str]) -> None:
    import json as _json
    p = _migration_marker_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(_json.dumps(mapping, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


def _mirror_to_agent(session_id: str, principal: str) -> None:
    """把这条知识库对话的纯文本副本同步进 agent 会话库。

    **是镜像，不是搬家。** agent 的会话只存 {role, content}，而知识库对话的价值
    有一半在引证、告警、对话模式上 —— 真搬过去这些字段就没了。所以系统记录仍然是
    brain 自己的 sqlite，这里只同步一份正文，为的是让左栏能把三个板块的对话列在
    一起、点进来能回到这条（回的是 /brain，引证还在）。

    **不会越镜像越多**：agent 的 import 按 id 覆盖写，而 id 是从 brain 的
    session_id 算出来的，所以同一条对话每轮都写回同一个文件。

    已经被 /chat/migrate-to-agent 搬过的老会话复用它当初拿到的 id —— 否则同一条
    对话会在 agent 库里躺两份（一份随机 id 的旧迁移，一份新镜像）。

    整个过程 best-effort：镜像失败绝不能影响这一轮对话本身。
    """
    try:
        detail = bc.get_session(session_id)
        messages = [
            {"role": m.get("role"), "content": m.get("content") or ""}
            for m in (detail.get("messages") or [])
            if m.get("role") in {"user", "assistant"} and (m.get("content") or "").strip()
        ]
        if not messages:
            return
        mapping = _load_migration_map()
        agent_id = mapping.get(session_id) or f"imp-brain-{session_id}"
        resp = ia.chat_import({"id": agent_id, "messages": messages})
        if not resp.get("ok"):
            return
        agent_id = str(resp.get("id") or agent_id)
        if mapping.get(session_id) != agent_id:
            mapping[session_id] = agent_id
            _save_migration_map(mapping)
        console_sessions.register_session(agent_id, principal, "", "brain")
    except Exception:  # noqa: BLE001 — 镜像是附加价值，坏了也不该毁掉这轮对话
        return


_STREAM_DEADLINE_S = int(__import__("os").environ.get("BRAIN_CHAT_HERMES_TIMEOUT", "180"))


async def chat_stream_events(session_id: str, content: str, *, regenerate: bool = False,
                             category: str | None = None, principal: str = "") -> AsyncGenerator[Any, None]:
    """知识库对话的一轮，流式产出事件字典（等得久时产出 ``HEARTBEAT``）：
    start{user_message,citations} → token{text}* → done{assistant_message} | error{detail}。

    引擎顺序：知识库的家（在线 → 离线通道）→ 全局智能体纯文本兜底。
    SSE 编码在路由（routers/brain.py）。"""
    # 知识库的家（全局智能体自己就住着知识库，capabilities().native_knowledge）在线：问题原样交给它，
    # 它自己检索、自己答，ops 不再检索一遍。不在线但有离线通道：ops 检索出引用片段拼进提示词交给离线
    # 通道。全局智能体不是知识库的家：ops 检索 + 交给全局智能体纯文本生成（下面第 3 步）。
    # 这里只认能力，不认是哪一家（2026-12-09 解耦复查）。
    from app.services.agent_backends import catalog, registry
    from app.services.agent_backends.protocol import AgentError
    home = registry.knowledge_home()
    online = home is not None and await asyncio.to_thread(home.knowledge_online)
    try:
        turn = bc.begin_chat_turn(
            session_id, content, regenerate=regenerate,
            category=category, retrieve=not online,
        )
    except (bf.BrainFilesError, bc.BrainChatError) as e:
        yield ({"type": "error", "detail": str(e)})
        return
    except Exception as e:  # noqa: BLE001
        yield ({"type": "error", "detail": f"准备对话失败：{e}"})
        return

    yield ({
        "type": "start",
        "user_message": turn["user_message"],
        "citations": turn["citations"],
        "regenerated": turn.get("regenerated", False),
    })

    parts: list[str] = []
    timed_out = False
    engine = ""  # 谁答的：知识库的家（在线 / 离线）| global | 全局智能体 id

    # 1) 知识库的家：在线逐字流；不在线就走它的离线通道（提示词里已带 ops 检索的引用片段）。
    if home is not None:
        offline = not online and await asyncio.to_thread(home.knowledge_offline)
        frames = (home.knowledge_stream(turn.get("question") or content, session_id) if online
                  else home.knowledge_offline_stream(turn["prompt"], timeout=_STREAM_DEADLINE_S) if offline
                  else None)
        if frames is not None:
            try:
                async for frame in frames:
                    if frame.kind == "token" and frame.text:
                        parts.append(frame.text)
                        yield ({"type": "token", "text": frame.text})
                    else:
                        yield HEARTBEAT     # 在想 / 在调工具：只保活，不进正文
            except AgentError as e:
                # 已经出了半截字的超时：留着这半截，标记截断；一个字没出就退到下面的兜底
                timed_out = e.kind == "timeout" and bool("".join(parts).strip())
                logger.info("知识库的家没答完（%s），退到兜底：%s", "在线" if online else "离线", e)
            except Exception:  # noqa: BLE001 — 退到下面的兜底
                logger.debug("知识库的家出错（旁路，已退到兜底）", exc_info=True)
            if "".join(parts).strip():
                engine = catalog.runner_of(home.id) if online else f"{catalog.runner_of(home.id)}-cli"

    # 知识库那条路没出字：用主脑的纯文本接口答一次。主脑也不通就把原因说出来。
    if not "".join(parts).strip():
        fallback_prompt = turn.get("prompt") or (turn.get("question") or content)
        try:
            async for chunk in bc.stream_global_answer(fallback_prompt):
                parts.append(chunk)
                yield ({"type": "token", "text": chunk})
            timed_out = False
            if "".join(parts).strip():
                engine = "global" if home is not None else registry.current_id()
        except Exception as e:  # noqa: BLE001
            if not "".join(parts).strip():
                yield ({"type": "error", "detail": f"对话失败：{e}"})
                return

    answer = "".join(parts)
    if not answer.strip():
        yield ({"type": "error", "detail": "未能生成回答：到「系统配置 → 全局智能体」点检查，看哪里没通。"})
        return
    try:
        assistant = bc.commit_chat_answer(session_id, answer, turn["citations"])
    except (bf.BrainFilesError, bc.BrainChatError) as e:
        yield ({"type": "error", "detail": str(e)})
        return
    # 落库成功之后才镜像，镜像里就不会出现"问了但还没答"的半截会话
    _mirror_to_agent(session_id, principal)
    yield ({
        "type": "done",
        "assistant_message": assistant,
        "truncated": timed_out,
        "engine": engine,
        "citations_count": len(turn["citations"]),
    })


# ── 路由用的业务入口（路由函数体原样下沉）──────────────────────────────

def overview() -> dict[str, Any]:
    online = _ivyea_front_door()
    ready = {"db_ready": online, "embed_ready": online, "version_compatible": True,
             "actions": [], "hint": "" if online else "IvyeaAgent 未连接，知识库暂不可用。"}
    if online:
        ov = _ia_overview()
        ov["ready"] = ready
        return ov
    return {"ready": ready, "embed_configured": False, "stats": {},
            "brain_root": str(bf.BRAIN_ROOT), "gbrain_bin": "", "doctor_status": "not_ready",
            "search_mode": "unknown", "git_dirty": False, "git_status": ""}


def stats() -> dict[str, Any]:
    if _ivyea_front_door():
        return _ia_stats()
    return {"documents": 0, "chunks": 0, "source": "unavailable"}


def doctor() -> dict[str, Any]:
    if _ivyea_front_door():
        return _ia_doctor()
    return {"status": "unavailable", "checks": [],
            "hint": "IvyeaAgent 未连接，知识库暂不可用。"}


def search(body: SearchBody) -> dict[str, Any]:
    if not _ivyea_front_door():
        raise ServiceError(status_code=503, detail="IvyeaAgent 未连接，知识库检索暂不可用。")
    try:
        return _ia_search(body.query, body.mode)
    except Exception as e:  # noqa: BLE001
        # 已经没有第二个后端了。此前这里"降级到 GBrain"，现在如实报错 ——
        # 悄悄返回空结果会让用户以为知识库里没有这些内容。
        logger.warning("知识库检索失败：%s", e)
        raise ServiceError(status_code=502, detail=f"知识库检索失败：{e}") from e


def get_page(slug: str) -> dict[str, Any]:
    if not _ivyea_front_door():
        raise ServiceError(status_code=503, detail="IvyeaAgent 未连接，知识库暂不可用。")
    try:
        return _ia_page(slug)
    except ia.IvyeaAgentNotFound as e:
        # "这张卡不存在"是 agent 的**正常答复**，不是故障。agent 的原始报错里
        # slug 是 URL 编码的，直接透出来用户读不懂。
        raise ServiceError(status_code=404, detail="页面不存在。") from e
    except Exception as e:  # noqa: BLE001
        logger.warning("读取知识卡失败：%s", e)
        raise ServiceError(status_code=502, detail=f"读取失败：{e}") from e


def get_page_post(body: PageBody) -> dict[str, Any]:
    if not _ivyea_front_door():
        raise ServiceError(status_code=503, detail="IvyeaAgent 未连接，知识库暂不可用。")
    try:
        return _ia_page(body.slug)
    except ia.IvyeaAgentNotFound as e:
        # "这张卡不存在"是 agent 的**正常答复**，不是故障。agent 的原始报错里
        # slug 是 URL 编码的，直接透出来用户读不懂。
        raise ServiceError(status_code=404, detail="页面不存在。") from e
    except Exception as e:  # noqa: BLE001
        logger.warning("读取知识卡失败：%s", e)
        raise ServiceError(status_code=502, detail=f"读取失败：{e}") from e


def list_files() -> dict[str, Any]:
    if _ivyea_front_door():
        try:
            return _ia_list_files()
        except Exception:  # noqa: BLE001 — degrade to legacy GBrain file list
            logger.debug("_ia_list_files 失败（旁路，已忽略）", exc_info=True)
    return _handle(bf.list_files)


def read_file(path: str) -> dict[str, Any]:
    if _ivyea_front_door() and "/" not in path:
        try:
            return _ia_read_file(path)
        except Exception:  # noqa: BLE001 — degrade to legacy GBrain read
            logger.debug("_ia_read_file 失败（旁路，已忽略）", exc_info=True)
    return _handle(bf.read_file, path)


def write_file(body: FileWriteBody, user: str) -> dict[str, Any]:
    _ = user
    # IvyeaAgent front door: card ids have no path separator. Route user-card
    # edits through the governed update/apply flow; official (builtin) cards are
    # not editable here — they go through the governance review/publish flow.
    if _ivyea_front_door() and "/" not in body.path:
        cid = body.path
        if not cid.startswith("user."):
            raise ServiceError(status_code=400, detail="这是 IvyeaAgent 官方治理知识卡，请在「治理中心」走审核发布流程编辑，不能直接改写。")
        try:
            title = (ia.knowledge_card(cid).get("card") or {}).get("title") or cid
        except Exception:  # noqa: BLE001
            title = cid
        try:
            resp = ia.knowledge_card_update(cid, title, _strip_source_header(body.content))
        except ia.IvyeaAgentError as e:
            raise ServiceError(status_code=400, detail=f"保存到 IvyeaAgent 失败：{e}") from e
        if not resp.get("ok"):
            raise ServiceError(status_code=400, detail=f"保存失败：{resp.get('result') or resp}")
        return {"ok": True, "path": cid, "saved_path": cid, "source": "ivyea-agent"}
    return _handle(bf.write_file, body.path, body.content)


def delete_file(path: str, user: str) -> dict[str, Any]:
    _ = user
    if _ivyea_front_door() and "/" not in path:
        cid = path
        if not cid.startswith("user."):
            raise ServiceError(status_code=400, detail="IvyeaAgent 官方治理知识卡不能在此删除，请到「治理中心」处理。")
        try:
            real = ia.knowledge_user_card_path(cid)
            if not real:
                raise ServiceError(status_code=404, detail="未找到该用户知识卡对应的文件，无法删除。")
            resp = ia.knowledge_delete_file(real)
        except ia.IvyeaAgentError as e:
            raise ServiceError(status_code=400, detail=f"从 IvyeaAgent 删除失败：{e}") from e
        if not resp.get("ok"):
            raise ServiceError(status_code=400, detail="删除失败。")
        return {"ok": True, "removed": [cid], "removed_card_ids": resp.get("removed_card_ids") or [cid], "source": "ivyea-agent"}
    return _handle(bf.delete_file, path)


def recent_uploads(limit: int) -> dict[str, Any]:
    """合并旧上传与在当前内核确实已入库的用户卡，拒绝将草稿或已替换的卡当成有效记录。"""
    from datetime import datetime

    legacy = _handle(bc.list_uploads, limit)
    if not _ivyea_front_door():
        return legacy
    try:
        # 一次请求取上传历史及活动卡。仅有上传历史可能仍在等确认。
        data = ia.knowledge_files(limit=200)
    except ia.IvyeaAgentError:
        logger.debug("内核上传历史暂不可用，保留本地记录", exc_info=True)
        return legacy
    if not isinstance(data, dict) or not data.get("ok"):
        return legacy
    history, cards = data.get("history"), data.get("cards")
    if not isinstance(history, list) or not isinstance(cards, list):
        return legacy
    sources = {c["id"]: c.get("source_url") for c in cards
               if isinstance(c, dict) and isinstance(c.get("id"), str)}
    items = []
    seen = set()
    for upload in history:
        if not isinstance(upload, dict):
            continue
        cid, uid = upload.get("card_id"), upload.get("id")
        url = upload.get("source_url")
        if (not isinstance(cid, str) or not cid.startswith("user.") or "/" in cid or len(cid) > 240
                or not isinstance(uid, str) or not uid or uid in seen
                or not isinstance(url, str) or not url.startswith(f"ivyea-upload://{uid}/")
                or sources.get(cid) != url):
            continue
        seen.add(uid)
        items.append({"id": uid, "source_file": upload.get("filename") or "", "saved_path": cid,
                      "category": "user", "size": upload.get("size") or 0,
                      "created_at": upload.get("created_at") or "", "warnings": upload.get("warnings") or [],
                      "import_status": "ok", "available": True})
    if not items:
        return legacy

    def stamp(item: dict[str, Any]) -> float:
        # 内核写本地时间，旧库写带时区的 ISO 日期。
        try:
            return datetime.fromisoformat(str(item["created_at"]).replace("Z", "+00:00")).timestamp()
        except (KeyError, ValueError, OverflowError, OSError):
            return 0.0

    items.extend(legacy["uploads"])
    items.sort(key=stamp, reverse=True)
    return {"uploads": items[:limit]}


def import_brain() -> dict[str, Any]:
    """重建检索索引。前门是 IvyeaAgent 的 retrieval sync。"""
    status, raw = bc.reindex_after_save()
    if status.startswith("failed"):
        raise ServiceError(status_code=502, detail=status)
    return {"ok": True, "status": status, "raw": raw}


async def ingest_text(body: IngestTextBody) -> dict[str, Any]:
    if _ivyea_front_door():
        try:
            return await _ia_ingest_analyzed(body.text)
        except Exception:  # noqa: BLE001 — degrade to legacy GBrain ingest
            logger.debug("await _ia_ingest_analyzed 失败（旁路，已忽略）", exc_info=True)
    return _handle(bc.ingest_pasted_text, body.text, body.import_after_save)


async def ingest_url(body: IngestUrlBody) -> dict[str, Any]:
    """Fetch URL, extract content via AI into clean Markdown, then ingest."""
    import httpx
    import re

    # A browser-like UA + Accept headers cut down on the 403 / anti-bot blocks
    # a bare "IvyeaOps/1.0" agent triggers on many sites.
    fetch_headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    try:
        async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
            resp = await client.get(body.url, headers=fetch_headers)
            resp.raise_for_status()
            html = resp.text
    except httpx.HTTPStatusError as e:
        raise ServiceError(400, f"抓取失败：目标站点返回 {e.response.status_code}（可能有反爬限制），请换一个链接或改用「粘贴文本」。")
    except Exception as e:
        raise ServiceError(400, f"抓取失败：{e}")

    # Basic HTML to text extraction
    html = re.sub(r"<(script|style|noscript|header|footer|nav)[^>]*>.*?</\1>", "", html, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "\n", html)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r"[ \t]+", " ", text).strip()

    if len(text) < 30:
        raise ServiceError(400, "页面内容为空或无法解析，请换一个链接或改用「粘贴文本」。")

    # Truncate for AI processing (smaller window = faster single round-trip).
    raw_text = text[:8000]

    # ONE round-trip through the unified text chain (IvyeaAgent → global fallback
    # → DeepSeek …): clean the scrape into Markdown, then a ```json``` metadata
    # block for classification. A single call keeps us well under the client
    # timeout (two sequential model calls previously blew past 180s on real
    # pages). Markdown stays free-text (reliable); only the small trailing block
    # is JSON. This replaced the old hard-wired Codex CLI that failed with an
    # opaque "session_id: …" error whenever that one provider was down.
    from app.services import ai_synthesis_service

    prompt = (
        "你是网页正文整理 + 知识库分类器。先输出整理后的干净 Markdown 正文"
        "（只保留正文，去掉导航/广告/页脚/cookie 提示，用 #/##/### 分层，保持原文语言），"
        "然后另起一行输出一个用 ```json 和 ``` 包裹的元数据块，字段：\n"
        f"{_ANALYSIS_FIELDS_SPEC}\n"
        "严格顺序：Markdown 正文在前，最后是 ```json{...}``` 元数据，不要其它解释。\n\n"
        f"来源URL: {body.url}\n\n原始文本：\n{raw_text}"
    )
    raw_out = ""
    try:
        raw_out = (await ai_synthesis_service.generate_text(prompt)).strip()
    except Exception:  # noqa: BLE001 — fall back to raw extracted text below
        raw_out = ""

    # Split the cleaned Markdown from the trailing JSON metadata block.
    markdown, obj = "", {}
    if raw_out:
        meta = re.search(r"```json\s*(\{.*?\})\s*```", raw_out, re.DOTALL)
        if meta:
            markdown = raw_out[: meta.start()].strip()
            obj = bc._extract_json_object(meta.group(1)) or {}
        else:
            markdown = raw_out  # model ignored the metadata format; keep the body

    # Never hard-fail once we actually have page content: if the AI step is
    # unavailable or returned nothing, ingest the extracted text as-is.
    content = markdown or raw_text
    analysis = _analysis_from_obj(obj, content)
    body_text = f"> 来源：{body.url}\n\n{content}"

    # Ingest through the IvyeaAgent front door with auto title/tags/summary
    # (consistent with paste/file upload); fall back to legacy only when down.
    if _ivyea_front_door():
        try:
            return await _ia_ingest_analyzed(body_text, analysis=analysis)
        except Exception:  # noqa: BLE001 — degrade to legacy GBrain ingest
            logger.debug("await _ia_ingest_analyzed 失败（旁路，已忽略）", exc_info=True)
    return _handle(bc.ingest_pasted_text, body_text, body.import_after_save)


def chat_migrate_to_agent() -> dict[str, Any]:
    """One-time, idempotent migration of legacy brain_chat transcripts into the
    agent's native session store so the dock and workbench share one history.
    Safe to call repeatedly — already-migrated sessions are skipped via a marker."""
    from datetime import datetime

    if not _ivyea_front_door():
        return {"ok": False, "error": "IvyeaAgent 未连接，稍后重试", "migrated": 0, "skipped": 0, "total": 0}

    mapping = _load_migration_map()
    try:
        sessions = (bc.list_sessions(include_archived=True) or {}).get("sessions") or []
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"读取旧对话失败：{e}", "migrated": 0, "skipped": 0, "total": 0}

    migrated = 0
    skipped = 0
    for sess in sessions:
        sid = str(sess.get("id") or "")
        if not sid:
            continue
        if sid in mapping:
            skipped += 1
            continue
        try:
            detail = bc.get_session(sid)
        except Exception:  # noqa: BLE001 — skip unreadable session, retry next run
            skipped += 1
            continue
        messages = [
            {"role": m.get("role"), "content": m.get("content") or ""}
            for m in (detail.get("messages") or [])
            if m.get("role") in {"user", "assistant"} and (m.get("content") or "").strip()
        ]
        if not messages:
            mapping[sid] = ""  # remember empty sessions so we don't re-scan them
            skipped += 1
            continue
        created = None
        raw_created = sess.get("created_at")
        if isinstance(raw_created, str) and raw_created:
            try:
                created = datetime.fromisoformat(raw_created).timestamp()
            except ValueError:
                created = None
        try:
            resp = ia.chat_import({"messages": messages, "created": created})
        except Exception:  # noqa: BLE001 — agent hiccup, retry next run
            skipped += 1
            continue
        if resp.get("ok") and resp.get("id"):
            mapping[sid] = str(resp["id"])
            migrated += 1
        else:
            skipped += 1

    _save_migration_map(mapping)
    return {"ok": True, "migrated": migrated, "skipped": skipped, "total": len(sessions)}


def chat_message_send(session_id: str, body: ChatMessageBody, info: dict[str, Any]) -> dict[str, Any]:
    out = _handle(bc.send_message, session_id, body.content)
    _mirror_to_agent(session_id, str(info.get("id") or ""))
    return out


def upload_knowledge(filename: str | None, data: bytes, category: str, title: str | None,
                     import_after_save: bool) -> dict[str, Any]:
    """上传一份知识文件：IvyeaAgent 在线时进它的知识库，失败或不在线退回老的 GBrain 上传。"""
    if _ivyea_front_door():
        try:
            return _ia_upload_bytes(filename or "upload.txt", data, title, category)
        except Exception:  # noqa: BLE001 — degrade to legacy GBrain upload
            logger.debug("_ia_upload_bytes 失败（旁路，已忽略）", exc_info=True)
    return _handle(bc.upload_knowledge, filename or "upload", data, category, title, import_after_save)
