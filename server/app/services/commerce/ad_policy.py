"""复核时只信任服务器保存的候选和实时、有效的促销日历。"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Dict, Optional

from app.services import lingxing_service as gw, promotions_service
from . import ad_rules


def get_opt_run(run_id: str) -> Optional[Dict[str, Any]]:
    conn = gw.connect()
    try:
        cur = conn.execute("SELECT * FROM lingxing_optimizer_runs WHERE id=?", (run_id,))
        row = cur.fetchone()
        if not row:
            return None
        cols = [c[0] for c in cur.description]
        d = dict(zip(cols, row))
    finally:
        conn.close()
    try:
        d["result"] = json.loads(d.pop("result_json") or "null")
    except Exception:
        d["result"] = None
    return d


async def promotion(sid, *, force=True):
    result = await promotions_service.board([int(sid)], horizon_days=1, force=force, caller="ad-reconciliation")
    if int(sid) not in result.get("scope", {}).get("sids", []) or result.get("errors"):
        raise gw.LingXingError("促销日历不完整，暂停自动档")
    freshness = result.get("freshness") or {}
    if not freshness.get("known") or freshness.get("stale"):
        return True
    return any(row.get("phase") not in {"closed", "ended", "upcoming"} for row in result.get("items", []))


def verify_candidate(intent):
    """原始建议必须仍在服务器的引擎历史中，不接受从浏览器自报的战绩。"""
    intent.pop("verified_rule", None)
    key = ad_rules.rule_of(intent)
    run_id = (intent.get("opt") or {}).get("run_id")
    if not key or not isinstance(run_id, str):
        return
    run = get_opt_run(run_id)
    if not run or run["status"] != "done" or str(run["sid"]) != str(intent["sid"]):
        return
    field = ad_rules.RULES[key][2]
    for candidate in (run.get("result") or {}).get("candidates", []):
        payload = candidate.get("payload") or {}
        if (payload.get("op_type") == intent["op_type"]
                and str(payload.get("target_id")) == str(intent["target_id"])
                and candidate.get("current", {}).get(field) == intent["before"][field]
                and candidate.get("proposed", {}).get(field) == intent["change"][field]):
            intent["verified_rule"] = {"key": key, "run_id": run_id,
                                       "at": datetime.fromisoformat(run["finished_at"]).timestamp(),
                                       "target_acos": float((payload.get("opt") or {}).get("target_acos") or 0)}
            intent["opt"] = payload.get("opt")
            return
