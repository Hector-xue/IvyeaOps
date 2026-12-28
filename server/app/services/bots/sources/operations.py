"""经营异常建单。预览与轮询使用同一份看板和判断，永远不操作店铺。"""
from __future__ import annotations

import asyncio
from datetime import date, datetime
from hashlib import sha256
import json
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .base import Item, SourceError

KIND = "operation"
RULES = {
    "inventory": ("库存与断货", "生成补货分析", "覆盖天数低于", 21, "天",
                  "结合可售和在途估算库存覆盖天数，排除长期无库存、无动销的 SKU。"),
    "ads": ("广告无转化", "排查广告浪费", "近 7 天花费至少", 30, "店铺币种",
            "按广告活动检查花费达到门槛、归因订单为零的投放。"),
    "profit": ("ASIN 亏损", "分析亏损原因", "毛利低于", 0, "店铺币种",
               "按店铺、币种和 ASIN 汇总结算期毛利，检查低于门槛的商品。"),
    "promo": ("促销即将结束", "准备促销复盘", "距结束不超过", 3, "天",
              "只看有明确结束日期的活动。订单中的编码不参与临期判断。"),
    "listing": ("Listing 待补齐", "补齐 Listing 素材与文案", "", 0, "",
                "检查工作台项目的标题、五点和商品图，跳过正在处理的项目。"),
}


def catalog():
    return [{"key": key, "label": label, "title": title, "threshold": field, "default": value, "unit": unit,
             "description": desc} for key, (label, title, field, value, unit, desc) in RULES.items()]


def authorize(owner, cfg):
    admin = owner.get("role") == "admin"
    if not admin and ("agents" not in (owner.get("permissions") or []) or cfg["rule"] != "listing"
                      or "listing" not in (owner.get("permissions") or [])):
        raise SourceError("当前账号缺少对应的经营看板或 Listing 权限")


def check(cfg):
    rule = str(cfg.get("rule") or "")
    if rule not in RULES:
        raise SourceError("请选择经营规则")
    channel = "project" if rule == "listing" else str(cfg.get("channel") or "warehouse")
    if rule != "listing" and channel not in ("warehouse", "api"):
        raise SourceError("请选择本机数据仓或领星 API")
    zone = str(cfg.get("zone") or "Asia/Shanghai")
    try:
        ZoneInfo(zone)
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise SourceError("时区无法识别") from exc
    try:
        value = float(cfg.get("value", RULES[rule][3]))
        if rule in ("inventory", "promo") and (not value.is_integer() or not 1 <= value <= 365):
            raise ValueError
        if not -10**8 <= value <= 10**8 or (rule == "ads" and value <= 0):
            raise ValueError
    except (ValueError, TypeError, OverflowError) as exc:
        raise SourceError("检查数值，天数需为 1 至 365 的整数，花费需大于零") from exc
    return {"rule": rule, "value": f"{value:.12g}", "zone": zone, "channel": channel}


def _json(s):
    try:
        return json.loads(s) if isinstance(s, str) else s
    except ValueError:
        return None


def _projects():
    from app.services.listing import common
    db = common._db()
    try:
        items = db.execute("""SELECT id, marketplace, asin, title, bullets, copy_result, creative_sets,
                              scrape_data, image_slots FROM listing_projects p
                              WHERE NOT EXISTS(SELECT 1 FROM listing_jobs j WHERE j.project_id=p.id
                                  AND j.status='running') ORDER BY updated_at DESC""")
        out = []
        for row in items:
            copy = common._parse_copy_result(_json(row["copy_result"]) or row["copy_result"]) or {}
            sets = _json(row["creative_sets"]) or {}
            gallery = (sets.get("gallery") or {}).get("images") or []
            scrape = _json(row["scrape_data"]) or {}
            slots = _json(row["image_slots"]) or []
            if isinstance(slots, dict):
                slots = list(slots.values())
            missing = []
            if not str(row["title"] or "").strip() and not copy.get("titles"):
                missing.append("标题")
            if not (_json(row["bullets"]) or copy.get("bullets_a") or copy.get("bullets_b")):
                missing.append("五点")
            if not (any(isinstance(x, dict) and (x.get("final_url") or x.get("url")) for x in [*gallery, *slots])
                    or scrape.get("uploaded_images") or scrape.get("reference_images") or scrape.get("imageUrls")):
                missing.append("商品图")
            if missing:
                out.append({"store": row["marketplace"], "asin": row["asin"], "id": row["id"], "missing": missing})
        return out, "Listing 工作台"
    finally:
        db.close()


def _warehouse(rule, value):
    from app.services.data_gateway import member, routing, shop_reports, store_boards

    rev = member.permission(routing.LX)["rev"]
    kind = {"inventory": "fba", "profit": "settlement", "ads": "campaign_7d", "promo": "promotion_calendar"}[rule]
    snap = shop_reports.snapshot(rev, kind)
    if rule == "promo" and snap.get("origin") != "activities":
        if not snap["fetched"] or snap.get("stale"):
            snap = shop_reports.snapshot(rev, "promotion")
        else:
            imported = shop_reports.snapshot(rev, "promotion")
            if not imported["fetched"]:
                raise SourceError("缺少活动排期，需要领星「销售 → 促销活动」查看权限。订单编码不能推算结束日")
            snap = imported
    if not snap["fetched"] or snap.get("stale"):
        raise SourceError("缺少 24 小时内读取的报表，请先到我的店铺刷新对应看板")
    if snap.get("skipped") or (rule in ("ads", "profit") and store_boards._provisional(snap)):
        raise SourceError("报表存在跳过的行或未结束的业务日，暂停建单，请在日结后刷新")
    if rule in ("ads", "profit") and snap.get("incomplete"):
        raise SourceError(snap["note"])
    if rule == "inventory":
        rows = store_boards._inventory(snap, 60, int(value))["rows"]
    elif rule == "profit":
        rows = store_boards._profit(snap)["rows"]
    elif rule == "ads":
        if snap["rows"] and not shop_reports.attribution_window(snap["rows"]):
            raise SourceError(shop_reports.ATTRIBUTION_NOTE)
        rows = store_boards._ads(snap, None)["by_campaign"]
    else:
        rows = store_boards._promo(snap, False)["items"]
    shop_reports.check_grant(rev)
    label = "已导入排期" if snap.get("kind") == "promotion" else "本机数据仓"
    return rows, label + " · " + (" 至 ".join(snap.get("period") or []) or "最新报表")


async def _data(cfg):
    rule, value = cfg["rule"], float(cfg["value"])
    if rule == "listing":
        return await asyncio.to_thread(_projects)
    if cfg["channel"] == "warehouse":
        return await asyncio.to_thread(_warehouse, rule, value)
    from app.services import ads_board_service, promotions_service, store_insights_service
    if rule == "inventory":
        board = await store_insights_service.inventory(warn_days=int(value))
    elif rule == "profit":
        board = await store_insights_service.profit(days=7)
    elif rule == "ads":
        board = await ads_board_service.board(days=7, top=10000)
        if board.get("campaign_count", 0) > len(board["by_campaign"]):
            raise SourceError("广告活动超出看板返回范围，无法完整核对")
    else:
        board = await promotions_service.board(horizon_days=int(value))
    if (board.get("quality", "complete") != "complete" or board.get("errors") or board.get("stale") or (board.get("freshness") or {}).get("stale")
            or any(s.get("error") for s in board.get("stores") or [])):
        raise SourceError("领星 API 返回不完整或报表已过期，请检查对应看板")
    return board[{"ads": "by_campaign", "promo": "items"}.get(rule, "rows")], "领星 API · " + (
        board.get("window") or ("近 7 天" if rule in ("profit", "ads") else "当前看板"))


def evaluate(cfg, rows, origin, today: date):
    rule, value = cfg["rule"], float(cfg["value"])
    found = {}
    skipped = 0
    for row in rows:
        store = str(row.get("store") or "")
        target = str(row.get("asin") or row.get("msku") or "")
        identity = target
        unit = row.get("currency") or ""
        if rule == "inventory":
            days = row.get("cover_days")
            if row.get("dormant"):
                continue
            if (row.get("fulfillable") is None or row.get("inbound") is None
                    or (days is None and (row.get("status") != "out" or row.get("reserved") is None))):
                skipped += 1
                continue
            if days is not None and days >= value:
                continue
            identity = row.get("msku") or target
            target = " · ".join(dict.fromkeys(filter(None, (target, row.get("msku")))))
            rank = days or 0
            info = f"可售 {row['fulfillable']} 件，在途 {row['inbound']} 件，预计覆盖 {rank:g} 天"
        elif rule == "ads":
            target = row.get("name") or row.get("campaign_id")
            identity = row.get("campaign_id") or target
            if (not unit or row.get("missing_spend_or_orders") or row.get("spend") is None or row.get("orders") is None
                    or (row["orders"] == 0 and row.get("sales") not in (None, 0))):
                skipped += 1
                continue
            if row["spend"] < value or row["orders"] != 0:
                continue
            rank = -row["spend"]
            info = f"广告花费 {row['spend']:,.2f} {unit}，归因订单 0 笔，活动编号 {identity}"
        elif rule == "profit":
            if not unit or row.get("profit") is None:
                skipped += 1
                continue
            if row["profit"] >= value:
                continue
            rank = row["profit"]
            info = f"毛利 {rank:,.2f} {unit}，低于 {value:g} {unit}"
        elif rule == "promo":
            if row.get("phase") in ("ended", "closed"):
                continue
            try:
                end = date.fromisoformat(row["end_local"][:10])
            except (ValueError, TypeError, KeyError):
                skipped += 1
                continue
            rank = (end - today).days
            if not 0 <= rank <= value:
                continue
            target = row["name"]
            identity = (row.get("kind"), row.get("promotion_id") or target, str(end))
            info = f"计划结束日 {end}，还有 {rank} 天"
        else:
            target = target or row["id"]
            identity = row["id"]
            rank = -len(row["missing"])
            info = f"项目 {row['id']} 尚缺" + "、".join(row["missing"])
        if not store or not target:
            skipped += 1
            continue
        key = json.dumps([str(today), rule, store, row.get("sid"), identity, unit], ensure_ascii=False)
        ref = sha256(key.encode()).hexdigest()[:20]
        if ref not in found or rank < found[ref][0]:
            title = f"{RULES[rule][1]} · {target} · {store}"
            found[ref] = rank, Item(ref=ref, title=title, body=f"{origin}\n{info}", author=RULES[rule][0])
    return [item for _, item in sorted(found.values(), key=lambda pair: pair[0])], skipped


async def scan(cfg):
    try:
        rows, origin = await _data(cfg)
        today = datetime.now(ZoneInfo(cfg["zone"])).date()
        items, skipped = evaluate(cfg, rows, origin, today)
        if not rows and cfg["rule"] not in ("promo", "listing"):
            raise SourceError("对应看板暂无可核对的记录，请先刷新报表")
        note = f"{origin} · 命中 {len(items)} 项"
        if skipped:
            note += f" · 跳过 {skipped} 项缺少指标的记录"
        return items, note
    except SourceError:
        raise
    except Exception as exc:
        raise SourceError("读取失败，请检查所选来源、权限和报表是否已就绪") from exc


class OperationsAdapter:
    kind = KIND
    label = "经营异常"
    fields = []
    check = staticmethod(check)

    async def fetch(self, cfg, limit):
        items, _ = await scan(cfg)
        return items[:limit]

    async def started(self, cfg, item_ref, mission):
        # 本机规则无外部状态需要修改。
        return None

    async def writeback(self, cfg, item_ref, text, ok):
        # 完成状态只更新本机建单记录。
        return None
