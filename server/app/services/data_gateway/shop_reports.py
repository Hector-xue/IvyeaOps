"""经营报表按当前领星授权版本取数，页面和导入分开保存。"""

from __future__ import annotations

from datetime import date
import json
import time
from app.core.errors import ServiceError
from app.services import warehouse
from app.services.warehouse import policy
from . import ad_detail_grid, ads_grid, cache, member, promotion_grid, routing, site_browser, store_fields, store_grid
from .web_query import ReadUnavailable
from .web_evidence import Settlement

LX = routing.LX
AD_WINDOWS = {**ads_grid.WINDOWS, **ad_detail_grid.WINDOWS}
SYNC_KINDS = (*store_grid.PATHS, *ads_grid.WINDOWS, *ad_detail_grid.WINDOWS, promotion_grid.SCOPE)


def check_grant(revision):
    cfg = member.permission(LX)
    if not isinstance(revision, str) or not revision.strip() or revision != revision.strip():
        raise ServiceError(409, "领星网页授权版本无效，请重新登录后再试")
    if not warehouse.enabled() or cfg["rev"] != revision:
        raise ServiceError(409, "数据仓或领星账号已变化，请刷新页面")
    return cfg


def check_history(revision):
    try:
        return check_grant(revision)
    except ServiceError:
        cfg = member.history_permission()
        if cfg["enabled"]:
            raise
    if not revision or not warehouse.enabled() or cfg["rev"] != revision:
        raise ServiceError(409, "本机数据仓或领星账号已变化，请刷新页面")
    return cfg


def _key(revision, kind):
    if kind not in store_fields.REPORTS and kind not in SYNC_KINDS:
        raise ServiceError(422, "请选择支持的领星报表")
    return cache.address(LX, revision, "web_shop_report", kind, "")


def amount_quality(kind, rows):
    if kind not in ("settlement", "campaign", *ads_grid.WINDOWS, *ad_detail_grid.WINDOWS):
        return {}
    fields = ("sales", "profit", "ads_cost") if kind == "settlement" else ("ads_cost", "ads_sales")
    if kind in AD_WINDOWS:
        fields += ("clicks", "ads_orders", "impressions")
    missing = {k: sum(r.get(k) in (None, "") for r in rows) for k in ("currency", *fields)}
    missing = {k: v for k, v in missing.items() if v}
    if not missing:
        return {}
    labels = {"currency": "币种", "sales": "销售额", "profit": "毛利", "ads_cost": "广告费", "ads_sales": "广告销售额"}
    labels.update(clicks="点击", ads_orders="广告订单", impressions="曝光量")
    reason = "、".join(f"{labels[k]}缺少 {v} 行" for k, v in missing.items())
    return {"quality": "partial", "missing_fields": missing,
            "incomplete": sum(any(r.get(k) in (None, "") for k in missing) for r in rows),
            "note": reason + "。请核对三位币种代码和原表，暂停依赖缺项的汇总、建议与工单。"}


ATTRIBUTION_NOTE = ("归因窗口或结清状态未能逐行核实。只按各表复核已标币种的原值，"
                    "不要跨表相加、据此调价、否词或暂停投放。已暂停建议和工单。")


def attribution_window(rows):
    """多种窗口、部分结清、旧版无证据都不能作为同一批投放建议的依据。"""
    window = None
    for row in rows:
        days = row.get("attribution_days")
        if (row.get("attribution_settled") is not True or type(days) is not int or not 1 <= days <= 999
                or window is not None and days != window):
            return None
        window = days
    return window


def _saved_report(revision, kind, address):
    _, records = cache.saved_lingxing(revision, address[2], key=address[0])
    if not records:
        return None
    _, args, item, stamp = records[0]
    data = item.get("data") if isinstance(item, dict) else None
    if (args.get("query") != kind or not isinstance(data, dict) or data.get("kind") != kind
            or not isinstance(data.get("rows"), list)):
        raise ServiceError(409, "本机报表与所选类型不符，已停止展示")
    rows = data["rows"]
    for row in rows:
        if (not isinstance(row, dict) or not (row.get("shop") or (kind == "fba" and row.get("warehouse")))
                or (kind in AD_WINDOWS and not row.get("site"))
                or (kind in ad_detail_grid.WINDOWS and not row.get("profile_id"))):
            raise ServiceError(409, "本机报表缺少可核对的店铺或仓库，已停止展示")
    if kind in AD_WINDOWS:
        _ad_end(data.get("period"), AD_WINDOWS[kind])
    return item, stamp


def snapshot(revision, kind):
    cfg = check_history(revision) or {}
    address = _key(revision, kind)
    found = (_saved_report(revision, kind, address) if cache.history_view(cfg)
             else cache.get(address, 90 * policy.DAY))
    if (check_history(revision) or {}).get("changed") != cfg.get("changed"):
        raise ServiceError(409, "领星网页授权已变化，请刷新后核对报表")
    if not found:
        return {"kind": kind, "rows": [], "fetched": 0}
    item, stamp = found
    data = {**_snapshot_data(item, kind), "fetched": stamp, "stale": stamp + policy.DAY < time.time()}
    if kind in AD_WINDOWS:
        data["attribution_window"] = attribution_window(data["rows"])
        if data["rows"] and not data["attribution_window"]:
            # 长报表的工具预览可能裁切行列表，限制说明须先于明细。
            data = {"note": (data.pop("note", "") or "") + ATTRIBUTION_NOTE, **data}
    return data


def _snapshot_data(item, kind):
    data = item["data"]
    if item.get("revision") != 2 and kind != promotion_grid.SCOPE:
        # 旧缓存不能区分显式币种与根据站点补出的代码。只在读时降级，原件不变。
        mask = {"currency", "acos", "roas", "tacos", "margin", "cpc"}
        rows = [{k: v for k, v in r.items() if k not in mask} for r in data["rows"]]
        data = {**data, "rows": rows, **amount_quality(kind, rows), "currency_source": "legacy_unverified"}
    elif kind in AD_WINDOWS:
        # 早期快照的质量标签只核对金额，重读时也要检查计数覆盖。
        data = {**data, **amount_quality(kind, data["rows"])}
    return data


def _retains_rows(old, rows, missing):
    # 部分页不能靠同名店、重复键或缺项换行声称质量没有下降。
    def indexed(items):
        fields = ("shop", "site", "profile_id", "asin", "msku", "campaign_id", "campaign",
                  "group_id", "id", "word", "match", "expression")
        return {tuple(r.get(k) for k in fields): r for r in items}

    previous, current = indexed(old), indexed(rows)
    if len(previous) != len(old) or len(current) != len(rows) or not previous.keys() <= current.keys():
        return False
    for key, before in previous.items():
        after = current[key]
        if any(before.get(f) is not None and after.get(f) is None for f in missing):
            return False
        if before.get("currency") and before["currency"] != after.get("currency"):
            return False
    return True


def _ad_end(period, days):
    if period is None:
        return None
    try:
        start, end = (date.fromisoformat(d) for d in period)
        if (end - start).days + 1 == days:
            return end
    except (TypeError, ValueError):
        raise ServiceError(409, "广告报表日期无法核对，已保留原报表") from None
    raise ServiceError(409, "广告报表日期与指定窗口不一致，已保留原报表")


def _settlement_end(period):
    if period is None:
        return None
    try:
        start, end = (date.fromisoformat(value) for value in period)
        if start <= end:
            return end
    except (TypeError, ValueError):
        pass
    raise ServiceError(409, "结算报表日期无法核对，已保留原报表")


def save(revision, kind, raw, *, pages=1, period=None, origin="visible-grid", grant=None, read_started_ns=None):
    started = time.time_ns() if read_started_ns is None else read_started_ns
    end = _ad_end(period, AD_WINDOWS[kind]) if kind in AD_WINDOWS else None
    if kind == "settlement":
        end = _settlement_end(period)
    if grant is None:
        grant = check_grant(revision)
    if kind == promotion_grid.SCOPE:
        origin, rows, skipped = raw["origin"], raw["rows"], 0
        raw = rows
    elif kind in ad_detail_grid.WINDOWS:
        rows, skipped = raw, 0
    elif kind in ads_grid.WINDOWS:
        rows, skipped = store_fields.normalize_batch("campaign", raw, web_campaign=True)
        if skipped or len({r["campaign_id"] for r in rows}) != len(raw):
            raise ServiceError(409, "领星广告活动存在缺失或重复的记录，已保留上次报表")
    else:
        rows, skipped = store_fields.normalize_batch(kind, raw)
    info = {"kind": kind, "pages": pages, "period": period, "origin": origin, "skipped": skipped, "total": len(raw)}
    if kind in ("campaign", "settlement") and skipped:
        # 文件末尾总计不属于有效活动，其他拒收行不能静默缺失。
        summaries = sum(store_fields.clean(row.get("广告活动", "")) in ("合计", "总计") for row in raw)
        if kind != "campaign" or summaries != skipped:
            raise ServiceError(409, "存在无法核对的行，已保留原报表。请核对活动、商品和金额")
    quality = amount_quality(kind, rows)

    def verify_previous(item):
        previous = _snapshot_data(item, kind)
        if read_started_ns is not None and item.get("read_started_ns", 0) >= started:
            raise ServiceError(409, "同一报表已有更新的读取结果，已丢弃迟到响应")
        if kind == "settlement":
            prior = _settlement_end(previous.get("period"))
            if prior and (not end or end < prior):
                raise ServiceError(409, "结算报表日期早于已保存记录或缺失，已保留原报表")
        if kind in ("campaign", "promotion") and previous.get("period") and not period:
            raise ServiceError(409, "已有注明日期的报表，请通过本机数据仓核对日期并导入")
        if kind in AD_WINDOWS:
            prior = _ad_end(previous.get("period"), AD_WINDOWS[kind])
            if prior and (not end or end < prior):
                raise ServiceError(409, "广告报表日期早于已保存记录或缺失，已保留原报表")
            if prior and end == prior and previous["rows"] and not rows:
                raise ServiceError(409, "同一日期的广告明细突然为空，请核对筛选范围，已保留原报表")
        if not quality:
            return
        old = amount_quality(kind, previous["rows"]).get("missing_fields", {})
        if (
            any(n > old.get(k, 0) or n * len(previous["rows"]) > old.get(k, 0) * len(rows)
                for k, n in quality["missing_fields"].items())
            or not _retains_rows(previous["rows"], rows, quality["missing_fields"])
        ):
            raise ServiceError(409, quality["note"] + "已保留原报表。")

    info.update(quality)
    check_grant(revision)
    with member.report_write(revision, grant):
        payload = {"data": {**info, "rows": rows}, "channel": origin, "revision": 2}
        payload["read_started_ns"] = started
        if not cache.remember(
            _key(revision, kind), payload, time.time(),
            verify_previous=verify_previous,
        ):
            raise ServiceError(503, "报表未能保存到本机数据仓，请检查磁盘空间")
    if check_grant(revision)["changed"] != grant["changed"]:
        raise ServiceError(409, "领星网页授权已变化，请重新核对报表")
    return {**info, "imported": len(rows)}


async def sync(revision, kind, progress=None):
    grant = check_grant(revision)
    if kind not in SYNC_KINDS:
        raise ServiceError(422, "请通过对应的领星导出文件导入活动明细")

    def read(session, check):
        saved = json.loads(session)
        try:
            opts = {"campaign": True} if kind in ads_grid.WINDOWS or kind in ad_detail_grid.WINDOWS else {}
            with site_browser.window(LX, storage=saved["storage"], **opts) as page:
                check()
                if kind == promotion_grid.SCOPE:
                    raw, pages, window = promotion_grid.read_pages(page, check, progress)
                elif kind in ad_detail_grid.WINDOWS:
                    raw, pages, window = ad_detail_grid.read_pages(page, kind, check, progress)
                elif kind in ads_grid.WINDOWS:
                    raw, pages, window = ads_grid.read_pages(page, ads_grid.WINDOWS[kind], check, progress)
                elif kind == "settlement":
                    with Settlement(page) as evidence:
                        page.goto(store_grid.ORIGIN + store_grid.PATHS[kind], wait_until="commit", timeout=26000)
                        raw, pages, window = store_grid.read_pages(page, kind, check, progress, evidence=evidence)
                else:
                    page.goto(store_grid.ORIGIN + store_grid.PATHS[kind], wait_until="commit", timeout=26000)
                    raw, pages, window = store_grid.read_pages(page, kind, check, progress)
                if not raw and kind not in ad_detail_grid.WINDOWS:
                    raise store_grid.unavailable("报表页面没有返回记录")
                check()
                saved["storage"] = site_browser.capture_session("lingxing", page)
                return (raw, pages, window), json.dumps(saved, ensure_ascii=False)
        except ServiceError:
            raise
        except Exception as exc:
            raise ReadUnavailable(409, "领星报表加载中断，已保留旧记录和登录状态", type(exc).__name__) from None

    # 订单和逐店广告可能有数十页，共用领星长报表的串行读取窗口。
    timeout = member.AD_DETAIL_TIMEOUT if kind in (*ad_detail_grid.WINDOWS, promotion_grid.SCOPE) else member.REPORT_TIMEOUT
    # 在进入浏览器队列之前记录先后。最终比较与当前值和日观测写入在同一仓库事务内完成。
    read_started_ns = time.time_ns()
    rows, pages, window = await member.listing_page(grant, read, timeout=timeout)
    if progress and kind not in ad_detail_grid.WINDOWS:
        progress(pages, pages)
    return save(revision, kind, rows, pages=pages, period=window, grant=grant, read_started_ns=read_started_ns)
