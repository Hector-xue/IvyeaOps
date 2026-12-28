"""领星 controlled write execution (P3) — the safety-critical path.

A write never happens casually. Each proposed change becomes a **ticket** that
must clear, in order:

1. **Triple independent review** — three fresh LLM passes with distinct personas
   (data-rigour / devil's-advocate / business-balance); ALL must approve and the
   worst risk score must stay under threshold. (generate_text is single-provider,
   so independence = separate calls + adversarial framing — honest about that.)
2. **Deterministic guardrails** (code, not LLM, cannot be reasoned around):
   operate switch active, store in scope (empty scope = nothing writable),
   magnitude ≤ max_change_pct, sane budget/state.
3. **Human final confirmation** in the UI (locked on by decision).

Only then does it execute via the gateway (``allow_write=True``), after capturing
a rollback snapshot. Failures trip a circuit breaker (auto-disable operate +
alert). Everything is audited.
"""
from __future__ import annotations


import asyncio
import logging
import json
import re
import math
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional


from app.core import hub_settings as _hs, risk_audit
from app.services.lingxing_ai import _review_generate, resolve, send_alert
from app.services.commerce import ad_delivery, ad_history, ad_policy
from app.services.commerce.ad_contract import OP_TYPES, PUT_SP_CAMPAIGN_ROUTE, build_body, _extract_target_ids  # noqa: F401
from app.services import lingxing_data as _data
from app.services import lingxing_service as _gw

logger = logging.getLogger("ivyea.services.lingxing_operate")

_RISK_THRESHOLD = 0.5


def op_types_catalog() -> List[Dict[str, Any]]:
    return [{"key": k, "label": v["label"], "category": v["category"],
             "num_label": v.get("num_label"), "reversible": v.get("reversible", False),
             "fields": v["fields"]} for k, v in OP_TYPES.items()]

_REVIEWERS = [
    ("数据严谨派", "你是只看数据、最严谨的审核员。只有当数据充分支撑该调整、且改动幅度与依据匹配时才批准。"),
    ("魔鬼代言人", "你是风险厌恶的魔鬼代言人。先假设这个调整是有害的，竭力找出它可能造成的负面后果、被数据噪声误导的可能、以及最坏情况；只有在找不到重大风险时才勉强批准。"),
    ("业务平衡派", "你是资深运营，权衡投入产出与业务目标，判断该调整是否真正划算、是否符合常识。"),
]

_op_lock = asyncio.Lock()


# --- persistence ------------------------------------------------------------
def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _next_stamp(ticket):
    now = _now()
    previous = ticket.get("updated_at")
    if previous and now <= previous:
        # Preserve the optimistic lock across a clock step or a coarse timer.
        now = (datetime.fromisoformat(previous) + timedelta(microseconds=1)).isoformat()
    return now


def _persist(conn, ticket, stamp, before, *, once=False):
    # Verify the mutation and stage its immutable receipt before committing.
    row = conn.execute("SELECT status, updated_at FROM lingxing_op_ticket WHERE id=?", (ticket["id"],)).fetchone()
    if conn.total_changes != before + 1 or not row or tuple(row) != (ticket["status"], stamp):
        raise _gw.LingXingError("工单已改变或回执异常，请刷新核对")
    event = risk_audit.stage(
        conn, "lingxing", "ticket." + ticket["status"], ticket["id"], ticket["status"],
        once=once, detail={"at": stamp, "by": ticket.get("decided_by", "")},
    )
    conn.commit()
    ticket["updated_at"] = stamp
    risk_audit.flush(conn)
    if once and conn.execute("SELECT 1 FROM risk_pending WHERE id=?", (event,)).fetchone():
        # A different recovered business snapshot may have forgotten the first
        # dispatch. Do not re-submit if the independent receipt cannot agree.
        ticket.update(status="uncertain", error="执行意图未能核销，未发送本次请求。请核对平台与审计流水")
        _save(ticket)
        raise _gw.LingXingError(ticket["error"])


def _save(t: Dict[str, Any]) -> None:
    # A late receipt must not overwrite a reconciled or cancelled ticket.
    stamp = _next_stamp(t)
    conn = _gw.connect()
    try:
        values = (stamp, t["status"], _j(t.get("intent")), _j(t.get("reviews")),
                  _j(t.get("guardrail")), _j(t.get("snapshot")), _j(t.get("result")),
                  t.get("decided_by", ""), t.get("error", ""), t["id"])
        before = conn.total_changes
        if t.get("updated_at"):
            conn.execute(
                "UPDATE lingxing_op_ticket SET updated_at=?,status=?,intent_json=?,reviews_json=?,"
                "guardrail_json=?,snapshot_json=?,result_json=?,decided_by=?,error=? WHERE id=? AND updated_at=?",
                (*values, t["updated_at"]))
        else:
            conn.execute(
                "INSERT INTO lingxing_op_ticket (updated_at,status,intent_json,reviews_json,guardrail_json,"
                "snapshot_json,result_json,decided_by,error,id,created_at,source) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (*values, t["created_at"], t["source"]))
        _persist(conn, t, stamp, before)
    finally:
        conn.close()


def _j(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False, default=str) if v is not None else ""


def list_tickets(limit: int = 50, *, source: Optional[str] = None) -> List[Dict[str, Any]]:
    conn = _gw.connect()
    try:
        cur = conn.execute(
            "SELECT id,created_at,updated_at,source,status,intent_json,decided_by,error "
            "FROM lingxing_op_ticket " + ("WHERE source=? " if source is not None else "") +
            "ORDER BY created_at DESC LIMIT ?", (source, int(limit)) if source is not None else (int(limit),))
        cols = [c[0] for c in cur.description]
        out = []
        for r in cur.fetchall():
            d = dict(zip(cols, r))
            try:
                d["intent"] = json.loads(d.pop("intent_json") or "null")
            except Exception:
                d["intent"] = None
            out.append(d)
        return out
    finally:
        conn.close()


def get_ticket(tid: str) -> Optional[Dict[str, Any]]:
    conn = _gw.connect()
    try:
        cur = conn.execute("SELECT * FROM lingxing_op_ticket WHERE id=?", (tid,))
        row = cur.fetchone()
        if not row:
            return None
        cols = [c[0] for c in cur.description]
        d = dict(zip(cols, row))
    finally:
        conn.close()
    for k in ("intent", "reviews", "guardrail", "snapshot", "result"):
        try:
            d[k] = json.loads(d.pop(k + "_json") or "null")
        except Exception:
            d[k] = None
    return d


# --- best-effort alert ------------------------------------------------------
# --- operate switch ---------------------------------------------------------
_MAX_TTL_MINUTES = 7 * 24 * 60


def enable_operate(ttl_minutes: Optional[int] = None) -> Dict[str, Any]:
    """打开写开关。ttl_minutes：None 用系统默认（2 小时）；0 = 一直开着直到手动关；其余按分钟。"""
    if ttl_minutes is None:
        ttl = int(_hs.get("lingxing_operate_ttl_minutes") or 120)
    else:
        ttl = max(0, min(int(ttl_minutes), _MAX_TTL_MINUTES))
    exp = "" if ttl == 0 else (datetime.now(timezone.utc) + timedelta(minutes=ttl)).isoformat()
    # re-enabling acknowledges + clears any tripped circuit breaker
    _hs.save({"lingxing_operate_enabled": True, "lingxing_operate_expires_at": exp,
              "lingxing_circuit_reason": ""})
    return _gw.status()


def disable_operate() -> Dict[str, Any]:
    _hs.save({"lingxing_operate_enabled": False, "lingxing_operate_expires_at": ""})
    return _gw.status()


def _recently_touched_sync(sid: Any, days: int) -> Dict[str, str]:
    """target_id/keyword → last op time, for entities executed within ``days``."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=int(days))
    out: Dict[str, str] = {}
    conn = _gw.connect()
    try:
        rows = conn.execute(
            "SELECT intent_json,updated_at FROM lingxing_op_ticket WHERE "
            "status IN ('desktop_pending','uncertain','executing','reverting') OR "
            "(status IN ('executed','rolled_back','reconciled') AND updated_at>=?) ORDER BY updated_at",
            (cutoff.isoformat(),)).fetchall()
    finally:
        conn.close()
    for raw, ts in rows:
        intent = json.loads(raw or "{}")
        if str(intent.get("sid")) != str(sid):
            continue
        k = str(intent.get("target_id") or intent.get("keyword_text") or "")
        if k:
            out[k] = ts
    return out


# --- deterministic guardrails ----------------------------------------------
def check_guardrails(intent: Dict[str, Any]) -> Dict[str, Any]:
    cfg = _hs.load()
    checks: List[Dict[str, Any]] = []

    # 说明是给人看的：英文代号（negativeExact、paused）翻成中文再写进去
    match_cn = {"EXACT": "精确", "PHRASE": "词组", "BROAD": "广泛", "negativeExact": "否定精确", "negativePhrase": "否定词组"}
    state_cn = {"enabled": "启用", "paused": "暂停", "archived": "归档"}

    def add(name: str, ok: bool, detail: str = ""):
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    # store scope (empty whitelist = nothing writable — fail closed)
    scope = str(cfg.get("lingxing_scope_stores") or "").replace("，", ",")
    allowed = {s.strip() for s in scope.split(",") if s.strip()}
    sid = str(intent.get("sid"))
    add("store_scope", bool(allowed) and sid in allowed,
        "店铺在白名单" if (allowed and sid in allowed) else
        ("可写店铺白名单为空，默认禁止所有写操作" if not allowed else f"店铺 {sid} 不在白名单"))

    op = OP_TYPES.get(intent.get("op_type") or "")
    add("op_type_known", bool(op), op["label"] if op else f"未知操作类型 {intent.get('op_type')}")

    if "delivery" in intent:
        route = intent["delivery"]
        add("delivery", bool(route["channel"]), route["label"])
    if op and op["category"] == "add":
        if op.get("has_bid"):
            add("group_present", bool(intent.get("ad_group_id")), "加词需要广告组 ID")
            if intent.get("bid") is not None:
                bid = float(intent["bid"])
                floor = float(cfg.get("lingxing_bid_floor") or .02)
                ceil = float(cfg.get("lingxing_bid_ceiling") or 0)
                add("bid_bounds", math.isfinite(bid) and bid >= floor and (ceil <= 0 or bid <= ceil), "检查加词竞价")
        kw = (intent.get("keyword_text") or "").strip()
        add("keyword_present", bool(kw), f"词「{kw}」" if kw else "缺少词")
        add("campaign_present", bool(intent.get("campaign_id")),
            "有活动 ID" if intent.get("campaign_id") else "缺少活动 ID")
        mt = intent.get("match_type")
        add("match_type_valid", mt in op["match_options"], f"匹配方式 {match_cn.get(str(mt), mt)}")
    else:
        nf = op["num_field"] if op else "daily_budget"
        nlabel = op["num_label"] if op else "数值"
        max_pct = float(cfg.get("lingxing_max_change_pct") or 20)
        if nf in ("bid", "defaultBid"):
            max_pct = min(15., max_pct)
        change = intent.get("change") or {}
        before = intent.get("before") or {}
        add("change_known", bool(change) and not (set(change) - {nf, "state"}), "只接受已登记字段")
        pct_ok, pct_detail = True, f"无{nlabel}变更"
        if change.get(nf) is not None:
            try:
                old, new = float(before[nf]), float(change[nf])
                pct = abs(new - old) / old * 100 if old else 999
                pct_ok = math.isfinite(old) and old > 0 and pct <= max_pct + 1e-9
                pct_detail = f"{nlabel}幅度 {pct:.1f}% ≤ {max_pct}%" if pct_ok else f"{nlabel}幅度 {pct:.1f}% 超过上限 {max_pct}%"
            except (TypeError, ValueError, ZeroDivisionError, KeyError):
                pct_ok, pct_detail = False, "无法计算幅度"
        add("change_magnitude", pct_ok, pct_detail)
        nv = change.get(nf)
        add("value_positive", nv is None or (pct_ok and math.isfinite(float(nv)) and float(nv) > 0), "" if nv is None else f"新{nlabel} {nv}")
        ns = change.get("state")
        add("state_valid", ns is None or ns in ("enabled", "paused"), "" if ns is None else f"状态改为 {state_cn.get(str(ns), ns)}")
        # bid floor/ceiling (ad guardrail)
        if op and nf in ("bid", "defaultBid") and nv is not None:
            try:
                floor = float(cfg.get("lingxing_bid_floor") or 0.02)
                ceil = float(cfg.get("lingxing_bid_ceiling") or 0)
                bok = (float(nv) >= floor) and (ceil <= 0 or float(nv) <= ceil)
                add("bid_bounds", bok, f"竞价 {nv}，允许 {floor} ~ {ceil or '不设上限'}")
            except (TypeError, ValueError):
                add("bid_bounds", False, "竞价不是有效数字")

    # cooldown — don't re-touch the same entity within N days (anti-thrash)
    cool_days = int(cfg.get("lingxing_cooldown_days") or 7)
    tkey = str(intent.get("target_id") or intent.get("keyword_text") or "")
    if tkey:
        hit = _recently_touched_sync(intent.get("sid"), max(0, cool_days)).get(tkey)
        add("cooldown", hit is None,
            f"近{cool_days}天已操作过该对象（{hit[:10]}）" if hit else f"近{cool_days}天未重复操作")

    ok = all(c["ok"] for c in checks)
    return {"ok": ok, "checks": checks}


def _ticket_guard(ticket):
    """新品启用只接受原起步预算。平台快照会刷新，原工作单授权的金额不能跟着变。"""
    intent = ticket["intent"]
    guard = check_guardrails(intent)
    if not (ticket.get("source") or "").startswith("launch:"):
        return guard
    amount = intent.get("launch_budget")
    live = intent.get("before") or {}
    ok = (intent.get("op_type") == "campaign_budget" and intent.get("change") == {"state": "enabled"}
          and type(amount) in (int, float) and math.isfinite(amount) and amount > 0
          and live.get("state") == "paused" and live.get("daily_budget") == amount)
    guard["checks"].append({
        "name": "launch_budget", "ok": ok,
        "detail": f"已核实暂停状态及原日预算 {amount}" if ok else "活动状态或日预算与新品工作单不符，请到平台核对",
    })
    guard["ok"] = guard["ok"] and ok
    return guard


# --- triple independent review ---------------------------------------------
def _parse_review(text: str) -> Dict[str, Any]:
    t = text.strip()
    m = re.search(r"\{.*\}", t, re.DOTALL)
    if m:
        t = m.group(0)
    try:
        obj = json.loads(t)
        risk = float(obj.get("risk_score", 1))
        if not 0 <= risk <= 1:
            raise ValueError
        return {"approve": obj.get("approve") is True,
                "risk_score": risk,
                "reasons": str(obj.get("reasons", ""))[:600]}
    except Exception:
        return {"approve": False, "risk_score": 1.0, "reasons": "复核响应解析失败（fail-closed 视为不通过）"}


async def _one_review(persona: str, framing: str, intent: Dict[str, Any],
                      provider: str = "global") -> Dict[str, Any]:
    prompt = f"""{framing}

待审操作（仅审核，不要执行）：
{json.dumps(intent, ensure_ascii=False, indent=1)}

请严格对照下述「优化方法论/规则」，逐条审视该操作是否成立、风险多大（数据不足 → 否决）：
────────
{_hs.get("lingxing_rules_doc") or ""}
────────
若 intent 带 opt(规则依据/指标)，核对规则是否被正确应用、阈值是否真的达到。

只输出 JSON：{{"approve": true/false, "risk_score": 0~1, "reasons": "中文理由"}}
approve=是否批准；risk_score=重大风险概率(越高越危险)；理由要具体、点名关键指标。"""
    used = resolve(provider)
    try:
        r = _parse_review(await _review_generate(provider, prompt))
    except Exception as e:  # noqa: BLE001 —— 复核人不在就是没复核过，按不通过处理，不换别的模型顶替
        r = {"approve": False, "risk_score": 1.0, "reasons": f"复核模型不可用：{e}（按不通过处理）"}
        used = "none"
    r["reviewer"] = persona
    r["provider"] = used
    return r


async def review_intent(intent: Dict[str, Any]) -> Dict[str, Any]:
    provs = str(_hs.get("lingxing_review_providers") or "global,global,global").replace("，", ",").split(",")
    # the three personas are independent by design — run them concurrently
    tasks = []
    for i, (persona, framing) in enumerate(_REVIEWERS):
        prov = (provs[i].strip() if i < len(provs) and provs[i].strip() else "global")
        tasks.append(_one_review(persona, framing, intent, prov))
    reviews = list(await asyncio.gather(*tasks))
    approved = all(r["approve"] for r in reviews) and max(r["risk_score"] for r in reviews) <= _RISK_THRESHOLD
    return {"approved": approved, "reviews": reviews,
            "max_risk": max(r["risk_score"] for r in reviews)}


# --- ticket lifecycle -------------------------------------------------------
# --- 直调「快车道」 ----------------------------------------------------------
# 驾驶舱要能顺手改一个预算/竞价。走完整的三重 LLM 复核要十几秒，那就没人会用，
# 于是运营又回到亚马逊后台去改 —— 一个没人用的安全流程，安全性等于零。
#
# 所以给**小幅止血动作**开一条快车道：跳过 LLM 复核，直接进"等人确认"。
# 三条约束是硬的，写在代码里，任何调用方都绕不过：
#
#   ① **方向必须是止血**：数值只能调小，状态只能转 paused。
#      放量（提预算 / 加 bid / enable）永远走全复核 —— 花钱的方向上，
#      慢十几秒不算代价。
#   ② **幅度 ≤ fast_lane_max_pct**（默认 15%）。
#   ③ **只在「逐项确认」档生效**。自主执行档下没有人看着，复核就是最后一道闸，
#      那时候省掉它等于无人监督地改线上数据。
#
# 没被跳过的只有确定性护栏（check_guardrails）和人工确认 —— 这两道**一道没少**，
# 回滚快照照常在执行前抓。
_STANCH_STATE = "paused"


def fast_lane_decision(intent: Dict[str, Any]) -> Dict[str, Any]:
    """判断这个意图能不能免 LLM 复核。返回 {eligible, reason, checks}。"""
    checks: List[Dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str) -> bool:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})
        return bool(ok)

    cfg = _hs.load()
    ok = add("switch", bool(cfg.get("lingxing_fast_lane_enabled")),
             "快车道已开启" if cfg.get("lingxing_fast_lane_enabled") else "快车道未开启（默认关）")
    # ③ 只在「逐项确认」档生效
    ok = add("human_gate", bool(cfg.get("lingxing_operate_require_human", True)),
             "逐项确认档，人还在闸口上" if cfg.get("lingxing_operate_require_human", True)
             else "自主执行档：无人确认时不能再省掉复核") and ok

    op = OP_TYPES.get(intent.get("op_type") or "")
    ok = add("op_supported", bool(op) and op["category"] != "add",
             "改数值/状态类操作" if (op and op["category"] != "add")
             else "加词/否词不走快车道（没有幅度可度量）") and ok
    if not op or op["category"] == "add":
        return {"eligible": False, "reason": "操作类型不支持快车道", "checks": checks}

    nf = op["num_field"]
    change = intent.get("change") or {}
    before = intent.get("before") or {}
    new_state = change.get("state")

    # ① 方向必须是止血
    direction_ok, direction_detail = False, "没有可判定方向的改动"
    if new_state and new_state != _STANCH_STATE:
        direction_ok, direction_detail = False, f"状态改为 {new_state} 属于放量，走全复核"
    elif change.get(nf) is not None and before.get(nf) not in (None, ""):
        try:
            old, new = float(before[nf]), float(change[nf])
            direction_ok = new < old
            direction_detail = (f"{op['num_label']} {old} → {new}（调小，止血）" if direction_ok
                                else f"{op['num_label']} {old} → {new}（不是调小）")
        except (TypeError, ValueError):
            direction_ok, direction_detail = False, "数值无法比较"
    elif new_state == _STANCH_STATE:
        direction_ok, direction_detail = True, "暂停投放（止血）"
    elif change.get(nf) is not None:
        direction_ok, direction_detail = False, "拿不到当前值，无法确认是调小"
    ok = add("stanch_direction", direction_ok, direction_detail) and ok

    # ② 幅度封顶
    max_pct = float(cfg.get("lingxing_fast_lane_max_pct") or 15)
    pct_ok, pct_detail = True, "仅状态变更，无幅度"
    if change.get(nf) is not None and before.get(nf):
        try:
            old, new = float(before[nf]), float(change[nf])
            pct = abs(new - old) / old * 100 if old else 999
            pct_ok = math.isfinite(old) and old > 0 and pct <= max_pct + 1e-9
            pct_detail = f"幅度 {pct:.1f}% {'≤' if pct_ok else '>'} 上限 {max_pct:g}%"
        except (TypeError, ValueError, ZeroDivisionError):
            pct_ok, pct_detail = False, "无法计算幅度"
    ok = add("magnitude", pct_ok, pct_detail) and ok

    failed = [c["detail"] for c in checks if not c["ok"]]
    return {
        "eligible": bool(ok),
        "reason": "小幅止血动作，免 AI 复核，仍需你点确认" if ok else "；".join(failed),
        "checks": checks,
        "max_pct": max_pct,
    }


def _verdict_status(reviewed_ok: bool, guard_ok: bool) -> str:
    if not guard_ok:
        return "guardrail_blocked"
    if not reviewed_ok:
        return "review_rejected"
    return "awaiting_human"


async def _refresh_live_before(intent: Dict[str, Any]) -> None:
    """只用选定通道读出的原值计算变更幅度。"""
    intent["delivery"] = await asyncio.to_thread(ad_delivery.select, intent)
    op = OP_TYPES.get(intent.get("op_type") or "")
    if not op or op["category"] == "add" or not intent["delivery"]["channel"]:
        return
    nf = op["num_field"]
    before = await ad_delivery.snapshot(intent, _current_value)
    intent["before"] = before
    change = intent.get("change") or {}
    if change.get(nf) is not None and before.get(nf):
        try:
            intent["change_pct"] = round(
                (float(change[nf]) - float(before[nf])) / float(before[nf]) * 100, 1)
        except (TypeError, ValueError, ZeroDivisionError):
            logger.debug("intent 失败（旁路，已忽略）", exc_info=True)


def _save_review(ticket: Dict[str, Any], expected: str = "reviewing") -> bool:
    """迟到的审核结果只能修改仍在原阶段的工单。一次 SQL 比较并写入，不能重建已删除的工单。"""
    conn = _gw.connect()
    try:
        before = conn.total_changes
        stamp = _next_stamp(ticket)
        cur = conn.execute(
            "UPDATE lingxing_op_ticket SET updated_at=?, status=?, intent_json=?, reviews_json=?, "
            "guardrail_json=?, error=? WHERE id=? AND status=? AND updated_at=?",
            (stamp, ticket["status"], _j(ticket.get("intent")), _j(ticket.get("reviews")),
             _j(ticket.get("guardrail")), ticket.get("error", ""), ticket["id"], expected, ticket["updated_at"]))
        if not cur.rowcount:
            return False
        _persist(conn, ticket, stamp, before)
        return True
    finally:
        conn.close()


async def _process_ticket(tid: str) -> None:
    """Background pipeline for a fresh ticket: live-before refresh → guardrails
    → triple review → verdict. Runs after create_ticket() has already returned,
    so the HTTP caller never blocks on LLM latency."""
    t = get_ticket(tid)
    if not t or t.get("status") != "reviewing":
        return
    intent = t["intent"] or {}
    try:
        await _refresh_live_before(intent)
        ad_policy.verify_candidate(intent)
        t["intent"] = intent
        guard = _ticket_guard(t)
        t["guardrail"] = guard
        if not guard["ok"]:
            # hard-blocked by code — no point spending LLM reviews
            t["status"] = "guardrail_blocked"
            _save_review(t)
            return
        fast = fast_lane_decision(intent)
        t["fast_lane"] = fast
        if not _save_review(t):
            return
        if fast["eligible"]:
            # 护栏已过 + 方向是止血 + 幅度小 + 还得人点确认 → 不再花十几秒过 LLM。
            t["reviews"] = None
            t["status"] = "awaiting_human"
            _save_review(t)
            return
        rev = await review_intent(intent)
        if (get_ticket(tid) or {}).get("status") != "reviewing":
            return
        t["reviews"] = rev
        t["status"] = _verdict_status(rev["approved"], guard["ok"])
        if not _save_review(t):
            return
    except Exception as e:
        t["status"] = "failed"
        t["error"] = f"复核流程异常：{e}"
        _save_review(t)
        return
    if t["status"] == "awaiting_human" and t["source"].startswith("ad-rule:"):
        try:
            await confirm_ticket(tid, decided_by="ad-rule")
        except Exception as exc:
            current = get_ticket(tid)
            if current and current["status"] == "awaiting_human":
                current["error"] = f"退回人工确认。{exc}"
                _save_review(current, expected="awaiting_human")
            logger.info("规则工单 %s 未自动完成：%s", tid, exc)


async def create_ticket(intent: Dict[str, Any], source: str = "manual") -> Dict[str, Any]:
    """Create a ticket and kick its review pipeline in the background.
    Returns immediately with status ``reviewing``; guardrails + triple review
    update it to awaiting_human / guardrail_blocked / review_rejected. Nothing
    executes here."""
    intent = {k: v for k, v in intent.items() if k not in {"delivery", "verified_rule", "reservation", "launch_budget"}}
    if source.startswith("launch:"):
        intent["launch_budget"] = (intent.get("before") or {}).get("daily_budget")
    t: Dict[str, Any] = {
        "id": uuid.uuid4().hex[:12], "created_at": _now(), "source": source,
        "status": "reviewing", "intent": intent, "reviews": None, "guardrail": None,
        "snapshot": None, "result": None, "decided_by": "", "error": "",
        "fast_lane": None,
    }
    _save(t)
    asyncio.create_task(_process_ticket(t["id"]), name=f"lingxing-ticket-{t['id']}")
    return t


async def create_tickets_from_run(run_id: str) -> Dict[str, Any]:
    from app.services import lingxing_automation as _auto
    run = _auto.get_run(run_id)
    if not run:
        raise _gw.LingXingError("未找到该分析运行")
    max_ops = int(_hs.get("lingxing_max_ops_per_run") or 10)
    created = []
    for p in (run.get("proposals") or [])[:max_ops]:
        action = p.get("action")
        if action in (None, "keep"):
            continue
        change: Dict[str, Any] = {}
        prop = p.get("proposed") or {}
        if action in ("increase_budget", "decrease_budget") and prop.get("daily_budget") is not None:
            change["daily_budget"] = prop["daily_budget"]
        if action in ("pause", "enable"):
            change["state"] = "paused" if action == "pause" else "enabled"
        if not change:
            continue
        intent = {
            "op_type": "campaign_budget", "op_label": OP_TYPES["campaign_budget"]["label"],
            "sid": p.get("sid"), "target_id": str(p.get("campaign_id")),
            "target_name": p.get("campaign_name"),
            "change": change, "before": p.get("current") or {},
            "change_pct": p.get("change_pct"), "rationale": p.get("rationale"),
            "source_proposal": p,
        }
        created.append(await create_ticket(intent, source=f"run:{run_id}"))
    return {"created": len(created), "tickets": [t["id"] for t in created]}


async def _current_value(intent: Dict[str, Any]) -> Dict[str, Any]:
    """找不到对象时禁止用手填值代替平台读数。"""
    op = OP_TYPES.get(intent.get("op_type") or "")
    if not op or not op.get("snapshot_dataset"):
        return dict(intent.get("before") or {})
    nf, vf = op["num_field"], op.get("snapshot_value", op["num_field"])
    # page through the entity list to find the target (large accounts)
    for offset in range(0, 2000, 300):
        res = await _data.fetch_dataset(
            op["snapshot_dataset"], {"sid": int(intent["sid"]), "length": 300, "offset": offset}, force=True)
        rows = res.get("rows") or []
        for c in rows:
            if str(c.get(op["snapshot_id"])) == str(intent["target_id"]):
                return {nf: c.get(vf), "state": c.get("state")}
        if len(rows) < 300:
            break
    raise _gw.LingXingError("领星未找到该广告对象，无法核对原值")


def _op_summary(intent: Dict[str, Any]) -> str:
    op = OP_TYPES.get(intent.get("op_type") or "")
    if op and op["category"] == "add":
        return f"{op['label']}「{intent.get('keyword_text')}」({intent.get('match_type')}) 活动{intent.get('campaign_id')}"
    return f"{intent.get('change')}"


async def create_manual_ticket(payload: Dict[str, Any], source: str = "manual") -> Dict[str, Any]:
    """Build a ticket from a hand-entered operation (any supported op type).

    ``source`` 标明工单从哪来（自动化页的环节按它数「待人工」，例如 ``auto:neg_cleanup``）。"""
    op_type = payload.get("op_type")
    op = OP_TYPES.get(op_type or "")
    if not op:
        raise _gw.LingXingError(f"不支持的操作类型: {op_type}")
    if not payload.get("sid"):
        raise _gw.LingXingError("缺少 sid")

    if op["category"] == "add":
        kw = (payload.get("keyword_text") or "").strip()
        if not payload.get("campaign_id") or not kw:
            raise _gw.LingXingError("加词/否词需 活动ID + 词")
        intent: Dict[str, Any] = {
            "op_type": op_type, "op_label": op["label"], "sid": payload["sid"],
            "campaign_id": str(payload["campaign_id"]),
            "ad_group_id": str(payload["ad_group_id"]) if payload.get("ad_group_id") else None,
            "keyword_text": kw, "match_type": payload.get("match_type") or op["match_options"][0],
            "target_name": kw, "rationale": payload.get("rationale") or "(人工新建)",
        }
        if op.get("has_bid") and payload.get("bid") not in (None, ""):
            intent["bid"] = float(payload["bid"])
        if payload.get("opt"):
            intent["opt"] = payload["opt"]
        return await create_ticket(intent, source=source)

    nf = op["num_field"]
    if not payload.get("target_id"):
        raise _gw.LingXingError("缺少 目标ID")
    change: Dict[str, Any] = {}
    before: Dict[str, Any] = {}
    if payload.get("new_value") not in (None, ""):
        change[nf] = float(payload["new_value"])
    if payload.get("new_state"):
        change["state"] = payload["new_state"]
    if payload.get("cur_value") not in (None, ""):
        before[nf] = float(payload["cur_value"])
    if payload.get("cur_state"):
        before["state"] = payload["cur_state"]
    if not change:
        raise _gw.LingXingError("未指定任何改动（数值或状态）")
    # NOTE: the LIVE current value is fetched in the background pipeline
    # (_refresh_live_before) so ticket creation stays instant; the hand-typed
    # value below is only the provisional display until then.
    change_pct = None
    if change.get(nf) is not None and before.get(nf):
        try:
            change_pct = round((float(change[nf]) - float(before[nf])) / float(before[nf]) * 100, 1)
        except (TypeError, ValueError, ZeroDivisionError):
            change_pct = None
    intent = {
        "op_type": op_type, "op_label": op["label"], "sid": payload["sid"],
        "target_id": str(payload["target_id"]), "target_name": payload.get("target_name") or str(payload["target_id"]),
        "change": change, "before": before, "change_pct": change_pct,
        "rationale": payload.get("rationale") or "(人工新建)",
    }
    if source.startswith("launch:") and re.fullmatch("[A-Z]{3}", str(payload.get("currency") or "")):
        intent["launch_currency"] = payload["currency"]
    if payload.get("node_id"):
        intent["desktop"] = {k: str(payload.get(k) or "").strip() for k in ("node_id", "shop", "site")}
    if payload.get("opt"):
        intent["opt"] = payload["opt"]
    return await create_ticket(intent, source=source)


async def create_tickets_batch(payloads: List[Dict[str, Any]],
                               source: str = "manual") -> Dict[str, Any]:
    """Create many tickets at once (e.g. selected optimizer candidates). Each
    ticket's review pipeline runs in the background; invalid payloads are
    collected instead of failing the whole batch."""
    created: List[str] = []
    errors: List[Dict[str, Any]] = []
    for i, p in enumerate((payloads or [])[:50]):
        try:
            t = await create_manual_ticket(dict(p), source=source)
            created.append(t["id"])
        except _gw.LingXingError as e:
            errors.append({"index": i, "error": str(e),
                           "target": p.get("target_name") or p.get("keyword_text") or p.get("target_id")})
    return {"created": len(created), "tickets": created, "errors": errors}


async def batch_tickets_action(action: str, ids: List[str], *,
                               dry_run: bool = False) -> Dict[str, Any]:
    """Confirm/reject a human-selected set of tickets. Confirms run strictly one
    by one through the normal gate (every gate re-checked per ticket); a real
    write failure stops the rest — the circuit breaker has already disabled the
    operate switch at that point."""
    if action not in ("confirm", "reject"):
        raise _gw.LingXingError(f"未知批量动作: {action}")
    results: List[Dict[str, Any]] = []
    for tid in (ids or [])[:50]:
        try:
            if action == "confirm":
                t = await confirm_ticket(tid, decided_by="human-batch", dry_run=dry_run)
            else:
                t = await reject_ticket(tid, decided_by="human-batch")
            results.append({"id": tid, "ok": True, "status": t["status"]})
        except _gw.LingXingError as e:
            results.append({"id": tid, "ok": False, "error": str(e)})
            if action == "confirm" and not dry_run:
                break
    return {"results": results,
            "done": sum(1 for r in results if r["ok"]), "total": len(ids or [])}


def _recheck(ticket):
    if not _gw.is_operate_active():
        raise _gw.LingXingError("操作开关未开启（或已超时失效）")
    guard = _ticket_guard(ticket)
    if not guard["ok"]:
        ticket["status"] = "guardrail_blocked"
        ticket["guardrail"] = guard
        _save(ticket)
        raise _gw.LingXingError("执行前护栏复检未通过")


def _claim(ticket, status):
    """提交前原子认领，进程中断时保留执行中状态等待核实。"""
    conn = _gw.connect()
    try:
        before = conn.total_changes
        stamp = _next_stamp(ticket)
        cursor = conn.execute(
            "UPDATE lingxing_op_ticket SET status=?,updated_at=?,snapshot_json=?,intent_json=?,"
            "decided_by=?,error='' WHERE id=? AND status=? AND updated_at=?",
            (status, stamp, _j(ticket["snapshot"]), _j(ticket["intent"]), ticket["decided_by"],
             ticket["id"], ticket["status"], ticket["updated_at"]))
        if cursor.rowcount != 1:
            raise _gw.LingXingError("工单已经改变，请刷新")
        ticket.update(status=status, error="")
        _persist(conn, ticket, stamp, before, once=True)
    except sqlite3.Error as exc:
        raise _gw.LingXingError("无法保存工单执行意图，未发送，禁止重试直至核账") from exc
    finally:
        conn.close()


async def _notify(message: str):
    try:
        await send_alert(message)
    except Exception:
        logger.warning("通知发送失败，工单状态保留", exc_info=True)


async def _submit(t, route, body, *, rollback=False):
    intent = t["intent"]
    _claim(t, "reverting" if rollback else "executing")
    try:
        res = await ad_delivery.execute(t, route, body, rollback)
        t["status"] = ad_delivery.receipt(t, res, rollback)
        _save(t)
    except asyncio.CancelledError:
        t.update(status="uncertain", error="执行等待已中断，请先在平台核对，禁止重发。")
        try:
            _save(t)
        finally:
            disable_operate()
        raise
    except Exception as exc:
        t.update(status="uncertain", error=f"请先在平台核对，禁止重发。{exc}")
        try:
            _save(t)
        except (sqlite3.Error, _gw.LingXingError):
            # The original, durable claim remains in force. Never create a
            # replacement ticket or make a second call to the supplier.
            logger.exception("工单 %s 无法登记外部回执，请核账", t["id"])
            t["error"] = "执行回执未确认，已暂停，禁止重发，请核对平台与工单"
        disable_operate()
        await _notify(f"广告工单 {t['id']} 已熔断（操作开关已关闭）。{t['error']}")
        raise _gw.LingXingError(t["error"]) from None
    if t["status"] == "desktop_pending":
        return t
    try:
        ad_history.record(t, rolled=rollback)
    except Exception:
        logger.exception("广告工单 %s 已在平台完成，复盘登记失败", t["id"])
        t["error"] = "平台已完成，复盘登记失败，已关闭操作开关"
        _save(t)
        disable_operate()
    action = "已回滚" if rollback else "规则已执行" if t["decided_by"] == "ad-rule" else "已执行"
    await _notify(f"{action} · 店铺{intent['sid']} {_op_summary(intent)} · 工单 {t['id']} {t['error']}")
    return t


async def confirm_ticket(tid: str, decided_by: str = "human", dry_run: bool = False) -> Dict[str, Any]:
    """人可逐件确认。规则自动操作须逐店核对当日授权、促销、战绩和可用额度。"""
    async with _op_lock:
        t = get_ticket(tid)
        if not t:
            raise _gw.LingXingError("未找到工单")
        if t["status"] != "awaiting_human":
            raise _gw.LingXingError(f"工单状态 {t['status']} 不可确认")
        if not _gw.is_operate_active():
            raise _gw.LingXingError("操作开关未开启（或已超时失效）")
        human = decided_by in {"human", "human-batch"}
        if not human and _hs.get("lingxing_operate_require_human", True) is not False:
            raise _gw.LingXingError("当前是「逐项确认」档，写操作必须由人确认。系统配置中的自主执行仍需逐店达标。")
        _recheck(t)
        intent = t["intent"]
        if not human and intent.get("delivery"):
            rule = intent.get("verified_rule") or {}
            if (decided_by != "ad-rule" or not rule.get("run_id")
                    or t["source"] != "ad-rule:" + rule["run_id"]):
                raise _gw.LingXingError("该工单必须由人确认，只有当日对账产生的达标规则可自动执行")
            if await ad_policy.promotion(str(intent["sid"])):
                raise _gw.LingXingError("促销期间，暂停自动执行")
        t["snapshot"] = await ad_delivery.snapshot(intent, _current_value)
        ad_delivery.compare(intent, t["snapshot"])
        route, body = ad_delivery.request(t)
        if dry_run:
            t["result"] = {"dry_run": True, "route": route, "body": body}
            _save(t)
            return t
        _recheck(t)
        t["decided_by"] = decided_by
        if not human:
            intent["reservation"] = ad_history.reserve(t)
        return await _submit(t, route, body)


async def reject_ticket(tid: str, decided_by: str = "human") -> Dict[str, Any]:
    async with _op_lock:
        t = get_ticket(tid)
        if not t or t["status"] not in {"reviewing", "awaiting_human"}:
            raise _gw.LingXingError("没有可拒绝的待审工单")
        t.update(status="rejected", decided_by=decided_by)
        _save(t)
        return t


async def rollback_ticket(tid: str, decided_by: str = "human") -> Dict[str, Any]:
    """只撤回原工单修改过的字段，不覆盖后来的人工调整。"""
    from .commerce.ad_scope import _scope
    async with _op_lock:
        t = get_ticket(tid)
        if not t or t["status"] != "executed":
            raise _gw.LingXingError("只有已执行的工单可回滚")
        if decided_by != "human":
            raise _gw.LingXingError("回滚必须由人确认")
        intent = t["intent"]
        if not _gw.is_operate_active() or str(intent["sid"]) not in _scope():
            raise _gw.LingXingError("回滚需要操作开关及店铺授权")
        if not t.get("snapshot"):
            raise _gw.LingXingError("无回滚快照")
        route, body = ad_delivery.request(t, rollback=True)
        live = await ad_delivery.snapshot(intent, _current_value)
        ad_delivery.compare(intent, live, rollback=True)
        if not _gw.is_operate_active() or str(intent["sid"]) not in _scope():
            raise _gw.LingXingError("回滚授权已发生变化")
        t["decided_by"] = decided_by
        return await _submit(t, route, body, rollback=True)

def refresh_deliveries():
    """只查询已派发的任务，绝不补发。不能验证网页结果的要人对账。"""
    if not _gw._db_path().exists():
        return
    conn = _gw.connect()
    try:
        stale = (datetime.now(timezone.utc) - timedelta(minutes=15)).isoformat()
        ids = conn.execute("SELECT id FROM lingxing_op_ticket WHERE status='desktop_pending' OR "
                           "(status IN ('executing','reverting') AND updated_at<?)", (stale,)).fetchall()
    finally:
        conn.close()
    for (tid,) in ids:
        t = get_ticket(tid)
        if not t:
            continue
        if t["status"] in ("executing", "reverting") and t["updated_at"] < stale:
            data = {"status": "uncertain", "error": "超过 15 分钟未收到执行回执，请核对平台。"}
        elif t["status"] == "desktop_pending":
            data = ad_delivery.desktop_receipt(t)
        else:
            continue
        if data:
            t.update(data)
            try:
                _save(t)
            except _gw.LingXingError:
                logger.warning("工单 %s 已改变，忽略迟到回执", tid)


async def reconcile_ticket(tid, actor, confirmation, note):
    from app.core.errors import ServiceError
    async with _op_lock:
        t = get_ticket(tid)
        if not t or t["status"] != "uncertain" or not note.strip() or confirmation != tid:
            raise ServiceError(409, "请核对平台，输入待核对工单编号和核对说明")
        t.update(status="reconciled", error="", result={"note": note, "reconciled_by": actor, "prev": t["result"]})
        _save(t)
        return t
