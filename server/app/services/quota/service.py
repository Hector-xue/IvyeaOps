"""额度监控的服务层：缓存、刷新、低额度提醒。不认是哪一家 —— 全经 registry 里的适配器。

刷新节奏照 VibeBar：**随机 20–40 分钟一次**（不整点、不高频），全挂时退避（×1.8，最长 150 分钟）；
手动刷新 10 秒冷却，防连点。读额度都是起本机命令行、走它们自己的本地接口，不花额度。

提醒：剩余额度第一次跌到阈值（默认 20% / 10% / 5%）时，收件箱出一条（收件箱现读这里的缓存，不另起进程），
并发一条「额度快用完」通知 —— 通知事件默认不开（不做设置的老用户和以前一样），在通知设置里勾上才发。
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.core.errors import ServiceError

from . import forecast, registry
from .model import failure

logger = logging.getLogger("ivyea.services.quota")

PER_PROVIDER_TIMEOUT_S = 60
COOLDOWN_S = 10
INTERVAL_MIN = (20, 40)
BACKOFF, BACKOFF_MAX_MIN = 1.8, 150
DEFAULT_THRESHOLDS = (20, 10, 5)
NOTIFY_EVENT = "quota.low"

_lock: Optional[asyncio.Lock] = None  # 第一次用时再建：py3.9 的 Lock() 在模块导入时要拿事件循环，前面 asyncio.run 过就报错


def _get_lock() -> asyncio.Lock:
    global _lock
    if _lock is None:
        _lock = asyncio.Lock()
    return _lock
_state: Dict[str, Any] = {"snapshots": {}, "refreshed_at": 0.0, "next_at": 0.0, "alerted": {}, "history": {},
                          "loaded": False}
#: 落盘的键（history = 额度预估用的样本，见 forecast.py）
_PERSIST = ("snapshots", "refreshed_at", "alerted", "history")
_last_manual = 0.0


# ── 设置 ─────────────────────────────────────────────────────────────────────

def auto_enabled() -> bool:
    from app.core import hub_settings
    return bool(hub_settings.get("quota_auto_refresh", True))


def thresholds() -> List[int]:
    from app.core import hub_settings
    raw = str(hub_settings.get("quota_alert_pct") or "").strip()
    vals = []
    for part in raw.replace("，", ",").split(","):
        try:
            v = int(float(part))
        except ValueError:
            continue
        if 0 < v < 100:
            vals.append(v)
    return sorted(set(vals), reverse=True) or list(DEFAULT_THRESHOLDS)


def save_settings(auto: Optional[bool] = None, alert_pct: Optional[List[int]] = None) -> Dict[str, Any]:
    from app.core import hub_settings
    updates: Dict[str, Any] = {}
    if auto is not None:
        updates["quota_auto_refresh"] = bool(auto)
    if alert_pct is not None:
        clean = sorted({int(v) for v in alert_pct if 0 < int(v) < 100}, reverse=True)
        if not clean:
            raise ServiceError(400, "提醒阈值至少留一个（1~99 之间的百分数）")
        updates["quota_alert_pct"] = ",".join(map(str, clean))
    if updates:
        hub_settings.save(updates)
    return view()


# ── 落盘（重启后页面不至于空着，提醒也不会重发）──────────────────────────────────

def _path() -> Path:
    from app.core.config import settings
    d = Path(settings.data_dir) / "quota"
    d.mkdir(parents=True, exist_ok=True)
    return d / "state.json"


def _load() -> None:
    if _state["loaded"]:
        return
    _state["loaded"] = True
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
        for k in _PERSIST:
            if k in data:
                _state[k] = data[k]
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as exc:
        logger.warning("额度缓存读不了，从空开始：%s", exc)


def _save() -> None:
    try:
        tmp = _path().with_suffix(".tmp")
        tmp.write_text(json.dumps({k: _state[k] for k in _PERSIST if k in _state}, ensure_ascii=False),
                       encoding="utf-8")
        tmp.replace(_path())
    except OSError as exc:
        logger.warning("额度缓存写不了：%s", exc)


# ── 刷新 ─────────────────────────────────────────────────────────────────────

async def _one(pid: str) -> Dict[str, Any]:
    p = registry.get(pid)
    assert p is not None
    started = time.time()
    # 没有命令行的（按量计费、问厂商公开接口的那几家）不用找可执行文件
    binary = registry.binary_of(p) if p.exe else ""
    if p.exe and not binary:
        snap = failure(p.id, p.label, "not_installed")
    else:
        try:
            snap = await asyncio.wait_for(p.fetch(binary), PER_PROVIDER_TIMEOUT_S)
        except asyncio.TimeoutError:
            snap = failure(p.id, p.label, "timeout")
        except Exception as exc:  # noqa: BLE001 — 一家坏了不拖垮别家，原因照实给出来
            logger.warning("读 %s 额度出错", pid, exc_info=True)
            snap = failure(p.id, p.label, "failed", raw=f"{type(exc).__name__}: {exc}")
    snap.fetched_at, snap.took_ms = time.time(), int((time.time() - started) * 1000)
    return snap.to_dict()


async def refresh(ids: Optional[List[str]] = None, *, manual: bool = False) -> Dict[str, Any]:
    """刷新（默认全部）。手动刷新有冷却：冷却内直接回当前缓存并标 cooldown。"""
    global _last_manual
    _load()
    if manual:
        left = COOLDOWN_S - (time.time() - _last_manual)
        if left > 0:
            return {**view(), "cooldown": round(left, 1)}
        _last_manual = time.time()
    targets = [i for i in (ids or registry.ids()) if registry.get(i)]
    async with _get_lock():
        results = await asyncio.gather(*(_one(i) for i in targets))
        for snap in results:
            _state["snapshots"][snap["id"]] = snap
            _remember(snap)
        _state["refreshed_at"] = time.time()
        fresh = _new_alerts()
        _save()
    for title, body, level in fresh:
        await _notify(title, body, level)
    return view()


def _remember(snap: Dict[str, Any]) -> None:
    """额度预估的样本：每个窗口记一笔（读失败的不记）。"""
    if snap.get("status") != "ok":
        return
    hist = _state.setdefault("history", {})
    for w in snap.get("windows") or []:
        k = forecast.key(snap["id"], w["key"])
        hist[k] = forecast.record(hist.get(k), float(w.get("used_pct") or 0), w.get("resets_at"),
                                  float(snap.get("fetched_at") or time.time()))


def _with_forecast(row: Dict[str, Any]) -> Dict[str, Any]:
    if not row.get("windows"):
        return row
    hist = _state.get("history") or {}
    at = float(row.get("fetched_at") or time.time())
    wins = []
    for w in row["windows"]:
        f = forecast.predict(hist.get(forecast.key(row["id"], w["key"])), float(w.get("used_pct") or 0),
                             w.get("resets_at"), at)
        wins.append({**w, "forecast": f})
    return {**row, "windows": wins}


def _crossed(left: float, levels: List[int]) -> Optional[int]:
    hit = [t for t in levels if left <= t]
    return min(hit) if hit else None


def low_windows() -> List[Dict[str, Any]]:
    """剩余额度跌到阈值内的窗口（收件箱和提醒共用这一份口径）。"""
    _load()
    levels = thresholds()
    out = []
    for snap in _state["snapshots"].values():
        if snap.get("status") != "ok":
            continue
        for w in snap.get("windows") or []:
            t = _crossed(float(w.get("left_pct", 100)), levels)
            if t is not None:
                out.append({"provider": snap["id"], "label": snap["label"], "window": w, "threshold": t,
                            "fetched_at": snap.get("fetched_at")})
    return out


def _alert_key(item: Dict[str, Any]) -> str:
    w = item["window"]
    # 同一个重置周期里同一档只提醒一次；重置后（resets_at 变了）重新计
    cycle = int((w.get("resets_at") or 0) // 3600)
    return f"{item['provider']}:{w['key']}:{cycle}"


def _new_alerts() -> List[tuple]:
    alerted: Dict[str, int] = _state["alerted"]
    out = []
    live = set()
    for it in low_windows():
        k = _alert_key(it)
        live.add(k)
        if k in alerted and alerted[k] <= it["threshold"]:
            continue                                  # 这一档（或更低的一档）已经提醒过
        alerted[k] = it["threshold"]
        out.append((title_of(it), body_of(it), "error" if it["threshold"] <= 5 else "warn"))
    for k in list(alerted):                           # 窗口重置了 / 额度回来了：清掉，下次跌下来再提醒
        if k not in live:
            alerted.pop(k, None)
    return out


def snapshot(pid: str) -> Optional[Dict[str, Any]]:
    """最近一次读到的某一家额度（没读过回 None）。"""
    _load()
    snap = (_state.get("snapshots") or {}).get(pid)
    return snap if isinstance(snap, dict) else None


def title_of(it: Dict[str, Any]) -> str:
    return f"{it['label']} {it['window']['label']}额度只剩 {round(it['window']['left_pct'])}%"


def body_of(it: Dict[str, Any]) -> str:
    resets = it["window"].get("resets_at")
    if not resets:
        return "重置时间没读到。"
    left = max(0, int(resets - time.time()))
    d, h, m = left // 86400, left % 86400 // 3600, left % 3600 // 60
    span = f"{d} 天 {h} 小时" if d else (f"{h} 小时 {m} 分" if h else f"{m} 分钟")
    return f"约 {span}后重置（{time.strftime('%m-%d %H:%M', time.localtime(resets))}）。"


async def _notify(title: str, body: str, level: str) -> None:
    from app.services import notify
    try:
        await notify.send(NOTIFY_EVENT, title, body, level=level)
    except Exception:  # noqa: BLE001 — 通知失败不影响刷新
        logger.warning("额度提醒发送失败", exc_info=True)


# ── 读 ───────────────────────────────────────────────────────────────────────

def view() -> Dict[str, Any]:
    _load()
    snaps = _state["snapshots"]
    in_use = _agent_in_use()
    providers = []
    for pid in registry.ids():
        p = registry.get(pid)
        row = dict(snaps.get(pid) or {"id": pid, "label": p.label if p else pid, "status": "pending",
                                      "windows": [], "left_pct": None})
        # 现在全局智能体用的就是这一家命令行：浮标优先显示它（有额度时），列表里标「在用」
        row["in_use"] = bool(p and p.agent and p.agent == in_use)
        # 额度接口读不到、跑起来却真撞上了的（比如 Grok 免费档的短时限流）：照实标出来，别显示成「有额度」
        row["hit"] = _recent_hit(p.agent) if p and p.agent else None
        providers.append(_with_forecast(row))
    return {
        "providers": providers,
        "refreshed_at": _state["refreshed_at"],
        "next_at": _state["next_at"] if auto_enabled() else 0,
        "auto": auto_enabled(),
        "thresholds": thresholds(),
        "interval_min": list(INTERVAL_MIN),
        "low": [{"provider": x["provider"], "key": x["window"]["key"], "threshold": x["threshold"]} for x in low_windows()],
    }


def reset_at_for_agent(agent_id: str) -> Optional[float]:
    """这家智能体用满了的窗口什么时候重置（取最晚的那个）。没有用满的 / 不知道返回 None。"""
    _load()
    for pid in registry.ids():
        p = registry.get(pid)
        if not p or p.agent != agent_id:
            continue
        snap = _state["snapshots"].get(pid) or {}
        full = [float(w["resets_at"]) for w in snap.get("windows") or []
                if float(w.get("used_pct") or 0) >= 99 and w.get("resets_at")]
        if full:
            return max(full)
    hit = _recent_hit(agent_id)
    return float(hit["until"]) if hit and hit.get("until") else None


def _recent_hit(agent_id: str) -> Optional[Dict[str, Any]]:
    try:
        from app.services.agent_backends import limits
        return limits.recent_hit(agent_id)
    except Exception:  # noqa: BLE001 —— 读不到就不标
        return None


def _agent_in_use() -> str:
    try:
        from app.services.agent_backends import registry as agents
        return agents.current_id()
    except Exception:  # noqa: BLE001 —— 读不到就不标
        return ""


def inbox_items() -> List[Dict[str, Any]]:
    out = []
    for it in low_windows():
        out.append({
            "id": "quota:" + _alert_key(it) + f":{it['threshold']}",
            "kind": "quota", "level": "crit" if it["threshold"] <= 5 else "warn",
            "title": title_of(it), "body": body_of(it),
            "ts": int(float(it.get("fetched_at") or time.time()) * 1000),
            "link": "/servmon#quota",
            "sticky": False,
        })
    return out


# ── 后台 ─────────────────────────────────────────────────────────────────────

def next_delay_s(failed_streak: int, rnd: random.Random = random) -> float:  # type: ignore[assignment]
    base = rnd.uniform(*INTERVAL_MIN)
    return min(base * (BACKOFF ** failed_streak), BACKOFF_MAX_MIN) * 60


async def scheduler_loop() -> None:
    """启动后 1~3 分钟先读一次，之后随机 20–40 分钟一次。关掉自动刷新时只空转（每 5 分钟看一眼开关）。"""
    _load()
    await asyncio.sleep(random.uniform(60, 180))
    streak = 0
    while True:
        if not auto_enabled():
            _state["next_at"] = 0
            await asyncio.sleep(300)
            continue
        try:
            v = await refresh()
            ok = [p for p in v["providers"] if p.get("status") in ("ok", "no_quota")]
            tried = [p for p in v["providers"] if p.get("error_kind") != "not_installed" and p.get("status") != "off"]
            streak = 0 if ok or not tried else streak + 1
        except Exception:  # noqa: BLE001
            logger.warning("额度后台刷新出错", exc_info=True)
            streak += 1
        delay = next_delay_s(streak)
        _state["next_at"] = time.time() + delay
        await asyncio.sleep(delay)
