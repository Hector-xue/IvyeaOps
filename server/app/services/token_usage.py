"""AI 用量统计：扫本机各家 AI 工具的会话记录，汇总 token 与估算花费。

原来写在 routers/monitor.py 里，预算检查（services/budget）、用量归档
（services/token_archive）、Agent 工具都得 import 路由才能拿到数
（2026-12-08 解耦整改，见 docs/decisions/0062）。

``iter_all_records`` 是唯一的数据来源，实时统计和归档共用；``summary`` 是监控页
和预算检查看到的那份汇总。
"""
from __future__ import annotations

import logging
import time

logger = logging.getLogger("ivyea.services.token_usage")

# ─── Token Usage Statistics ───────────────────────────────────────────────────

import sqlite3 as _sqlite3
from pathlib import Path as _Path
from datetime import datetime as _datetime, timedelta as _timedelta, timezone as _timezone


# Token-usage DB / session paths are read from hub_settings (External
# Integrations). Each helper returns a Path that *might* exist; callers
# guard with .exists(). Wrapped in functions so a hub_settings change
# takes effect on the next request without a restart.
def _hermes_db() -> _Path | None:
    from app.core import integrations
    return integrations.hermes_db()

def _kiro_gw_db() -> _Path | None:
    from app.core import integrations
    return integrations.kiro_gateway_db()

def _codex_db() -> _Path | None:
    from app.core import integrations
    return integrations.codex_db()

def _feishu_codex_db() -> _Path | None:
    from app.core import integrations
    return integrations.feishu_codex_db()

def _kiro_cli_db() -> _Path | None:
    from app.core import integrations
    return integrations.kiro_cli_db()

def _kiro_cli_sessions() -> _Path | None:
    from app.core import integrations
    return integrations.kiro_cli_sessions_dir()

def _claude_projects() -> _Path | None:
    from app.core import integrations
    return integrations.claude_projects_dir()

def _ivyea_sessions_dir() -> _Path | None:
    from app.core import integrations
    return integrations.ivyea_sessions_dir()

def _dsh_sessions_dir() -> _Path | None:
    from app.core import integrations
    return integrations.dsh_sessions_dir()
_LOCAL_TZ = _timezone(_timedelta(hours=8))
_KIRO_DEFAULT_CONTEXT_TOKENS = 200_000

# Pricing per 1M tokens (input, output) in USD. Keys are lowercase.
# Anthropic 一档按官方价目表（2026-06 口径）：Fable 5 是 10/50，Opus 家族 5/25，
# Sonnet 3/15，Haiku 1/5。**别照搬旧记忆里的 15/75** —— 那是早已作废的 Opus 3 价，
# 会把 opus 成本整体高估 3 倍。
_PRICING = {
    # Anthropic Claude
    "claude-fable-5": (10, 50), "claude-mythos-5": (10, 50),
    "claude-opus-5": (5, 25),
    "claude-opus-4-8": (5, 25), "claude-opus-4-7": (5, 25), "claude-opus-4-6": (5, 25),
    "claude-opus-4.5": (5, 25), "claude-opus-4": (5, 25),
    "claude-sonnet-5": (3, 15),
    "claude-sonnet-4-6": (3, 15), "claude-sonnet-4-5": (3, 15), "claude-sonnet-4": (3, 15),
    "claude-sonnet-4.5": (3, 15), "claude-3.7-sonnet": (3, 15), "claude-3-5-sonnet": (3, 15),
    "claude-haiku-4-5": (1, 5), "claude-haiku-4.5": (1, 5), "claude-3-5-haiku": (1, 5),
    # OpenAI
    "gpt-5.5": (2, 10), "gpt-5.4": (2, 10), "gpt-5": (2, 10),
    "gpt-5-codex": (2, 10), "gpt-5.3-codex": (2, 10),
    "gpt-4o": (2.5, 10), "gpt-4o-mini": (0.15, 0.6), "o3": (2, 8), "o4-mini": (1.1, 4.4),
    "gpt-image-2": (0, 0),  # per-image pricing, not token-based
    # DeepSeek
    "deepseek-chat": (0.27, 1.1), "deepseek-reasoner": (0.55, 2.19), "deepseek-3.2": (0.27, 1.1),
    "deepseek-v4-pro": (0.55, 2.19), "deepseek-v4-flash": (0.27, 1.1),
    # xAI
    "grok-4.5": (3, 15), "grok-4": (3, 15),
    # MiniMax
    "minimax-m2.7": (0.5, 2), "minimax/minimax-m2.7": (0.5, 2), "minimax-m2": (0.5, 2),
    # Kimi / Moonshot
    "moonshotai/kimi-k2.6": (1, 4), "kimi-k2.6": (1, 4), "kimi-k2.5": (1, 4), "kimi-k2": (0.6, 2.5),
    # Xiaomi MiMo
    "mimo-v2.5-pro": (0.3, 1.2), "mimo-v2-pro": (0.3, 1.2), "mimo": (0.3, 1.2),
    # Misc / OpenRouter-style
    "qwen3-coder-next": (0.5, 2), "qwen3-coder": (0.5, 2),
    "gemini-2.0-flash": (0.1, 0.4), "gemini-2.5-pro": (1.25, 5),
    "llama-3.3-70b": (0.59, 0.79), "glm-4.6": (0.6, 2.2), "glm-4.5": (0.6, 2.2),
}
_DEFAULT_PRICE = (1, 4)  # conservative mid-tier fallback for unknown models


def _price_for(model: str) -> tuple:
    """Resolve pricing for a model name via longest-key prefix/substring match.

    Iterating longest keys first avoids a short key (e.g. 'gpt-5') shadowing a
    more specific one (e.g. 'gpt-5.4'). Unknown models fall back to a
    conservative mid-tier price rather than the old sonnet-level (3,15),
    which over-counted cheap models ~10×.
    """
    key = (model or "").lower()
    if not key:
        return _DEFAULT_PRICE
    for k in sorted(_PRICING, key=len, reverse=True):
        if k in key or key in k:
            return _PRICING[k]
    return _DEFAULT_PRICE


def _estimate_cost(model: str, inp: int, out: int, cache_read: int = 0, cache_write: int = 0) -> float:
    """Estimate cost in USD. cache_read = 0.1× input rate; cache_write = 1.25×."""
    prices = _price_for(model)
    return (
        inp * prices[0]
        + out * prices[1]
        + cache_read * prices[0] * 0.1
        + cache_write * prices[0] * 1.25
    ) / 1_000_000


# ── 会话文件增量缓存 ────────────────────────────────────────────────────
# Token 面板每 30 秒拉一次，而 ~/.claude/projects 实测 2.1G、单个活跃会话 275MB。
# 以前每次请求都把所有 jsonl 从头 json.loads 一遍：一次 12 秒，面板总要等很久。
# jsonl 只会追加，所以按文件记住「读到第几个字节 + 已累计的数」，下次只读新增那段；
# 文件变小 / 换了 inode（被重写）才从头读。只吃完整的行，写了一半的末行留到下次。
import threading as _threading

_JSONL_CACHE: dict = {}
_JSONL_LOCK = _threading.RLock()


def _jsonl_incremental(path, state_init, consume, prefilter: bytes):
    """读 path 里自上次以来新增的完整行，逐行交给 consume(state, obj)。返回 state。

    prefilter：不含这段字节的行直接跳过，不做 json.loads（大头是工具输出，几十 MB 一行）。
    """
    import json as _json
    key = str(path)
    st = path.stat()
    ent = _JSONL_CACHE.get(key)
    if (ent is None or ent["ino"] != st.st_ino or st.st_size < ent["offset"]):
        ent = {"ino": st.st_ino, "offset": 0, "state": state_init()}
    tail = b""
    if st.st_size > ent["offset"]:
        state = ent["state"]
        with open(path, "rb") as fh:
            fh.seek(ent["offset"])
            offset = ent["offset"]
            for line in fh:
                if not line.endswith(b"\n"):
                    tail = line  # 末行没有换行：可能还在写，也可能文件就这样结尾
                    break
                offset += len(line)
                if prefilter not in line:
                    continue
                try:
                    consume(state, _json.loads(line))
                except Exception:
                    continue
        ent["offset"] = offset
    _JSONL_CACHE[key] = ent
    if tail and prefilter in tail:
        # 末行能解析就临时算上（不推进偏移、不写回缓存），写了一半的解析失败就忽略
        try:
            obj = _json.loads(tail)
        except Exception:
            return ent["state"]
        import copy as _copy
        tmp = _copy.deepcopy(ent["state"])
        try:
            consume(tmp, obj)
        except Exception:
            return ent["state"]
        return tmp
    return ent["state"]


def _claude_state():
    return {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "model_tokens": {}}


def _claude_consume(state: dict, d) -> None:
    msg = d.get("message", {}) if isinstance(d, dict) else None
    if not isinstance(msg, dict):
        return
    usage = msg.get("usage", {})
    if not usage:
        return
    inp = usage.get("input_tokens", 0) or 0
    c_read = usage.get("cache_read_input_tokens", 0) or 0
    c_write = usage.get("cache_creation_input_tokens", 0) or 0
    out = usage.get("output_tokens", 0) or 0
    state["input"] += inp
    state["cache_read"] += c_read
    state["cache_write"] += c_write
    state["output"] += out
    m = msg.get("model")
    if m and not str(m).startswith("<"):
        mt = state["model_tokens"]
        mt[m] = mt.get(m, 0) + inp + out + c_read + c_write


def _scan_claude_sessions(since: float) -> list:
    """Scan Claude Code jsonl sessions for usage data (incremental, cached per file)."""
    results = []
    root = _claude_projects()
    if root is None:
        return results
    with _JSONL_LOCK:
        for jsonl in root.rglob("*.jsonl"):
            try:
                ts = jsonl.stat().st_mtime
                if ts < since:
                    continue
                # 按"哪个模型烧掉的 token 最多"定这个会话的归属，而不是取文件里第一个 model。
                # 取第一个会踩到 `<synthetic>` —— Claude Code 把配额提示/报错这类本地构造的
                # 消息也写成 message.model，它排在真实回合前面，于是整个会话被记到一个不存在
                # 的"模型"名下（改之前有 55 亿 token 挂在 `<synthetic>` 上）。
                s = _jsonl_incremental(jsonl, _claude_state, _claude_consume, b'"usage"')
            except OSError:
                continue
            mt = s["model_tokens"]
            model = max(mt, key=mt.get) if mt else None
            if s["input"] > 0 or s["output"] > 0 or s["cache_read"] > 0 or s["cache_write"] > 0:
                results.append({
                    "ts": ts,
                    "model": model or "claude-code",
                    "input": s["input"],
                    "output": s["output"],
                    "cache_read": s["cache_read"],
                    "cache_write": s["cache_write"],
                })
    return results


def _codex_state():
    return {"usage": None, "ts": None}


def _codex_consume(state: dict, d) -> None:
    if not isinstance(d, dict):
        return
    payload = d.get("payload") or {}
    if payload.get("type") != "token_count":
        return
    info = payload.get("info") or {}
    total_usage = info.get("total_token_usage") or {}
    if not total_usage:
        return
    state["usage"] = total_usage
    raw_ts = d.get("timestamp")
    ts = None
    if raw_ts:
        try:
            ts = _datetime.fromisoformat(raw_ts.replace("Z", "+00:00")).timestamp()
        except Exception:
            ts = None
    state["ts"] = ts


def _read_codex_rollout_usage(path: str) -> dict | None:
    """Return final token_count from a Codex rollout jsonl when available (incremental)."""
    if not path:
        return None
    p = _Path(path)
    if not p.exists():
        return None
    try:
        with _JSONL_LOCK:
            state = _jsonl_incremental(p, _codex_state, _codex_consume, b"token_count")
    except Exception:
        return None
    usage = state["usage"]
    if not usage:
        return None
    return {
        "ts": state["ts"],
        "input": int(usage.get("input_tokens") or 0),
        "output": int(usage.get("output_tokens") or 0),
        "total": int(usage.get("total_tokens") or 0),
    }


def _parse_iso_ts(value: str | None) -> float | None:
    if not value:
        return None
    raw = value.replace("Z", "+00:00")
    if "." in raw:
        head, tail = raw.split(".", 1)
        zone = ""
        if "+" in tail:
            frac, rest = tail.split("+", 1)
            zone = "+" + rest
        elif "-" in tail[1:]:
            frac, rest = tail.rsplit("-", 1)
            zone = "-" + rest
        else:
            frac = tail
        raw = f"{head}.{frac[:6]}{zone}"
    try:
        return _datetime.fromisoformat(raw).timestamp()
    except Exception:
        return None


def _scan_kiro_cli_sessions(since: float) -> list:
    """Estimate Kiro CLI token usage from saved context usage percentages."""
    import json as _json
    results = []
    sessions_root = _kiro_cli_sessions()
    if sessions_root is None or not sessions_root.exists():
        return results

    def _collect_context_percentages(node, out: list):
        if isinstance(node, dict):
            val = node.get("context_usage_percentage")
            if isinstance(val, (int, float)) and val > 0:
                out.append(float(val))
            for child in node.values():
                _collect_context_percentages(child, out)
        elif isinstance(node, list):
            for child in node:
                _collect_context_percentages(child, out)

    def _collect_metering_credits(node) -> float:
        total = 0.0
        if isinstance(node, dict):
            usage = node.get("metering_usage")
            if isinstance(usage, list):
                for item in usage:
                    if not isinstance(item, dict):
                        continue
                    unit = str(item.get("unit") or item.get("unitPlural") or "").lower()
                    value = item.get("value")
                    if "credit" in unit and isinstance(value, (int, float)):
                        total += float(value)
            for child in node.values():
                total += _collect_metering_credits(child)
        elif isinstance(node, list):
            for child in node:
                total += _collect_metering_credits(child)
        return total

    for snap in sessions_root.glob("*.json"):
        if snap.stat().st_mtime < since:
            continue
        try:
            data = _json.loads(snap.read_text(encoding="utf-8"))
        except Exception:
            continue
        ts = _parse_iso_ts(data.get("updated_at")) or snap.stat().st_mtime
        if ts < since:
            continue
        percentages: list[float] = []
        _collect_context_percentages(data, percentages)
        estimated_input = sum(int((pct / 100) * _KIRO_DEFAULT_CONTEXT_TOKENS) for pct in percentages)
        if estimated_input <= 0:
            continue
        results.append({
            "ts": ts,
            "model": "kiro-cli-estimate",
            "input": estimated_input,
            "output": 0,
            "turns": len(percentages),
            "credits": round(_collect_metering_credits(data), 6),
        })
    return results


def _append_coverage(rows: list, source: str, path: _Path, status: str, sessions: int = 0, total_tokens: int = 0, credits: float = 0.0):
    rows.append({
        "source": source,
        "path": str(path),
        "status": status,
        "sessions": sessions,
        "total_tokens": total_tokens,
        "credits": round(credits, 6),
    })


# ── Token source registry ────────────────────────────────────────────────────
# Each scanner reads ONE upstream tool's local store and yields flat records:
#   {ts, model, input, output, agent, source, credits, cache_read, cache_write}
# Plus a coverage dict describing what was found. To add a NEW tool later,
# write a scanner and register it in _TOKEN_SOURCES — nothing else changes.

def _rec(ts, model, inp, out, agent, source, credits=0.0, cache_read=0, cache_write=0):
    return {"ts": ts, "model": model, "input": inp, "output": out, "agent": agent,
            "source": source, "credits": credits, "cache_read": cache_read, "cache_write": cache_write}


def _scan_hermes(since: float):
    p = _hermes_db()
    if not (p and p.exists()):
        return [], {"source": "Hermes", "path": p, "status": "missing"}
    recs, total = [], 0
    try:
        conn = _sqlite3.connect(str(p))
        for row in conn.execute(
            """SELECT started_at, model, input_tokens, output_tokens, cache_read_tokens,
                      cache_write_tokens, reasoning_tokens, source
               FROM sessions WHERE started_at > ?""", (since,)).fetchall():
            inp = row[2] or 0
            out = (row[3] or 0) + (row[6] or 0)
            recs.append(_rec(row[0], row[1] or "hermes", inp, out, "Hermes",
                             f"Hermes/{row[7] or 'hermes'}", cache_read=row[4] or 0, cache_write=row[5] or 0))
            total += inp + out + (row[4] or 0) + (row[5] or 0)
        conn.close()
        return recs, {"source": "Hermes", "path": p, "status": "included", "sessions": len(recs), "total": total}
    except Exception as e:
        return recs, {"source": "Hermes", "path": p, "status": f"error: {e}"}


def _scan_kiro_gateway(since: float):
    p = _kiro_gw_db()
    if not (p and p.exists()):
        return [], {"source": "Kiro Gateway", "path": p, "status": "missing"}
    recs, total = [], 0
    try:
        conn = _sqlite3.connect(str(p))
        for row in conn.execute(
            "SELECT ts, model, prompt_tokens, completion_tokens, total_tokens, source FROM token_usage WHERE ts > ?",
            (since,)).fetchall():
            inp, out = row[2] or 0, row[3] or 0
            if not inp and not out and row[4]:
                inp, out = int(row[4] * 0.8), int(row[4] * 0.2)
            recs.append(_rec(row[0], row[1] or "kiro-gateway", inp, out, "Kiro", row[5] or "kiro-gateway"))
            total += inp + out
        conn.close()
        return recs, {"source": "Kiro Gateway", "path": p, "status": "included", "sessions": len(recs), "total": total}
    except Exception:
        return recs, {"source": "Kiro Gateway", "path": p, "status": "error"}


def _scan_kiro_cli(since: float):
    p = _kiro_cli_sessions()
    if not (p and p.exists()):
        return [], {"source": "Kiro CLI sessions", "path": p, "status": "missing"}
    recs, total, credits_seen = [], 0, 0.0
    try:
        for s in _scan_kiro_cli_sessions(since):
            c = s.get("credits") or 0.0
            recs.append(_rec(s["ts"], s["model"], s["input"], s["output"], "Kiro", "Kiro CLI estimate", credits=c))
            total += s["input"] + s["output"]
            credits_seen += c
        return recs, {"source": "Kiro CLI sessions", "path": p, "status": "estimated-from-context-usage",
                      "sessions": len(recs), "total": total, "credits": credits_seen}
    except Exception:
        return recs, {"source": "Kiro CLI sessions", "path": p, "status": "error"}


def _scan_codex_source(since: float, path_getter, agent: str, source_name: str):
    p = path_getter()
    if not (p and p.exists()):
        return [], {"source": source_name, "path": p, "status": "missing"}
    recs, total = [], 0
    try:
        conn = _sqlite3.connect(str(p))
        for row in conn.execute(
            """SELECT created_at, updated_at, model, tokens_used, rollout_path
               FROM threads WHERE tokens_used > 0 AND updated_at > ?""", (since,)).fetchall():
            usage = _read_codex_rollout_usage(row[4])
            if usage and usage["total"] > 0:
                ts, inp, out = usage["ts"] or row[1] or row[0], usage["input"], usage["output"]
            else:
                tot = row[3] or 0
                ts, inp, out = row[1] or row[0], int(tot * 0.8), int(tot * 0.2)
            recs.append(_rec(ts, row[2] or "codex", inp, out, agent, source_name))
            total += inp + out
        conn.close()
        return recs, {"source": source_name, "path": p, "status": "included", "sessions": len(recs), "total": total}
    except Exception:
        return recs, {"source": source_name, "path": p, "status": "error"}


def _scan_claude(since: float):
    p = _claude_projects()
    if not (p and p.exists()):
        return [], {"source": "Claude Code", "path": p, "status": "missing"}
    recs, total = [], 0
    try:
        for s in _scan_claude_sessions(since):
            recs.append(_rec(s["ts"], s["model"], s["input"], s["output"], "Claude Code", "Claude Code",
                             cache_read=s.get("cache_read", 0), cache_write=s.get("cache_write", 0)))
            total += s["input"] + s["output"] + s.get("cache_read", 0) + s.get("cache_write", 0)
        return recs, {"source": "Claude Code", "path": p, "status": "included", "sessions": len(recs), "total": total}
    except Exception:
        return recs, {"source": "Claude Code", "path": p, "status": "error"}


def _scan_ivyea_agent(since: float):
    """Scan ivyea-agent 的会话账本 ~/.ivyea/sessions/<id>.json。

    **两套账，都要读**：
      · 顶层 ``usage`` = {prompt, completion, cost, turns}，只有 CLI 那条路
        （ivyea chat 的 meter）会写；
      · ``stats.usage`` = {prompt_tokens, completion_tokens, prompt_cache_hit_tokens}，
        由 ivyea_agent.sessions._merge_stats 逐轮累加，**serve/HTTP 那条路（工作台、
        /agents、ops 的自动链路）只写这一份，顶层 usage 恒为 {}**。

    只认顶层 usage 的话，如今绝大多数会话都会被当成"没有用量"整个跳过 —— 实测
    212 份会话里 16 份、共 3540 万 token 就是这么丢的。所以顶层为空时回落到
    stats.usage。

    ``prompt_tokens`` 走 OpenAI 兼容语义，**已经含缓存命中那部分**，所以拆成
    input = prompt - cache_hit、cache_read = cache_hit：总量不变，缓存列才有内容。

    这个目录里还混着 MCP 的结果转储（{doc,data} 那种），靠"两套账都没有数"筛掉。
    """
    import json as _json
    p = _ivyea_sessions_dir()
    if not (p and p.exists()):
        return [], {"source": "Ivyea Agent", "path": p, "status": "missing"}
    recs, total = [], 0
    try:
        for f in p.glob("*.json"):
            try:
                if f.stat().st_mtime < since:
                    continue
                d = _json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(d, dict):
                continue
            usage = d.get("usage")
            inp = out = cache_read = 0
            if isinstance(usage, dict) and usage:
                inp = int(usage.get("prompt") or usage.get("prompt_tokens") or 0)
                out = int(usage.get("completion") or usage.get("completion_tokens") or 0)
            if inp <= 0 and out <= 0:
                stats = d.get("stats")
                su = stats.get("usage") if isinstance(stats, dict) else None
                if isinstance(su, dict) and su:
                    prompt = int(su.get("prompt_tokens") or 0)
                    # 缓存命中是 prompt 的子集；min() 兜住 provider 报反的情况，
                    # 免得 input 变成负数把总量算小。
                    cache_read = max(0, min(prompt, int(su.get("prompt_cache_hit_tokens") or 0)))
                    inp = prompt - cache_read
                    out = int(su.get("completion_tokens") or 0)
            if inp <= 0 and out <= 0 and cache_read <= 0:
                continue
            ts = d.get("updated") or d.get("created") or f.stat().st_mtime
            try:
                ts = float(ts)
            except Exception:
                ts = f.stat().st_mtime
            recs.append(_rec(ts, d.get("model") or "ivyea-agent", inp, out,
                             "Ivyea Agent", "Ivyea Agent", cache_read=cache_read))
            total += inp + out + cache_read
        return recs, {"source": "Ivyea Agent", "path": p, "status": "included",
                      "sessions": len(recs), "total": total}
    except Exception as e:
        return recs, {"source": "Ivyea Agent", "path": p, "status": f"error: {e}"}


def _scan_dsh(since: float):
    """Scan DeepSeek Harness 会话 ~/.dsh/sessions/<proj>/<session>/session.jsonl.zstd。

    每个 ``assistant/message`` 事件带
    ``usage: {inputTokens, outputTokens, reasoningTokens, cacheReadTokens}``。
    reasoning 归到 output（和 Hermes 一样：思考 token 是按输出价计的）。

    这些文件是 zstd 压的，而 IvyeaOps 跑在系统 python 上、没有 zstandard 包 ——
    所以走 `zstd -dc` 子进程。没这个二进制就整源跳过并在覆盖表里说明，绝不静默归零。
    事件自带毫秒时间戳，按事件时间分桶，比按文件 mtime 准。
    """
    import json as _json
    import shutil as _shutil
    import subprocess as _subprocess
    p = _dsh_sessions_dir()
    if not (p and p.exists()):
        return [], {"source": "DeepSeek Harness", "path": p, "status": "missing"}
    zstd = _shutil.which("zstd")
    if not zstd:
        return [], {"source": "DeepSeek Harness", "path": p, "status": "error: 缺少 zstd 命令，无法解压会话"}
    recs, total = [], 0
    try:
        for f in p.rglob("session.jsonl.zstd"):
            if f.stat().st_mtime < since:
                continue
            try:
                raw = _subprocess.run([zstd, "-dc", str(f)], capture_output=True,
                                      timeout=60).stdout.decode("utf-8", "ignore")
            except Exception:
                continue
            # 一个会话可能横跨多天，按天聚合而不是整包记在最后一次修改时间上。
            per_day: dict = {}
            model = None
            for line in raw.splitlines():
                if not line.strip():
                    continue
                try:
                    d = _json.loads(line)
                except Exception:
                    continue
                data = d.get("data") or {}
                if not model and isinstance(data, dict) and data.get("model"):
                    model = data["model"]
                if d.get("type") != "assistant/message":
                    continue
                u = (data or {}).get("usage") or {}
                if not u:
                    continue
                ms = d.get("time")
                ts = (ms / 1000.0) if isinstance(ms, (int, float)) and ms > 1e11 else f.stat().st_mtime
                day = _datetime.fromtimestamp(ts, tz=_LOCAL_TZ).strftime("%Y-%m-%d")
                b = per_day.setdefault(day, {"ts": ts, "input": 0, "output": 0, "cache_read": 0})
                b["input"] += int(u.get("inputTokens") or 0)
                b["output"] += int(u.get("outputTokens") or 0) + int(u.get("reasoningTokens") or 0)
                b["cache_read"] += int(u.get("cacheReadTokens") or 0)
            for b in per_day.values():
                if b["input"] <= 0 and b["output"] <= 0 and b["cache_read"] <= 0:
                    continue
                recs.append(_rec(b["ts"], model or "deepseek-harness", b["input"], b["output"],
                                 "DeepSeek Harness", "DeepSeek Harness", cache_read=b["cache_read"]))
                total += b["input"] + b["output"] + b["cache_read"]
        return recs, {"source": "DeepSeek Harness", "path": p, "status": "included",
                      "sessions": len(recs), "total": total}
    except Exception as e:
        return recs, {"source": "DeepSeek Harness", "path": p, "status": f"error: {e}"}


# Registry of all token sources. Append a (name, scanner) here to add a tool.
_TOKEN_SOURCES = [
    ("Hermes", _scan_hermes),
    ("Kiro Gateway", _scan_kiro_gateway),
    ("Kiro CLI", _scan_kiro_cli),
    ("Codex", lambda since: _scan_codex_source(since, _codex_db, "Codex", "Codex")),
    ("Feishu Codex", lambda since: _scan_codex_source(since, _feishu_codex_db, "Hermes", "Hermes/Feishu Codex Relay")),
    ("Claude Code", _scan_claude),
    ("Ivyea Agent", _scan_ivyea_agent),
    ("DeepSeek Harness", _scan_dsh),
]


def iter_all_records(since: float):
    """Scan every registered source. Returns (records, coverage_rows).

    Single source of truth shared by the live endpoint and the archiver.
    """
    all_recs: list = []
    coverage: list = []
    for _name, scanner in _TOKEN_SOURCES:
        try:
            recs, cov = scanner(since)
        except Exception as e:  # a broken scanner must not kill the rest
            recs, cov = [], {"source": _name, "path": None, "status": f"error: {e}"}
        all_recs.extend(recs)
        p = cov.get("path")
        _append_coverage(coverage, cov["source"], p if p is not None else _Path("(unconfigured)"),
                         cov["status"], cov.get("sessions", 0), cov.get("total", 0), cov.get("credits", 0.0))
    return all_recs, coverage


def warm_token_cache() -> None:
    """开机后台预热：把会话文件先读一遍，第一次打开监控页就不用等十几秒。"""
    try:
        iter_all_records(time.time() - 730 * 86400)
    except Exception:
        logger.debug("warm_token_cache 失败（旁路，已忽略）", exc_info=True)


def summary() -> dict:
    """Token usage stats from ALL sources on this server."""
    now = time.time()
    today_key = _datetime.fromtimestamp(now, tz=_LOCAL_TZ).strftime("%Y-%m-%d")
    daily_map: dict = {}
    weekly_map: dict = {}
    monthly_map: dict = {}
    model_map: dict = {}
    agent_map: dict = {}
    today_agent_map: dict = {}
    coverage: list = []
    # Running grand totals across ALL ingested rows (full window, every source).
    totals = {"sessions": 0, "input_tokens": 0, "output_tokens": 0,
              "cache_read_tokens": 0, "cache_write_tokens": 0,
              "total_tokens": 0, "cost_usd": 0.0}

    def _bump(m: dict, key: str, inp: int, out: int, cost: float, source: str | None = None,
              credits: float = 0.0, cache_read: int = 0, cache_write: int = 0):
        if key not in m:
            m[key] = {
                "sessions": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "cache_read_tokens": 0,
                "cache_write_tokens": 0,
                "total_tokens": 0,
                "cost_usd": 0.0,
                "credits": 0.0,
                "sources": set(),
            }
        m[key]["sessions"] += 1
        m[key]["input_tokens"] += inp
        m[key]["output_tokens"] += out
        m[key]["cache_read_tokens"] += cache_read
        m[key]["cache_write_tokens"] += cache_write
        m[key]["total_tokens"] += inp + out + cache_read + cache_write
        m[key]["cost_usd"] = round(m[key]["cost_usd"] + cost, 4)
        m[key]["credits"] = round(m[key]["credits"] + credits, 6)
        if source:
            m[key]["sources"].add(source)

    def _add(ts: float, model: str, inp: int, out: int, agent: str, source: str, credits: float = 0.0, cache_read: int = 0, cache_write: int = 0):
        dt = _datetime.fromtimestamp(ts, tz=_LOCAL_TZ)
        day = dt.strftime("%Y-%m-%d")
        week = dt.strftime("%Y-W%W")
        month = dt.strftime("%Y-%m")
        # **缓存也是 token。** 少算它就没法跨工具比：Claude Code 每次请求的裸
        # input_tokens 只有几个 token，整段上下文都记在 cache_read 里；而 Codex 上报的
        # input_tokens 本身就含 cached_input_tokens（实测 96.5% 是缓存）。只算 in+out
        # 等于把 Claude 的量抹成 0、把 Codex 的照单全收 —— 排行榜会整个反过来。
        total = inp + out + cache_read + cache_write
        cost = _estimate_cost(model, inp, out, cache_read, cache_write)
        for key, m in [(day, daily_map), (week, weekly_map), (month, monthly_map)]:
            if key not in m:
                m[key] = {"sessions": 0, "input_tokens": 0, "output_tokens": 0,
                          "cache_read_tokens": 0, "cache_write_tokens": 0,
                          "total_tokens": 0, "cost_usd": 0.0}
            m[key]["sessions"] += 1
            m[key]["input_tokens"] += inp
            m[key]["output_tokens"] += out
            m[key]["cache_read_tokens"] += cache_read
            m[key]["cache_write_tokens"] += cache_write
            m[key]["total_tokens"] += total
            m[key]["cost_usd"] = round(m[key]["cost_usd"] + cost, 4)
        _bump(agent_map, agent, inp, out, cost, source, credits, cache_read, cache_write)
        if day == today_key:
            _bump(today_agent_map, agent, inp, out, cost, source, credits, cache_read, cache_write)
        # Model breakdown — same full window as agents (口径统一).
        if model:
            if model not in model_map:
                model_map[model] = {"sessions": 0, "total_tokens": 0, "cost_usd": 0.0}
            model_map[model]["sessions"] += 1
            model_map[model]["total_tokens"] += total
            model_map[model]["cost_usd"] = round(model_map[model]["cost_usd"] + cost, 4)
        # Grand totals.
        totals["sessions"] += 1
        totals["input_tokens"] += inp
        totals["output_tokens"] += out
        totals["cache_read_tokens"] += cache_read
        totals["cache_write_tokens"] += cache_write
        totals["total_tokens"] += total
        totals["cost_usd"] = round(totals["cost_usd"] + cost, 4)

    # Full lookback window — 2 years covers all current data with headroom.
    since = now - 730 * 86400

    # --- Live scan: every registered source (single source of truth) ---
    live_records, coverage = iter_all_records(since)
    seen_live_day_source = set()  # (day, source) present in live data
    for r in live_records:
        day = _datetime.fromtimestamp(r["ts"], tz=_LOCAL_TZ).strftime("%Y-%m-%d")
        seen_live_day_source.add((day, r["source"]))
        _add(r["ts"], r["model"], r["input"], r["output"], r["agent"], r["source"],
             r["credits"], r["cache_read"], r["cache_write"])

    # --- Archive backfill: replay archived rows for (day, source) pairs the
    # live scan did NOT cover, so history survives even after a tool is deleted.
    try:
        from app.services import token_archive
        backfill_sources: dict = {}
        for ar in token_archive.load_records(since):
            if (ar["day"], ar["source"]) in seen_live_day_source:
                continue  # live data wins for days still readable
            _add(ar["ts"], ar["model"], ar["input"], ar["output"], ar["agent"],
                 ar["source"], ar.get("credits", 0.0), ar.get("cache_read", 0), ar.get("cache_write", 0))
            agg = backfill_sources.setdefault(ar["source"], 0)
            backfill_sources[ar["source"]] = (agg + ar["input"] + ar["output"]
                                              + ar.get("cache_read", 0) + ar.get("cache_write", 0))
        for src, tok in sorted(backfill_sources.items()):
            coverage.append({"source": f"{src} (归档)", "path": "token_archive.sqlite3",
                             "status": "from-archive", "sessions": 0,
                             "total_tokens": tok, "credits": 0})
    except Exception:
        logger.debug("backfill_sources: dict = {} 失败（旁路，已忽略）", exc_info=True)

    # Format output
    def _to_list(m, key_name):
        return sorted([{key_name: k, **v} for k, v in m.items()], key=lambda x: x[key_name], reverse=True)

    def _agent_list(m: dict):
        rows = []
        for k, v in m.items():
            row = {kk: vv for kk, vv in v.items() if kk != "sources"}
            row["agent"] = k
            row["sources"] = sorted(v.get("sources") or [])
            rows.append(row)
        return sorted(rows, key=lambda x: x["total_tokens"], reverse=True)

    # 前端日历热力图要画满 26 周（182 天），截到 90 条就有一半格子是空的。
    daily = _to_list(daily_map, "day")[:400]
    weekly = _to_list(weekly_map, "week")[:26]
    monthly = _to_list(monthly_map, "month")[:12]
    models = sorted(
        [{"model": k, **v} for k, v in model_map.items()],
        key=lambda x: x["total_tokens"], reverse=True
    )[:30]

    return {
        "totals": totals,
        "daily": daily,
        "weekly": weekly,
        "monthly": monthly,
        "models": models,
        "agents": _agent_list(agent_map),
        "today_agents": _agent_list(today_agent_map),
        "coverage": coverage,
        "timezone": "Asia/Shanghai",
    }
