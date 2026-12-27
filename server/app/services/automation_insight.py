"""自动化的「往深里看」：跨多次运行的走势、问题台账、运行健康、接下来什么时候跑、全板块待处理。

原来每个环节只看得到**最近一次**的结论（2026-12-15 维护者：「每一个功能都能深度延展下去，但是现在
就这些东西」）。可是每次运行的报告都存着，条目又有稳定编号（auto_reports.model.key_of）—— 同一件事
第几次出现、哪天开始、什么时候没了，都算得出来，只是以前没人算。

这里全是纯函数：输入是已经取出来的运行记录（schedules.list_runs 那种行：started / finished / status /
report / error），不碰库、不认识具体环节，任何环节（包括以后新加的）都一样适用。取数在 automation.py。
"""
from __future__ import annotations

from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

_LEVEL_RANK = {"high": 0, "mid": 1, "low": 2}


def _done(runs: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """跑完了的（不含在跑的），按时间正序。"""
    return sorted((r for r in runs if r.get("status") != "running"), key=lambda r: float(r.get("started") or 0))


def _seconds(r: Dict[str, Any]) -> int:
    f, s = float(r.get("finished") or 0), float(r.get("started") or 0)
    return max(0, round(f - s)) if f and s else 0


def trend(runs: Iterable[Dict[str, Any]], limit: int = 30) -> List[Dict[str, Any]]:
    """每次运行一个点：几条、新几条、没了几条、结论、用时。正序，最多 ``limit`` 个。"""
    out = []
    for r in _done(runs)[-limit:]:
        rep = r.get("report") or {}
        failed = r.get("status") in ("error", "timeout", "unknown", "partial", "pending")
        out.append({
            "id": r.get("id"), "at": float(r.get("started") or 0), "status": r.get("status"),
            "verdict": rep.get("verdict") or ("error" if failed else "ok" if r.get("status") == "done" else "nodata"),
            "count": len(rep.get("items") or []), "new": int(rep.get("new_count") or 0),
            "gone": len(rep.get("gone") or []), "seconds": _seconds(r),
        })
    return out


def health(runs: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    """成功率、平均用时、最近一次失败、连着失败了几次。"""
    rows = _done(runs)
    done = [r for r in rows if r.get("status") == "done"]
    failed = [r for r in rows if r.get("status") in ("error", "timeout")]
    secs = [_seconds(r) for r in done if _seconds(r)]
    streak = 0
    for r in reversed(rows):
        if r.get("status") not in ("error", "timeout"):
            break
        streak += 1
    last_err = failed[-1] if failed else None
    judged = len(done) + len(failed)
    return {
        "runs": len(rows), "done": len(done), "failed": len(failed),
        "skipped": sum(1 for r in rows if r.get("status") in ("skipped", "stopped")),
        "success_rate": round(len(done) / judged, 3) if judged else None,
        "avg_seconds": round(sum(secs) / len(secs)) if secs else None,
        "fail_streak": streak,
        "last_error": {"at": float(last_err.get("started") or 0),
                       "message": str(last_err.get("error") or (last_err.get("report") or {}).get("headline") or "")[:300]}
        if last_err else None,
    }


def ledger(runs: Iterable[Dict[str, Any]], muted: Optional[Dict[str, Any]] = None, *, resolved_limit: int = 20) -> Dict[str, Any]:
    """问题台账：跨多次运行把同一条（按条目编号）串起来。

    * 还开着的 = 最近一次报告里还在；带「哪天第一次出现 / 一共出现几次 / 连着几次」，连着越多越该处理；
    * 已解决 = 以前出现过、最近一次没有了；「解决于」取它消失后的第一次运行；
    * 只看有报告的运行（失败、没数据的那几次不算「没了」：没取到数不等于问题解决了）。
    """
    muted = muted or {}
    rows = [r for r in _done(runs) if r.get("status") == "done" and isinstance(r.get("report"), dict)
            and r["report"].get("verdict") in ("act", "ok")]
    seen: Dict[str, Dict[str, Any]] = {}
    present: List[set] = []
    for r in rows:
        at = float(r.get("started") or 0)
        ids = set()
        for it in r["report"].get("items") or []:
            iid = str(it.get("id") or "")
            if not iid:
                continue
            ids.add(iid)
            e = seen.setdefault(iid, {"id": iid, "first_at": at, "times": 0})
            e.update(title=it.get("title") or e.get("title") or iid, level=it.get("level") or "mid",
                     group=it.get("group") or "", why=str(it.get("why") or "")[:240], last_at=at, run_id=r.get("id"))
            e["times"] += 1
        present.append(ids)
    if not rows:
        return {"runs": 0, "since": None, "open": [], "resolved": [], "muted": len(muted)}
    latest = present[-1]
    open_rows, resolved = [], []
    for iid, e in seen.items():
        if iid in muted:
            continue
        if iid in latest:
            streak = 0
            for ids in reversed(present):
                if iid not in ids:
                    break
                streak += 1
            open_rows.append({**e, "streak": streak})
        else:
            idx = max(i for i, ids in enumerate(present) if iid in ids)
            resolved.append({**e, "resolved_at": float(rows[idx + 1].get("started") or 0)})
    open_rows.sort(key=lambda e: (_LEVEL_RANK.get(e["level"], 1), -e["streak"], -e["times"], e["first_at"]))
    resolved.sort(key=lambda e: -e["resolved_at"])
    return {"runs": len(rows), "since": float(rows[0].get("started") or 0), "open": open_rows,
            "resolved": resolved[:resolved_limit], "resolved_total": len(resolved), "muted": len(muted)}


def upcoming(entries: Iterable[Tuple[str, str, str]], next_fire: Callable[[str, float], float], now: float,
             *, days: int = 7, per_step: int = 7, limit: int = 40) -> List[Dict[str, Any]]:
    """接下来 ``days`` 天里谁什么时候跑。``entries`` = (环节 id, 名字, cron)；``next_fire`` 从外面给（schedules 的）。"""
    end = now + days * 86400
    out = []
    for sid, name, cron in entries:
        t = now
        for _ in range(per_step):
            try:
                t = next_fire(cron, t)
            except Exception:  # noqa: BLE001 —— 写坏的 cron 不拖垮整张表
                break
            if t > end:
                break
            out.append({"step": sid, "name": name, "at": t})
    out.sort(key=lambda x: x["at"])
    return out[:limit]


def todo(latest: Iterable[Tuple[Dict[str, Any], Optional[Dict[str, Any]], str]], *, limit: int = 12) -> List[Dict[str, Any]]:
    """全板块要处理的：各环节最近一次报告里 high / mid 的条目，按轻重、连着几次排。

    ``latest`` = (环节视图, 它最近一次的报告, 那次运行的 id)。低优先级的不进来 —— 这一栏是「现在该做什么」，
    不是把所有报告再抄一遍。
    """
    out = []
    for view, rep, run_id in latest:
        if not rep or rep.get("verdict") != "act":
            continue
        for it in rep.get("items") or []:
            if it.get("level") not in ("high", "mid"):
                continue
            out.append({"step": view.get("id"), "step_name": view.get("name"), "run_id": run_id, "id": it.get("id"),
                        # 哪次的结论：环节停了以后最后那份还在这儿，界面要说清是几号的，别当成「现在」的事
                        "at": float((view.get("last") or {}).get("at") or rep.get("at") or 0),
                        "stale": view.get("state") not in ("normal", "trial", "error"),
                        "title": it.get("title"), "level": it.get("level"), "why": str(it.get("why") or "")[:200],
                        "streak": int(it.get("streak") or 1), "is_new": bool(it.get("is_new")),
                        "actions": len(it.get("actions") or [])})
    out.sort(key=lambda x: (_LEVEL_RANK.get(x["level"], 1), -x["streak"], not x["is_new"]))
    return out[:limit]
