"""冻结网站操作资料。登记的工单不包含登录态，机器人不能打开操作窗口。"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.errors import ServiceError
from app.services.commerce import ledger
from app.services.insight import jobs
from app.services.listing import publishing
from . import ad_catalog, ad_tasks, member, products, shop_reports, store_fields

KIND = ad_tasks.WEB_ORDER_KIND
LX = shop_reports.LX
NEG = ("否定精准", "否定词组")
MATCH = ("Exact", "Phrase", "Broad", "商品定投", *NEG)


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)


class Target(Strict):
    match: Literal["Exact", "Phrase", "Broad", "商品定投", "否定精准", "否定词组"]
    word: str = Field(min_length=1, max_length=160)
    bid: Decimal | None = Field(None, gt=0, max_digits=10, decimal_places=2)


class Campaign(Strict):
    name: str = Field(min_length=1, max_length=128)
    group: str = Field(min_length=1, max_length=128)
    budget: Decimal = Field(gt=0, max_digits=10, decimal_places=2)
    targets: list[Target] = Field(min_length=1)
    strategy: str = Field("", max_length=100)


class Proposal(Strict):
    revision: str = Field(pattern="^[a-f0-9]{16}$")
    shop: str = Field(min_length=1, max_length=100)
    site: str = Field(pattern="^[A-Z]{2}$")
    asin: str = Field("", pattern="^(?:[A-Z0-9]{10})?$")
    msku: str = Field(min_length=1, max_length=100)
    campaign: Campaign | None = None
    project: str = Field("", max_length=100)
    listing: publishing.Draft | None = None


def strategy(job_id):
    job = jobs.get(job_id)
    if not job or job["kind"] != "keyword_strategy" or job["status"] != "done":
        raise ServiceError(409, "请选择已完成的关键词策略")
    p = job["params"]
    doc = (job.get("result") or {}).get("doc") or {}
    tables = [
        b
        for s in doc.get("sections", [])
        for b in s["blocks"]
        if b.get("t") == "table" and b.get("sheet") == "广告批量表"
    ]
    if len(tables) != 1:
        raise ServiceError(409, "这份报告缺少可核对的广告批量表，请重新生成")
    campaigns, negatives = {}, []
    for row in tables[0]["rows"]:
        if len(row) != 6 or row[2] not in MATCH:
            raise ServiceError(409, "广告批量表格式已变化，请先核对报告")
        name, group, match, word, bid, _ = row
        if match == "商品定投":
            m = re.fullmatch(r'asin="([A-Z0-9]{10})"', word)
            if not m:
                raise ServiceError(409, "商品定投缺少有效的 ASIN")
            word = m[1]
        target = {"word": word, "match": match, "bid": bid.get("n") if isinstance(bid, dict) else None}
        if match in NEG:
            negatives.append(target)
        else:
            campaigns.setdefault((name, group), {"name": name, "group": group, "targets": []})["targets"].append(
                target
            )
    if not campaigns:
        raise ServiceError(409, "报告没有正向投放，请先检查选词依据")
    return {
        "site": p["site"],
        "asin": p["query"] if p["mode"] == "asin" else "",
        "campaigns": list(campaigns.values()),
        "negatives": negatives,
    }


def _sku(rev, p, create=False):
    shop_reports.check_grant(rev)
    matches = [row for row in products.snapshot()["rows"] if row["shop"] == p["shop"] and row["site"] == p["site"]]
    selected = [r for r in matches if r["msku"] == p["msku"]]
    if create:
        if not matches or selected or p.get("asin"):
            raise ServiceError(409, "新品请选用已有店铺、填写新 SKU，另在领星确认未重复")
        return {}
    if len(selected) != 1 or selected[0]["asin"] != p["asin"]:
        raise ServiceError(409, "无法唯一核对店铺、站点、ASIN 与 MSKU，请刷新商品列表")
    return selected[0]


def _campaign(c, sku, currency):
    if c.strategy and strategy(c.strategy)["site"] != sku["site"]:
        raise ServiceError(409, "报告与投放站点不同，请重新选择")
    if any(not x.isprintable() for x in (c.name, c.group)):
        raise ServiceError(422, "请核对广告名称和广告组")
    seen = set()
    kinds = set()
    negatives = []
    words = []
    amounts = [c.budget]
    for t in c.targets:
        key = " ".join(t.word.casefold().split())
        if not t.word.isprintable() or (key, t.match) in seen:
            raise ServiceError(422, "投放内容存在重复或不可见字符")
        seen.add((key, t.match))
        if t.match in NEG:
            if t.bid is not None:
                raise ServiceError(422, "否定词不应填写竞价")
            negatives.append((key, t.match))
        else:
            if t.bid is None or t.bid > c.budget:
                raise ServiceError(422, "请补齐竞价，单次竞价不能超过日预算")
            amounts.append(t.bid)
            product = t.match == "商品定投"
            kinds.add(product)
            if product:
                if not re.fullmatch("[A-Z0-9]{10}", t.word) or t.word == sku["asin"]:
                    raise ServiceError(422, "请核对商品定投 ASIN，避免投向自身")
            else:
                words.append(key)
                if re.fullmatch(r"b0[a-z0-9]{8}", key):
                    raise ServiceError(422, "ASIN 请使用商品定投")
    if len(kinds) != 1 or (True in kinds and negatives):
        raise ServiceError(422, "请选择一组正向投放。商品投放请单独建组，文字否定词仅用于关键词活动")
    if any(n == w or (m == "否定词组" and f" {n} " in f" {w} ") for n, m in negatives for w in words):
        raise ServiceError(422, "否定词会拦截本活动的正向词，请先处理冲突")
    if currency == "JPY" and any(n != int(n) for n in amounts):
        raise ServiceError(422, "日元金额需要填整数")
    return c.model_dump(mode="json", exclude_none=True)


def _unique_campaign(rev, p):
    snap = shop_reports.snapshot(rev, "campaign_7d")
    if not snap["fetched"] or snap.get("stale"):
        raise ServiceError(409, "请先刷新近 7 天广告活动，用于核对重名")
    if any(
        ad_catalog.store_key(r) == ad_catalog.store_key(p)
        and r["campaign"].strip().casefold() == p["campaign"]["name"].casefold()
        for r in snap["rows"]
    ):
        raise ServiceError(409, "该店铺已有同名活动，请先核对活动列表")


def check_name(c, order):
    if (
        order["payload"]["op"] == "campaign"
        and c.execute(
            "SELECT 1 FROM orders WHERE kind=? AND subject=? AND status IN ('sending','uncertain','recorded')",
            (KIND, order["subject"]),
        ).fetchone()
    ):
        raise ServiceError(409, "同名活动已有提交或待核实记录，请查看原工单")


def save(p, actor, target):
    rev = p["revision"]
    grant = shop_reports.check_grant(rev)
    if grant["node"] != member.BUILTIN:
        raise ServiceError(403, "请先在本机数据仓登录领星网页")
    p["confirm_text"] = " ".join([p["shop"], p["site"], p["msku"] or p["row"]["campaign_id"]])
    subject = ledger.digest([rev, ad_catalog.store_key(p), target])
    if p["op"] == "campaign":
        with ledger.db() as c:
            check_name(c, {"subject": subject, "payload": p})
    return public(ledger.save(KIND, rev, actor, subject, p, True))


def preview(d, actor):
    if bool(d.listing) == bool(d.campaign):
        raise ServiceError(422, "每张工单只对应一项操作")
    p = d.model_dump(exclude={"listing", "campaign"})
    sku = _sku(d.revision, p, d.listing and d.listing.intent == "create")
    p["currency"] = store_fields.CURRENCY.get(d.site)
    if not p["currency"]:
        raise ServiceError(409, "无法核对店铺币种")
    if d.campaign:
        p.update(op="campaign", campaign=_campaign(d.campaign, sku, p["currency"]), stock=sku.get("fba_available"))
        _unique_campaign(d.revision, p)
        target = ["campaign", d.campaign.name.casefold()]
    else:
        draft = d.listing
        if not d.project or draft.sku != d.msku or draft.extra:
            raise ServiceError(422, "请核对刊登项目、SKU 和选中的属性")
        row = publishing.projects.get_project(d.project)
        if publishing._site(row) != d.site:
            raise ServiceError(409, "项目与店铺站点不同")
        blockers = []
        keys, media = publishing._images(row, draft, False, blockers)
        _, fields = publishing._pack(draft, d.site, "", media, blockers)
        if blockers:
            raise ServiceError(422, "。".join(blockers))
        p.update(
            op="listing",
            intent=draft.intent,
            fields=fields,
            images=keys,
            project_revision=publishing._revision(row),
            before={k: sku[k] for k in ("price", "fba_available") if k in sku},
        )
        target = ["listing", d.msku]
    return save(p, actor, target)


def ticket(rev, tid):
    tasks = ad_tasks.tasks(rev)
    t = next((t for t in tasks["items"] if t["id"] == tid and t["status"] == "pending"), None)
    if not t:
        raise ServiceError(409, "原工单状态已变化，请刷新")
    c = t["candidate"]
    row = c["row"]
    if row.get("unassigned") or not row.get("campaign_id") or (row.get("group_id") and not row.get("id")):
        raise ServiceError(409, "当前数据没有唯一广告归属，请从搜索词明细或关键词投放入单")
    fresh = shop_reports.snapshot(rev, t["report"])
    from .store_boards import _provisional
    if (not fresh["fetched"] or fresh.get("stale") or fresh.get("incomplete") or fresh.get("skipped")
            or not fresh.get("period") or _provisional(fresh) or fresh.get("period") != c.get("period")):
        raise ServiceError(409, "工单报表过期或日期已改变，请重新生成建议")
    if t["report"] in shop_reports.AD_WINDOWS and not shop_reports.attribution_window(fresh["rows"]):
        raise ServiceError(409, shop_reports.ATTRIBUTION_NOTE)
    keys = ("currency", "ads_orders", "ads_cost", "ads_sales", "shop", "site", "profile_id", "campaign_id",
            "group_id", "id", "word", "match", "state", "bid", "budget", "attribution_days", "attribution_settled")
    if sum(all(x.get(k) == row.get(k) for k in keys) for x in fresh["rows"]) != 1:
        raise ServiceError(409, "投放状态、原值或归属已变化，请重新生成建议")
    return {
        "op": "change",
        "revision": rev,
        "shop": row["shop"],
        "site": row["site"],
        "msku": row.get("msku", ""),
        "asin": row.get("asin", ""),
        "action": c["action"],
        "scope": t["report"],
        "period": fresh["period"],
        "row": row,
        "plan": c["plan"],
        "ticket": tid,
    }


def from_task(rev, tid, actor, choice=""):
    p = ticket(rev, tid)
    r = p["row"]
    if choice:
        if p["action"] != "核查否词" or choice not in NEG or not p["scope"].startswith("queries_"):
            raise ServiceError(422, "只允许对已定位到投放的文字搜索词选择否定匹配")
        p["negative"] = choice
        p["action"] = "核查" + choice
    return save(p, actor, ["change", r["campaign_id"], r.get("group_id"), r.get("id")])


def verify(p):
    rev = p["revision"]
    if p["op"] == "change":
        ticket(rev, p["ticket"])
        return
    _sku(rev, p, p.get("intent") == "create")
    if p["op"] == "campaign":
        _unique_campaign(rev, p)
    elif publishing._revision(publishing.projects.get_project(p["project"])) != p["project_revision"]:
        raise ServiceError(409, "项目已修改，请重新生成工单")


def public(order):
    p = order["payload"]
    data = {k: v for k, v in p.items() if k not in ("images", "project_revision")}
    return {
        **{k: order[k] for k in ("id", "created", "expires", "status", "receipt", "actor")},
        "payload": {**data, "image_count": len(p.get("images", []))},
    }


def history(rev):
    shop_reports.check_grant(rev)
    # 即使历史工单很多也应能找回仍需核实的每一笔。
    with ledger.db() as c:
        rows = c.execute(
            "SELECT * FROM orders WHERE kind=? AND scope=? AND (status IN ('sending','uncertain') OR id IN "
            "(SELECT id FROM orders WHERE kind=? AND scope=? ORDER BY created DESC LIMIT 100)) ORDER BY created DESC",
            (KIND, rev, KIND, rev),
        ).fetchall()
    shop_reports.check_grant(rev)
    return {"items": [public(ledger.unpack(o)) for o in rows]}


def reconcile(rev, oid, actor, submitted, note):
    shop_reports.check_grant(rev)
    order = ledger.get(oid, KIND, rev)
    if order["actor"] != actor or order["status"] != "uncertain" or not note.strip():
        raise ServiceError(409, "请由窗口操作人核实领星实际结果并填写回执")
    result = ledger.finish(
        order,
        "recorded" if submitted else "cancelled",
        {"note": note.strip(), "submitted": submitted},
        checked=True,
    )
    return public(result)
