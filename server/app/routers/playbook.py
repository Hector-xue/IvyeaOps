"""Launch-playbook router — SSE streaming endpoint + history persistence.

Mirrors the market-research router: a two-path SSE generator (Hermes-native MCP
for Sorftime, then selected-source pre-fetch + provider-chain fallback) plus a small history
store. The deliverable is a white-hat, on-site-only Amazon launch playbook.
"""
from __future__ import annotations

import asyncio
import logging
import json
import sqlite3
import time
import uuid
from typing import AsyncGenerator, List

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.core.security import require_user
from app.services import sorftime_service, playbook_synthesis_service

logger = logging.getLogger("ivyea.routers.playbook")

router = APIRouter()

# ── History DB ────────────────────────────────────────────────────────────────

_HISTORY_MAX = 60
_INITED: set = set()


def _history_db_path() -> str:
    from app.core.security import user_data_dir
    return str(user_data_dir() / "playbook_history.sqlite3")


def _history_connect() -> sqlite3.Connection:
    path = _history_db_path()
    conn = sqlite3.connect(path, isolation_level=None, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    if path not in _INITED:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS playbook_history (
                id          TEXT PRIMARY KEY,
                mode        TEXT NOT NULL,
                query       TEXT NOT NULL,
                marketplace TEXT NOT NULL,
                price       TEXT NOT NULL DEFAULT '',
                cost        TEXT NOT NULL DEFAULT '',
                provider    TEXT NOT NULL DEFAULT '',
                data_source TEXT NOT NULL DEFAULT 'sorftime',
                elapsed_s   REAL NOT NULL DEFAULT 0,
                ts          INTEGER NOT NULL,
                report      TEXT NOT NULL DEFAULT ''
            )
        """)
        columns = {row[1] for row in conn.execute("PRAGMA table_info(playbook_history)").fetchall()}
        if "data_source" not in columns:
            conn.execute("ALTER TABLE playbook_history ADD COLUMN data_source TEXT NOT NULL DEFAULT 'sorftime'")
        _INITED.add(path)
    return conn


def _init_history_db() -> None:
    _history_connect().close()


class HistoryEntryIn(BaseModel):
    id: str = ""
    mode: str
    query: str
    marketplace: str
    price: str = ""
    cost: str = ""
    provider: str = ""
    data_source: str = "sorftime"
    elapsed_s: float = 0.0
    ts: int
    report: str = ""


@router.get("/history")
def get_history(_user: str = Depends(require_user)) -> List[dict]:
    with _history_connect() as conn:
        rows = conn.execute(
            "SELECT id,mode,query,marketplace,price,cost,provider,data_source,elapsed_s,ts,report "
            "FROM playbook_history ORDER BY ts DESC LIMIT ?",
            (_HISTORY_MAX,),
        ).fetchall()
    return [dict(r) for r in rows]


def save_history(*, mode: str, query: str, marketplace: str, price: str = "", cost: str = "",
                 provider: str = "", data_source: str = "sorftime", elapsed_s: float = 0.0, ts: int | None = None,
                 report: str = "", entry_id: str = "") -> str:
    """Persist one playbook report row; returns its id.
    Shared by POST /history (frontend) and the IvyeaAgent panel bridge."""
    ts = int(ts if ts is not None else time.time())
    entry_id = entry_id or str(ts) or uuid.uuid4().hex
    with _history_connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO playbook_history "
            "(id,mode,query,marketplace,price,cost,provider,data_source,elapsed_s,ts,report) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (entry_id, mode, query, marketplace, price, cost, provider,
             _normalize_data_source(data_source), elapsed_s, ts, report),
        )
        conn.execute(
            "DELETE FROM playbook_history WHERE id NOT IN "
            "(SELECT id FROM playbook_history ORDER BY ts DESC LIMIT ?)",
            (_HISTORY_MAX,),
        )
    return entry_id


@router.post("/history")
def add_history(entry: HistoryEntryIn, _user: str = Depends(require_user)) -> dict:
    return {"id": save_history(
        mode=entry.mode, query=entry.query, marketplace=entry.marketplace, price=entry.price,
        cost=entry.cost, provider=entry.provider, data_source=entry.data_source,
        elapsed_s=entry.elapsed_s, ts=entry.ts,
        report=entry.report, entry_id=entry.id)}


async def generate_report(mode: str, query: str, marketplace: str,
                          price: str = "", cost: str = "", data_source: str = "sorftime") -> dict:
    """Collect + synthesize + persist one launch-playbook (no SSE), then return it.
    Used by the IvyeaAgent bridge so an agent-driven 打法 lands in the panel 历史.
    Synthesis skips ivyea-agent to avoid agent→ops→agent nesting."""
    mode = mode if mode in ("keyword", "asin") else "keyword"
    marketplace = (marketplace or "US").strip().upper()
    data_source = _normalize_data_source(data_source)

    # Sorftime 走统一报告引擎：利润、ACoS、出价、预算、时间线由程序算，AI 只写打法正文
    from app.services.insight import bridge
    if data_source == "sorftime" and bridge.available():
        res = await bridge.run("playbook", {"mode": mode, "query": query, "marketplace": marketplace,
                                            "price": price, "cost": cost})
        return {"id": res["id"], "mode": mode, "query": query, "marketplace": marketplace,
                "price": price, "cost": cost, "provider": res["provider"], "elapsed_s": res["elapsed_s"],
                "data_source": data_source, "data_source_label": _source_label(data_source),
                "warnings": res["warnings"], "report": res["report"],
                "saved_to": "insight_jobs", "verdict": res["job"].get("verdict")}

    async def _noop(*_a) -> None:
        return None

    start = time.time()
    service = _pipeline_for(data_source)
    if mode == "keyword":
        data, errors = await service.keyword_pipeline(query, marketplace, _noop)
    else:
        data, errors = await service.asin_pipeline(query, marketplace, _noop)
    if not _has_collected_data(data):
        detail = "; ".join(errors[:3]) or "未返回任何数据"
        raise RuntimeError(f"{_source_label(data_source)} 数据采集失败：{detail}")
    parts: list[str] = []
    provider = "unknown"
    async for prov, chunk in playbook_synthesis_service.synthesize(
            mode, query, marketplace, price, cost, data,
            source=_source_label(data_source)):
        if prov == "_attempt":
            continue
        if prov == "error":
            raise RuntimeError(chunk)
        provider = prov
        parts.append(chunk)
    report = "".join(parts).strip()
    if not report:
        raise RuntimeError("AI 合成返回空")
    elapsed = round(time.time() - start, 1)
    entry_id = save_history(mode=mode, query=query, marketplace=marketplace, price=price, cost=cost,
                            provider=provider, data_source=data_source, elapsed_s=elapsed,
                            ts=int(time.time() * 1000),
                            report=report, entry_id=uuid.uuid4().hex)
    return {"id": entry_id, "mode": mode, "query": query, "marketplace": marketplace,
            "price": price, "cost": cost, "provider": provider, "elapsed_s": elapsed,
            "data_source": data_source, "data_source_label": _source_label(data_source),
            "warnings": errors, "report": report}


@router.delete("/history/{entry_id}")
def delete_history_entry(entry_id: str, _user: str = Depends(require_user)) -> dict:
    with _history_connect() as conn:
        conn.execute("DELETE FROM playbook_history WHERE id=?", (entry_id,))
    return {"ok": True}


@router.delete("/history")
def clear_history(_user: str = Depends(require_user)) -> dict:
    with _history_connect() as conn:
        conn.execute("DELETE FROM playbook_history")
    return {"ok": True}


# ── Generation (SSE) ──────────────────────────────────────────────────────────

class PlaybookReq(BaseModel):
    mode: str = "keyword"       # "keyword" | "asin"
    query: str
    marketplace: str = "US"
    price: str = ""             # target sale price (required by validation below)
    cost: str = ""              # optional unit cost estimate
    data_source: str = "sorftime"   # "sorftime" | "sellersprite"
    # 交叉验证：另外再比对哪几家（含不含主数据源都行，去重后不足两家就不做）
    cross_sources: List[str] = []


_DATA_SOURCES = {"sorftime", "sellersprite"}
_SURFACE = "playbook"


def _normalize_data_source(data_source: str) -> str:
    value = (data_source or "sorftime").strip().lower()
    if value not in _DATA_SOURCES:
        from app.services import custom_source_registry
        if not custom_source_registry.is_custom(value):
            raise ValueError(f"unsupported data source: {value}")
    return value


def _pipeline_for(data_source: str):
    value = _normalize_data_source(data_source)
    from app.services import custom_source_provider
    custom = custom_source_provider.provider_for(value)
    if custom:
        return custom
    if value == "sellersprite":
        from app.services import sellersprite_service
        return sellersprite_service
    return sorftime_service


def _source_label(data_source: str) -> str:
    value = _normalize_data_source(data_source)
    from app.services import custom_source_registry
    cfg = custom_source_registry.get(value)
    if cfg:
        return str(cfg.get("name") or value)
    return "卖家精灵" if value == "sellersprite" else "Sorftime"


def _cross_list(primary: str, extra: List[str], mode: str = "keyword") -> List[str]:
    """主数据源排第一，其余去重、只留已配置好且这个模式下能出可比数的；凑不够两家返回空。"""
    from app.services import cross_source
    ready = {s["id"] for s in cross_source.configured(_SURFACE) if mode in s.get("modes", ["keyword", "asin"])}
    out = [primary]
    for raw in extra or []:
        try:
            sid = _normalize_data_source(raw)
        except ValueError:
            continue
        if sid not in out and sid in ready:
            out.append(sid)
    return out if len(out) >= 2 else []


def _has_collected_data(data: object) -> bool:
    if isinstance(data, dict):
        return any(_has_collected_data(value) for value in data.values())
    if isinstance(data, (list, tuple)):
        return any(_has_collected_data(value) for value in data)
    return data not in (None, "")


def _sse(event: dict) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


_SSE_HEARTBEAT = ":hb\n\n"
_HEARTBEAT_INTERVAL_S = 10.0


async def _stream_synthesis(
    gen_factory,
    heartbeat_interval: float = _HEARTBEAT_INTERVAL_S,
) -> AsyncGenerator[tuple, None]:
    """Drive an async synthesis generator via a queue, interleaving heartbeats.
    Yields (kind, a, b): kind is 'chunk'/'exc'/'hb'; ends on StopAsyncIteration."""
    out_q: asyncio.Queue = asyncio.Queue()
    _SENTINEL = object()

    async def _producer() -> None:
        try:
            async for prov, chunk in gen_factory():
                await out_q.put(("chunk", prov, chunk))
        except Exception as exc:
            await out_q.put(("exc", exc, None))
        finally:
            await out_q.put((_SENTINEL, None, None))

    task = asyncio.create_task(_producer())
    try:
        while True:
            try:
                item = await asyncio.wait_for(out_q.get(), timeout=heartbeat_interval)
            except asyncio.TimeoutError:
                yield ("hb", None, None)
                continue
            kind, a, b = item
            if kind is _SENTINEL:
                return
            yield (kind, a, b)
    finally:
        if not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                logger.debug("task 失败（旁路，已忽略）", exc_info=True)


async def _run(req: PlaybookReq) -> AsyncGenerator[str, None]:
    """连接断开（点了停止 / 关了页面）时，把还在跑的采集和交叉验证一起取消，别白花接口额度。"""
    tasks: list = []
    try:
        async for chunk in _run_inner(req, tasks):
            yield chunk
    finally:
        for t in tasks:
            if not t.done():
                t.cancel()


async def _run_inner(req: PlaybookReq, _tasks: list) -> AsyncGenerator[str, None]:
    start = time.time()
    data_source = _normalize_data_source(req.data_source)
    source_label = _source_label(data_source)
    cross = _cross_list(data_source, req.cross_sources, req.mode)
    dropped = [s for s in (req.cross_sources or []) if s not in cross and s != data_source]
    from app.services import cross_source
    shown_label = source_label if not cross else (
        f"{source_label} · 交叉验证 " + "、".join(cross_source.label_of(s) for s in cross[1:]))
    yield _sse({"type": "source", "requested": data_source, "actual": data_source, "label": shown_label,
                "cross": cross})
    if dropped and req.cross_sources:
        names = "、".join(cross_source.label_of(s) for s in dropped)
        mode_word = "ASIN" if req.mode == "asin" else "关键词"
        yield _sse({"type": "warn", "detail": f"{names} 没有{mode_word}的统一指标接口（或没配好），这次不参与交叉验证"})
    # Data credentials belong to IvyeaOps, not to each user's Hermes home.
    # Server-side MCP prefetch guarantees the saved Sorftime key is injected on
    # Windows first run and for every account.
    hermes_first = False

    # ── Path A: hermes-native (sorftime MCP collected by hermes itself) ────────
    if hermes_first and data_source == "sorftime":
        yield _sse({"type": "phase", "phase": "synthesizing"})
        provider = "unknown"
        hermes_ok = False
        async for kind, a, b in _stream_synthesis(
            lambda: playbook_synthesis_service.synthesize_native(
                req.mode, req.query, req.marketplace, req.price, req.cost
            )
        ):
            if kind == "hb":
                yield _SSE_HEARTBEAT
            elif kind == "exc":
                yield _sse({"type": "error", "detail": f"AI 合成失败: {a}"})
                return
            else:
                prov, chunk = a, b
                if prov == "_attempt":
                    yield _sse({"type": "attempt", "provider": chunk})
                elif prov == "error":
                    break  # hermes failed → fall through to Path B
                else:
                    provider = prov
                    hermes_ok = True
                    yield _sse({"type": "token", "text": chunk, "provider": prov})
        if hermes_ok:
            yield _sse({"type": "done", "provider": provider, "elapsed_s": round(time.time() - start, 1),
                        "data_source": data_source, "data_source_label": shown_label, "cross": cross})
            return
        yield _sse({"type": "warn", "detail": "hermes 原生调用失败，回退到数据预采集模式"})

    # ── Path B: pre-fetch the selected data source, then synthesise ───────────
    progress_queue: asyncio.Queue = asyncio.Queue()

    async def on_progress(step: str, done: int, total: int) -> None:
        await progress_queue.put({"type": "progress", "step": step, "done": done, "total": total})

    async def drain_progress():
        while not progress_queue.empty():
            yield _sse(progress_queue.get_nowait())

    yield _sse({"type": "phase", "phase": "collecting"})

    service = _pipeline_for(data_source)
    if req.mode == "keyword":
        pipeline_task = asyncio.create_task(
            service.keyword_pipeline(req.query, req.marketplace, on_progress)
        )
    else:
        pipeline_task = asyncio.create_task(
            service.asin_pipeline(req.query, req.marketplace, on_progress)
        )

    _tasks.append(pipeline_task)
    # 交叉验证和主采集同时跑：每家按统一口径取核心指标，取完一家报一次进度
    cross_task = None
    cross_got: dict = {}
    if cross:
        async def on_cross(snap: dict) -> None:
            cross_got[snap["source"]] = snap
            await progress_queue.put({"type": "crosscheck", "phase": "source", "source": snap["label"],
                                      "ok": not snap.get("error"), "error": snap.get("error")})
        cross_task = asyncio.create_task(
            cross_source.collect(cross, req.mode, req.query, req.marketplace, on_cross))
        _tasks.append(cross_task)
        yield _sse({"type": "crosscheck", "phase": "start",
                    "sources": [cross_source.label_of(s) for s in cross]})

    last_yield = time.time()
    primary_done_at = None
    while not pipeline_task.done() or (cross_task is not None and not cross_task.done()):
        # 主数据齐了以后，交叉验证最多再等一小会：某一家卡住不能把整份报告拖住
        if pipeline_task.done():
            if pipeline_task.cancelled() or pipeline_task.exception() is not None:
                break   # 主采集失败就直接报错，不再陪交叉验证等
            primary_done_at = primary_done_at or time.time()
            if time.time() - primary_done_at > cross_source.GRACE_AFTER_PRIMARY_S:
                break
        await asyncio.sleep(0.2)
        emitted = False
        async for chunk in drain_progress():
            yield chunk
            emitted = True
            last_yield = time.time()
        if not emitted and (time.time() - last_yield) >= _HEARTBEAT_INTERVAL_S:
            yield _SSE_HEARTBEAT
            last_yield = time.time()

    async for chunk in drain_progress():
        yield chunk

    try:
        data, pipe_errors = pipeline_task.result()
    except Exception as exc:
        if cross_task is not None and not cross_task.done():
            cross_task.cancel()
        yield _sse({"type": "error", "detail": f"数据采集失败: {exc}"})
        return

    extra = ""
    if cross_task is not None and _has_collected_data(data):
        # 对比表放在报告最前面：它是报告正文的一部分，保存历史、下载文件都带着
        result = cross_source.compare(cross_source.finish(cross_task, cross, cross_got), req.mode)
        yield _sse({"type": "token", "text": cross_source.to_markdown(result), "provider": "ivyea-ops"})
        yield _sse({"type": "crosscheck", "phase": "done", "counts": result["counts"],
                    "compared": result["compared"]})
        extra = cross_source.prompt_block(result, source_label)

    if not _has_collected_data(data):
        # 主数据没拿到就不出报告了：还在取的交叉验证一并取消，别白花接口额度
        if cross_task is not None and not cross_task.done():
            cross_task.cancel()
        detail = "; ".join(pipe_errors[:3]) or "未返回任何数据"
        yield _sse({"type": "error", "detail": f"{source_label} 数据采集失败：{detail}"})
        return

    for err in pipe_errors:
        yield _sse({"type": "warn", "detail": err})

    yield _sse({"type": "phase", "phase": "synthesizing"})

    provider = "unknown"
    async for kind, a, b in _stream_synthesis(
        lambda: playbook_synthesis_service.synthesize(
            req.mode, req.query, req.marketplace, req.price, req.cost, data,
            source=source_label, extra=extra,
        )
    ):
        if kind == "hb":
            yield _SSE_HEARTBEAT
        elif kind == "exc":
            yield _sse({"type": "error", "detail": f"AI 合成失败: {a}"})
            return
        else:
            prov, chunk = a, b
            if prov == "_attempt":
                yield _sse({"type": "attempt", "provider": chunk})
                continue
            provider = prov
            if prov == "error":
                yield _sse({"type": "error", "detail": chunk})
                return
            yield _sse({"type": "token", "text": chunk, "provider": prov})

    yield _sse({"type": "done", "provider": provider, "elapsed_s": round(time.time() - start, 1),
                "data_source": data_source, "data_source_label": shown_label, "cross": cross})


@router.post("/generate")
async def generate_playbook(
    req: PlaybookReq,
    _user: str = Depends(require_user),
) -> StreamingResponse:
    if not req.query.strip():
        raise HTTPException(400, "query cannot be empty")
    if req.mode not in ("keyword", "asin"):
        raise HTTPException(400, "mode must be keyword or asin")
    if not req.price.strip():
        raise HTTPException(400, "price cannot be empty")
    try:
        req.data_source = _normalize_data_source(req.data_source)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    async def generator():
        async for chunk in _run(req):
            yield chunk

    return StreamingResponse(
        generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
