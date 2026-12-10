"""打法推荐（白帽站内推广打法）：生成流程（采集 + 交叉验证 + AI 合成）、报告生成、历史库。

原来全部写在 ``routers/playbook.py`` 里，Agent 工具只能 import 路由（2026-12-08 解耦整改，
见 docs/decisions/0062）。和市场调研共用的数据源选择、流式合成在 services/report_sources。

生成流程不知道 SSE：``playbook_events`` 产出事件字典，等得久时产出 ``HEARTBEAT``。
"""
from __future__ import annotations

import asyncio
import logging
import sqlite3
import time
import uuid
from typing import Any, AsyncGenerator, List

from app.core.streaming import HEARTBEAT
from app.services import playbook_synthesis_service, report_sources
from app.services.report_sources import (  # noqa: F401 —— 对外接口
    HEARTBEAT_INTERVAL_S, has_collected_data, normalize_data_source, pipeline_for, source_label,
    stream_synthesis,
)

logger = logging.getLogger("ivyea.services.playbook_report")

_SURFACE = "playbook"


def cross_list(primary: str, extra: List[str], mode: str = "keyword") -> List[str]:
    """主数据源排第一，其余去重、只留打法推荐能用的；凑不够两家返回空。"""
    return report_sources.cross_list(primary, extra, mode, surface=_SURFACE)


# ── History DB ────────────────────────────────────────────────────────────────

HISTORY_MAX = 60
_INITED: set = set()


def history_db_path() -> str:
    from app.core.security import user_data_dir
    return str(user_data_dir() / "playbook_history.sqlite3")


def history_connect() -> sqlite3.Connection:
    path = history_db_path()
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


def init_history_db() -> None:
    history_connect().close()


def list_history() -> List[dict]:
    with history_connect() as conn:
        rows = conn.execute(
            "SELECT id,mode,query,marketplace,price,cost,provider,data_source,elapsed_s,ts,report "
            "FROM playbook_history ORDER BY ts DESC LIMIT ?",
            (HISTORY_MAX,),
        ).fetchall()
    return [dict(r) for r in rows]



def save_history(*, mode: str, query: str, marketplace: str, price: str = "", cost: str = "",
                 provider: str = "", data_source: str = "sorftime", elapsed_s: float = 0.0, ts: int | None = None,
                 report: str = "", entry_id: str = "") -> str:
    """Persist one playbook report row; returns its id.
    Shared by POST /history (frontend) and the IvyeaAgent panel bridge."""
    ts = int(ts if ts is not None else time.time())
    entry_id = entry_id or str(ts) or uuid.uuid4().hex
    with history_connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO playbook_history "
            "(id,mode,query,marketplace,price,cost,provider,data_source,elapsed_s,ts,report) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (entry_id, mode, query, marketplace, price, cost, provider,
             normalize_data_source(data_source), elapsed_s, ts, report),
        )
        conn.execute(
            "DELETE FROM playbook_history WHERE id NOT IN "
            "(SELECT id FROM playbook_history ORDER BY ts DESC LIMIT ?)",
            (HISTORY_MAX,),
        )
    return entry_id



def delete_history(entry_id: str) -> dict:
    with history_connect() as conn:
        conn.execute("DELETE FROM playbook_history WHERE id=?", (entry_id,))
    return {"ok": True}


def clear_history() -> dict:
    with history_connect() as conn:
        conn.execute("DELETE FROM playbook_history")
    return {"ok": True}


# ── 报告（无 SSE，给 Agent 工具 / 面板桥用）──────────────────────────────────

async def generate_report(mode: str, query: str, marketplace: str,
                          price: str = "", cost: str = "", data_source: str = "sorftime") -> dict:
    """Collect + synthesize + persist one launch-playbook (no SSE), then return it.
    Used by the IvyeaAgent bridge so an agent-driven 打法 lands in the panel 历史.
    Synthesis skips ivyea-agent to avoid agent→ops→agent nesting."""
    mode = mode if mode in ("keyword", "asin") else "keyword"
    marketplace = (marketplace or "US").strip().upper()
    data_source = normalize_data_source(data_source)

    # Sorftime 走统一报告引擎：利润、ACoS、出价、预算、时间线由程序算，AI 只写打法正文
    from app.services.insight import bridge
    if data_source == "sorftime" and bridge.available():
        res = await bridge.run("playbook", {"mode": mode, "query": query, "marketplace": marketplace,
                                            "price": price, "cost": cost})
        return {"id": res["id"], "mode": mode, "query": query, "marketplace": marketplace,
                "price": price, "cost": cost, "provider": res["provider"], "elapsed_s": res["elapsed_s"],
                "data_source": data_source, "data_source_label": source_label(data_source),
                "warnings": res["warnings"], "report": res["report"],
                "saved_to": "insight_jobs", "verdict": res["job"].get("verdict")}

    async def _noop(*_a) -> None:
        return None

    start = time.time()
    service = pipeline_for(data_source)
    if mode == "keyword":
        data, errors = await service.keyword_pipeline(query, marketplace, _noop)
    else:
        data, errors = await service.asin_pipeline(query, marketplace, _noop)
    if not has_collected_data(data):
        detail = "; ".join(errors[:3]) or "未返回任何数据"
        raise RuntimeError(f"{source_label(data_source)} 数据采集失败：{detail}")
    parts: list[str] = []
    provider = "unknown"
    async for prov, chunk in playbook_synthesis_service.synthesize(
            mode, query, marketplace, price, cost, data,
            source=source_label(data_source)):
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
            "data_source": data_source, "data_source_label": source_label(data_source),
            "warnings": errors, "report": report}


# ── 生成流程（事件流）──────────────────────────────────────────────────────────

async def playbook_events(mode: str, query: str, marketplace: str, price: str, cost: str, data_source: str,
                          cross_sources: List[str] | None = None, agent: str = "") -> AsyncGenerator[Any, None]:
    """连接断开（点了停止 / 关了页面）时，把还在跑的采集和交叉验证一起取消，别白花接口额度。"""
    # 页面上「AI 分析」选的那家，只管这一次请求；"" = 跟随全局（调用方已用 insight.jobs.clean_agent 校验过）
    from app.services.ai_synthesis_service import preferred_agent
    preferred_agent.set(agent or "")
    tasks: list = []
    try:
        async for chunk in _playbook_inner(mode, query, marketplace, price, cost, data_source, list(cross_sources or []), tasks):
            yield chunk
    finally:
        for t in tasks:
            if not t.done():
                t.cancel()


async def _playbook_inner(mode: str, query: str, marketplace: str, price: str, cost: str, data_source_in: str,
                          cross_sources: List[str], _tasks: list) -> AsyncGenerator[Any, None]:
    start = time.time()
    data_source = normalize_data_source(data_source_in)
    src_label = source_label(data_source)
    cross = cross_list(data_source, cross_sources, mode)
    dropped = [s for s in (cross_sources or []) if s not in cross and s != data_source]
    from app.services import cross_source
    shown_label = src_label if not cross else (
        f"{src_label} · 交叉验证 " + "、".join(cross_source.label_of(s) for s in cross[1:]))
    yield ({"type": "source", "requested": data_source, "actual": data_source, "label": shown_label,
                "cross": cross})
    if dropped and cross_sources:
        names = "、".join(cross_source.label_of(s) for s in dropped)
        mode_word = "ASIN" if mode == "asin" else "关键词"
        yield ({"type": "warn", "detail": f"{names} 没有{mode_word}的统一指标接口（或没配好），这次不参与交叉验证"})
    # Data credentials belong to IvyeaOps, not to each user's Hermes home.
    # Server-side MCP prefetch guarantees the saved Sorftime key is injected on
    # Windows first run and for every account.
    hermes_first = False

    # ── Path A: hermes-native (sorftime MCP collected by hermes itself) ────────
    if hermes_first and data_source == "sorftime":
        yield ({"type": "phase", "phase": "synthesizing"})
        provider = "unknown"
        hermes_ok = False
        async for kind, a, b in stream_synthesis(
            lambda: playbook_synthesis_service.synthesize_native(
                mode, query, marketplace, price, cost
            )
        ):
            if kind == "hb":
                yield HEARTBEAT
            elif kind == "exc":
                yield ({"type": "error", "detail": f"AI 合成失败: {a}"})
                return
            else:
                prov, chunk = a, b
                if prov == "_attempt":
                    yield ({"type": "attempt", "provider": chunk})
                elif prov == "error":
                    break  # hermes failed → fall through to Path B
                else:
                    provider = prov
                    hermes_ok = True
                    yield ({"type": "token", "text": chunk, "provider": prov})
        if hermes_ok:
            yield ({"type": "done", "provider": provider, "elapsed_s": round(time.time() - start, 1),
                        "data_source": data_source, "data_source_label": shown_label, "cross": cross})
            return
        yield ({"type": "warn", "detail": "hermes 原生调用失败，回退到数据预采集模式"})

    # ── Path B: pre-fetch the selected data source, then synthesise ───────────
    progress_queue: asyncio.Queue = asyncio.Queue()

    async def on_progress(step: str, done: int, total: int) -> None:
        await progress_queue.put({"type": "progress", "step": step, "done": done, "total": total})

    async def drain_progress():
        while not progress_queue.empty():
            yield progress_queue.get_nowait()

    yield ({"type": "phase", "phase": "collecting"})

    service = pipeline_for(data_source)
    if mode == "keyword":
        pipeline_task = asyncio.create_task(
            service.keyword_pipeline(query, marketplace, on_progress)
        )
    else:
        pipeline_task = asyncio.create_task(
            service.asin_pipeline(query, marketplace, on_progress)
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
            cross_source.collect(cross, mode, query, marketplace, on_cross))
        _tasks.append(cross_task)
        yield ({"type": "crosscheck", "phase": "start",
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
        if not emitted and (time.time() - last_yield) >= HEARTBEAT_INTERVAL_S:
            yield HEARTBEAT
            last_yield = time.time()

    async for chunk in drain_progress():
        yield chunk

    try:
        data, pipe_errors = pipeline_task.result()
    except Exception as exc:
        if cross_task is not None and not cross_task.done():
            cross_task.cancel()
        yield ({"type": "error", "detail": f"数据采集失败: {exc}"})
        return

    extra = ""
    if cross_task is not None and has_collected_data(data):
        # 对比表放在报告最前面：它是报告正文的一部分，保存历史、下载文件都带着
        result = cross_source.compare(cross_source.finish(cross_task, cross, cross_got), mode)
        yield ({"type": "token", "text": cross_source.to_markdown(result), "provider": "ivyea-ops"})
        yield ({"type": "crosscheck", "phase": "done", "counts": result["counts"],
                    "compared": result["compared"]})
        extra = cross_source.prompt_block(result, src_label)

    if not has_collected_data(data):
        # 主数据没拿到就不出报告了：还在取的交叉验证一并取消，别白花接口额度
        if cross_task is not None and not cross_task.done():
            cross_task.cancel()
        detail = "; ".join(pipe_errors[:3]) or "未返回任何数据"
        yield ({"type": "error", "detail": f"{src_label} 数据采集失败：{detail}"})
        return

    for err in pipe_errors:
        yield ({"type": "warn", "detail": err})

    yield ({"type": "phase", "phase": "synthesizing"})

    provider = "unknown"
    async for kind, a, b in stream_synthesis(
        lambda: playbook_synthesis_service.synthesize(
            mode, query, marketplace, price, cost, data,
            source=src_label, extra=extra,
        )
    ):
        if kind == "hb":
            yield HEARTBEAT
        elif kind == "exc":
            yield ({"type": "error", "detail": f"AI 合成失败: {a}"})
            return
        else:
            prov, chunk = a, b
            if prov == "_attempt":
                yield ({"type": "attempt", "provider": chunk})
                continue
            provider = prov
            if prov == "error":
                yield ({"type": "error", "detail": chunk})
                return
            yield ({"type": "token", "text": chunk, "provider": prov})

    yield ({"type": "done", "provider": provider, "elapsed_s": round(time.time() - start, 1),
                "data_source": data_source, "data_source_label": shown_label, "cross": cross})
