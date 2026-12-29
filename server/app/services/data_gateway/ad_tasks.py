"""本机建议入单。仅管理员明确选择转交时才请求领星核验，复用受控工单的复核与执行。"""

import json
import secrets
import time
from datetime import date, timedelta

from app.core import marketplaces, hub_settings
from app.core.errors import ServiceError
from app.services import lingxing_data, lingxing_operate, lingxing_service
from app.services.bi.values import number
from app.services.report_currency import declared, verify_ad_page
from . import ad_advice, ad_followup, shop_reports, state


WEB_ORDER_KIND = "web.lingxing.form"


def tasks(rev):
    shop_reports.check_grant(rev)
    with state.db() as c:
        ad_advice.verify(c, rev)
        rows = c.execute(
            "SELECT id, report, candidate, created, updated, actor, status, note, native FROM web_ad_tasks WHERE rev=? ORDER BY created DESC",
            (rev,),
        ).fetchall()
    return {
        "items": ad_followup.attach(rev, [{**dict(r), "candidate": json.loads(r["candidate"])} for r in rows]),
        "active": lingxing_service.is_operate_active() and lingxing_service.is_master_enabled(),
    }


def create(rev, scope, goal, fp, ids, ai, actor):
    data = ad_advice.build(rev, scope, goal)
    if data["fingerprint"] != fp or data["stale"]:
        raise ServiceError(409, "报表已更新或超过 24 小时，请刷新并重新选择")
    chosen = {r["id"]: r for r in data["items"] if r["id"] in ids}
    if not ids or set(chosen) != set(ids) or (ai and any("ai" not in r for r in chosen.values())):
        raise ServiceError(409, "建议已变化，请重新核对")
    now = time.time()
    tickets = []
    with state.db(True) as c:
        ad_advice.verify(c, rev)
        for item in chosen.values():
            item["period"] = data["period"]
            if not ai:
                item.pop("ai", None)
            signature = ad_advice.digest([scope, data["fetched"], item["row"]])
            tid = secrets.token_hex(6)
            c.execute(
                """INSERT INTO web_ad_tasks(id,rev,signature,report,fingerprint,candidate,created,updated,actor,status)
             VALUES(?,?,?,?,?,?,?,?,?,'pending') ON CONFLICT(rev,signature) DO NOTHING""",
                (tid, rev, signature, scope, fp, json.dumps(item, ensure_ascii=False), now, now, actor),
            )
            saved = c.execute(
                "SELECT id FROM web_ad_tasks WHERE rev=? AND signature=?", (rev, signature)
            ).fetchone()
            tickets.append(saved[0])
    return {"ids": tickets}


async def verified_payload(item):
    r, plan = item["row"], item["plan"]
    if plan.get("op") not in ("keyword_bid", "campaign_budget"):
        raise ServiceError(409, "请在领星网页核对这项投放")
    result = await lingxing_data.fetch_dataset("sellers", {}, force=True, caller="web_ticket_check")
    roster = result.get("rows")
    if (result.get("partial") or result.get("stale") or result.get("errors") or not isinstance(roster, list)
            or (result.get("total") is not None and str(result["total"]) != str(len(roster)))):
        raise ServiceError(409, "广告账号名册不完整，请核实后再提交")
    stores = [marketplaces.store_meta(x) for x in roster]
    matches = [
        s["sid"]
        for s in stores
        if s["has_ads"]
        and s["code"] == r["site"]
        and s["name"] in (r["shop"], r["shop"] + "-" + r["site"])
    ]
    if len(matches) != 1 or type(matches[0]) is not int or matches[0] <= 0:
        raise ServiceError(409, "未匹配到唯一的领星广告店铺与站点，保留人工工单")
    sid = matches[0]
    allowed = {
        s.strip() for s in str(hub_settings.get("lingxing_scope_stores") or "").replace("，", ",").split(",")
    }
    if str(sid) not in allowed:
        raise ServiceError(403, "店铺不在可写范围，保留人工工单")
    keyword = plan["op"] == "keyword_bid"
    target = r["id" if keyword else "campaign_id"]
    op = lingxing_operate.OP_TYPES[plan["op"]]
    seen, matched, expected = set(), [], None
    scope = lingxing_data._cache_scope(op["snapshot_dataset"])
    for offset in range(0, 30000, 300):
        result = await lingxing_data.fetch_dataset(
            op["snapshot_dataset"],
            {"sid": sid, "length": 300, "offset": offset},
            force=True,
            caller="web_ticket_check",
        )
        try:
            rows = verify_ad_page(result, sid, offset, 300, expected=expected)
        except ValueError as exc:
            raise ServiceError(409, str(exc)) from exc
        expected = result.get("total")
        for x in rows:
            identifier = str(x.get(op["snapshot_id"]) or "")
            if not identifier or identifier in seen:
                raise ServiceError(409, "领星返回重复或缺失编号，未能核对广告对象")
            seen.add(identifier)
            if identifier == target:
                matched.append(x)
        if len(rows) < 300 or str(offset + len(rows)) == str(expected):
            break
    else:
        raise ServiceError(409, "领星返回的广告对象超过核对上限")
    if scope != lingxing_data._cache_scope(op["snapshot_dataset"]):
        raise ServiceError(409, "广告账户授权已变化，请重新核对")
    if len(matched) != 1:
        raise ServiceError(409, "未找到唯一对应的 SP 广告对象，请人工核查")
    entity = matched[0]
    try:
        currency = declared(entity)
        current = number(entity.get(op["snapshot_value"]), "spend")
    except ValueError as exc:
        raise ServiceError(409, "广告对象币种或金额无效") from exc
    if (
        not currency or currency != r.get("currency")
        or entity.get("state") != "enabled"
        or entity.get("keyword_text" if keyword else "name") != item["name"]
        or str(entity.get("campaign_id")) != r["campaign_id"]
        or (keyword and str(entity.get("ad_group_id")) != r["group_id"])
        or current is None or current != plan["before"]
    ):
        raise ServiceError(409, "广告对象、状态或原值与报表不符，请刷新重查")
    return {
        "op_type": plan["op"],
        "sid": sid,
        "target_id": target,
        "target_name": item["name"],
        "cur_value": plan["before"],
        "new_value": plan["after"],
        "rationale": item["reason"] + "。" + item["basis"],
    }


async def change(rev, tid, action, note, actor):
    shop_reports.check_grant(rev)
    with state.db() as c:
        row = c.execute(
            "SELECT * FROM web_ad_tasks WHERE rev=? AND id=? AND status='pending'", (rev, tid)
        ).fetchone()
    if not row:
        raise ServiceError(409, "工单已处理或不属于当前账号")
    from app.services.commerce import ledger

    with ledger.db() as c:
        if c.execute(
            "SELECT 1 FROM orders WHERE kind=? AND scope=? AND status IN ('sending','uncertain') "
            "AND json_extract(payload,'$.ticket')=?",
            (WEB_ORDER_KIND, rev, tid),
        ).fetchone():
            raise ServiceError(409, "此项领星网页操作尚未核实，请先关闭窗口并登记结果")
    if action in ("done", "cancelled"):
        if not note.strip():
            raise ServiceError(422, "请填写处理结果或取消原因")
        with state.db(True) as c:
            ad_advice.verify(c, rev)
            if not c.execute(
                "UPDATE web_ad_tasks SET status=?,note=?,updated=?,actor=? WHERE id=? AND rev=? AND status='pending'",
                (action, note.strip(), time.time(), actor, tid, rev),
            ).rowcount:
                raise ServiceError(409, "工单已处理")
        return {"id": tid}
    item = json.loads(row["candidate"])
    if action != "review" or not item["plan"]:
        raise ServiceError(422, "此项需在领星人工核查")
    if not lingxing_service.is_operate_active() or not lingxing_service.is_master_enabled():
        raise ServiceError(403, "线上操作或领星总开关未开启")

    def current():
        base = ad_advice.build(rev, row["report"], item["goal"])
        if (
            base["fingerprint"] != row["fingerprint"]
            or base["stale"]
            or not base["period"]
            or base["period"][1] < (date.today() - timedelta(days=2)).isoformat()
        ):
            raise ServiceError(409, "工单对应的报表已变化或过期，请重新核对")

    current()
    try:
        payload = await verified_payload(item)
    except ServiceError:
        raise
    except Exception:
        raise ServiceError(409, "无法从领星核对目标及原值，已保留人工工单") from None
    current()
    if not lingxing_service.is_operate_active():
        raise ServiceError(403, "操作授权已过期")
    with state.db(True) as c:
        ad_advice.verify(c, rev)
        if not c.execute(
            "UPDATE web_ad_tasks SET status='sending',updated=?,actor=? WHERE id=? AND rev=? AND status='pending'",
            (time.time(), actor, tid, rev),
        ).rowcount:
            raise ServiceError(409, "工单已处理")
    # 已提交的受控单由原流程复核。提交结果不明时禁止重复提交。
    try:
        ticket = await lingxing_operate.create_manual_ticket(payload, source="warehouse:" + tid)
    except Exception:
        raise ServiceError(409, "提交结果待核实，请在受控工单中核对，勿重复提交") from None
    with state.db(True) as c:
        c.execute(
            "UPDATE web_ad_tasks SET status='submitted',native=?,updated=? WHERE rev=? AND id=?",
            (ticket["id"], time.time(), rev, tid),
        )
    return {"id": tid, "native": ticket["id"]}
