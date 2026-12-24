"""经营报表按当前领星授权版本取数，页面和导入分开保存。"""

from __future__ import annotations

import json
import time
from app.core.errors import ServiceError
from app.services import warehouse
from app.services.warehouse import policy
from . import ad_detail_grid, ads_grid, cache, member, routing, site_browser, store_fields, store_grid
from .web_query import ReadUnavailable

LX = routing.LX
SYNC_KINDS = (*store_grid.PATHS, *ads_grid.WINDOWS, *ad_detail_grid.WINDOWS)


def check_grant(revision):
    cfg = member.permission(LX)
    if not warehouse.enabled() or cfg["rev"] != revision:
        raise ServiceError(409, "数据仓或领星账号已变化，请刷新页面")
    return cfg


def _key(revision, kind):
    if kind not in store_fields.REPORTS and kind not in SYNC_KINDS:
        raise ServiceError(422, "请选择支持的领星报表")
    return cache.address(LX, revision, "web_shop_report", kind, "")


def snapshot(revision, kind):
    check_grant(revision)
    found = cache.get(_key(revision, kind), 90 * policy.DAY)
    if not found:
        return {"kind": kind, "rows": [], "fetched": 0}
    item, stamp = found
    check_grant(revision)
    return {**item["data"], "fetched": stamp, "stale": stamp + policy.DAY < time.time()}


def save(revision, kind, raw, *, pages=1, period=None, origin="visible-grid"):
    if kind in ad_detail_grid.WINDOWS:
        rows, skipped = raw, 0
    elif kind in ads_grid.WINDOWS:
        rows, skipped = store_fields.normalize_batch("campaign", raw, web_campaign=True)
        if skipped or len({r["campaign_id"] for r in rows}) != len(raw):
            raise ServiceError(409, "领星广告活动存在缺失或重复的记录，已保留上次报表")
    else:
        rows, skipped = store_fields.normalize_batch(kind, raw)
    info = {"kind": kind, "pages": pages, "period": period, "origin": origin, "skipped": skipped, "total": len(raw)}
    check_grant(revision)
    if not cache.remember(
        _key(revision, kind), {"data": {**info, "rows": rows}, "channel": origin, "revision": 1}, time.time()
    ):
        raise ServiceError(503, "报表未能保存到本机数据仓，请检查磁盘空间")
    check_grant(revision)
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
                if kind in ad_detail_grid.WINDOWS:
                    raw, pages, window = ad_detail_grid.read_pages(page, kind, check, progress)
                elif kind in ads_grid.WINDOWS:
                    raw, pages, window = ads_grid.read_pages(page, ads_grid.WINDOWS[kind], check, progress)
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

    timeout = member.AD_DETAIL_TIMEOUT if kind in ad_detail_grid.WINDOWS else member.REPORT_TIMEOUT
    rows, pages, window = await member.listing_page(grant, read, timeout=timeout)
    if progress and kind not in ad_detail_grid.WINDOWS:
        progress(pages, pages)
    return save(revision, kind, rows, pages=pages, period=window)
