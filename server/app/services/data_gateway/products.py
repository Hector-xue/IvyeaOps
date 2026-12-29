"""我的店铺的领星网页来源。GET 只看当前授权的仓内记录，手动读取只看 Listing 当前页。"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections import defaultdict
from datetime import datetime, timezone

from app.core.errors import ServiceError
from app.services import lingxing_openapi, lingxing_service, warehouse
from app.services.warehouse import policy, store

from . import cache, member, routing, shop, site_browser, store_grid, web_tables

logger = logging.getLogger(__name__)
LX = routing.LX
ITEM = routing.SHOP
SHOP_COLUMNS = ("店铺", "店铺名称", "Store", "Store name")
SITE_COLUMNS = ("站点", "国家", "国家/地区", "site", "Site", "marketplace", "Marketplace")
LIMIT = 100


def _current(rev):
    if not warehouse.enabled() or member.permission(LX)["rev"] != rev:
        raise ServiceError(409, "本机数据仓或领星账号已变化，请刷新后再试")


def _validate(item):
    shop.validate(item["shop"])
    asin, site = routing.normalize(ITEM, item["asin"], "", item["site"])
    if asin != item["asin"] or site != item["site"] or site not in member.SITES:
        raise ServiceError(422, "无法核对商品与站点")
    shop.clean({k: v for k, v in item.items() if k not in {"shop", "site", "asin"}})
    return item


def snapshot():
    """不通过通用的「最近 12 条」筛选，防止市场查询把店铺商品挤走。"""
    account = member.shop_status()
    rev = account["rev"]
    retained = cache.history_view(account) and not account["enabled"]
    days = routing.CATALOG[ITEM].days if retained else cache.schedule()[ITEM]
    now = time.time()
    enabled = warehouse.enabled()
    rows = []
    if enabled and (account["enabled"] or account.get("history_only")):
        if retained:
            days, records = cache.saved_lingxing(rev, ITEM)
        else:
            records = store.gateway_rows(LX+"#gateway", ITEM, now-days*policy.DAY)
        for key, args, payload, stamp in records:
            try:
                if args["revision"] != rev or (not retained and not policy.fresh(stamp, days * policy.DAY, now)):
                    continue
                group = payload["data"]
                items_in_group = group.get("skus", [group])
                expected = cache.address(LX, rev, ITEM, group["asin"], group["site"], group["shop"])
                if expected[0] != key or payload["channel"] != "visible-grid":
                    continue
                if not isinstance(items_in_group, list) or len(items_in_group) > LIMIT:
                    continue
                for item in items_in_group:
                    if all(item[k] == group[k] for k in ("shop", "site", "asin")):
                        rows.append({**_validate(item), "fetched_at": datetime.fromtimestamp(stamp, timezone.utc).isoformat()})
            except (KeyError, ValueError, TypeError, AttributeError, ServiceError):
                continue
        live = member.history_permission()
        if not warehouse.enabled() or live["rev"] != rev or live["changed"] != account["changed"]:
            raise ServiceError(409, "本机数据仓或领星账号已变化，请刷新后再试")
    return {"account": account, "enabled": enabled, "days": days, "rows": rows, "sites": sorted(member.SITES),
            "api_ready": lingxing_service.is_master_enabled() and lingxing_openapi.is_configured()}


def items(rows, *, by_sku=False):
    """列表逐 MSKU 核对。单品查询遇到多个 MSKU 时不选第一条。"""
    from ivyea_agent.desk.member import mapping

    sites = {label.casefold(): code for code, domain in mapping.DOMAINS.items() if code in member.SITES
             for label in (code, domain, *mapping.SITES.get(code, ()))}
    groups = defaultdict(list)
    for row in rows:
        if not isinstance(row, dict) or not all(isinstance(v, str) for v in row.values()):
            continue
        names = {row[k] for k in SHOP_COLUMNS if k in row}
        markets = {sites.get(row[k].casefold()) for k in SITE_COLUMNS if k in row}
        asin = row.get("ASIN", "").upper()
        if len(names) != 1 or len(markets) != 1 or None in markets or not re.fullmatch("[A-Z0-9]{10}", asin):
            continue
        groups[(names.pop(), markets.pop(), asin, row.get("MSKU") if by_sku else None)].append(row)
    records = []
    for (name, site, asin, _), group in groups.items():
        if len(group) != 1:
            continue
        values = mapping.shop_item(asin, site, name, group)
        if values:
            try:
                records.append(_validate({"asin": asin, "site": site, "shop": name, **values}))
            except ServiceError:
                continue
    return records


def _same_page(left, right):
    return left.replace("/#/", "/").rstrip("/") == right.replace("/#/", "/").rstrip("/")


def _listing_button(page):
    """有些销售菜单只有站内路由按钮。只允许唯一的导航项，排除链接、表单和表格里的同名操作。"""
    names, _ = site_browser.TOOLS["lingxing"]["asin"]
    match = re.compile(r"^\s*(?:" + names + r")\s*$", re.I)
    options = page.locator(
        'nav button:visible, [role=menu] [role=menuitem]:visible, [role=menubar] [role=menuitem]:visible'
    ).filter(has_text=match)
    if options.count() == 1 and options.evaluate(
        """e => !e.closest('a,form,table,[role=grid],[role=table]') && !e.querySelector('a,button,input')
             && !e.hasAttribute('form') && !e.hasAttribute('aria-haspopup')"""
    ):
        return options
    return None


def read_listing(session, check):
    from ivyea_agent.desk.member import browser, mapping

    saved = json.loads(session)
    target = saved["tools"]["asin"]
    # 旧授权在登录页没有展开菜单时保存的是旧版占位入口。新版销售菜单指向 /erp/listing。
    if target == "https://erp.lingxing.com/#/erp/sc/listing":
        target = site_browser.LOGIN[LX].rstrip("/") + site_browser.TOOLS["lingxing"]["asin"][1]
    if mapping.page_path("lingxing", target) != target or "listing" not in target.lower():
        raise member.UnavailableGrid(409, "未找到领星商品列表，请使用查单品", "listing_path")
    with site_browser.window(LX, storage=saved["storage"]) as page:
        check()
        page.goto(target, wait_until="commit", timeout=22000)
        started = time.monotonic()
        end = started + 54
        hovered = followed = clicked = False
        previous = None
        while True:
            check()
            try:
                # 不同店铺可跨站点，全页不猜当前站点，下面逐行核对站点列。
                browser.guard(page, "lingxing", "", verify_site=False)
                current = mapping.page_path("lingxing", page.url)
            except browser.Halt as exc:
                store_grid.check_login(page)
                site_browser.check_warning(exc)
                raise ServiceError(409, "领星需要登录或安全验证，请重新登录后再试") from None
            except Exception as e:
                if not site_browser.transient_error(e) or page.is_closed() or time.monotonic() >= end:
                    raise
                page.wait_for_timeout(350)
                continue
            if clicked and re.fullmatch(r"https://erp\.lingxing\.com/erp/(?:[\w-]+/)*listing/?",
                                        current.replace("/#/", "/"), re.I):
                target = current
                clicked = False
            on_listing = _same_page(current, target)
            try:
                rows = web_tables.listing_rows(page, (*SHOP_COLUMNS, *SITE_COLUMNS), LIMIT) if on_listing else []
            except Exception as e:
                if not site_browser.transient_error(e) or page.is_closed() or time.monotonic() >= end:
                    raise
                rows = []
            if not on_listing and not followed and time.monotonic() - started >= 2 and site_browser.logged_in(page, "lingxing"):
                # 菜单可能晚于首页出现。只导航一次，目的地和当前页比较，不能和跳转前的入口比较。
                address = site_browser.tool_link(page, "lingxing", "asin")
                if address and _same_page(address, current):
                    target, followed = current, True
                    continue
                if address:
                    check()
                    target, followed = address, True
                    page.goto(target, wait_until="commit", timeout=20000)
                    end = time.monotonic() + 54
                    previous = None
                    continue
                if not hovered:
                    sales = page.locator(".sideBar-container .el-menu-item:visible").filter(
                        has_text=re.compile(r"^\s*销售\s*$"))
                    if not sales.count():
                        sales = page.get_by_text("销售", exact=True)
                    if sales.count() == 1 and sales.is_visible():
                        sales.hover(timeout=1800)
                        hovered = True
                elif not on_listing and (button := _listing_button(page)) is not None:
                    check()
                    button.click(timeout=2500)
                    followed = clicked = True
                    end = time.monotonic() + 54
                    previous = None
                    continue
            if len(rows) > LIMIT:
                raise member.UnavailableGrid(409, "本页超过 100 行，请缩小领星列表或直接查单品", "listing_limit")
            if rows and rows == previous and _same_page(mapping.page_path("lingxing", page.url), current):
                try:
                    browser.guard(page, "lingxing", "", verify_site=False)
                except browser.Halt as exc:
                    store_grid.check_login(page)
                    site_browser.check_warning(exc)
                    raise ServiceError(409, "领星需要登录或安全验证，请重新登录后再试") from None
                break
            if time.monotonic() >= end:
                if not on_listing:
                    raise member.UnavailableGrid(409, "领星跳转后未进入销售菜单的 Listing。已保留登录和上次读取的商品",
                                                 "listing_navigation")
                raise member.UnavailableGrid(409, "已进入领星 Listing，未读到可核对的表格。请检查筛选条件和 ASIN 列",
                                             "listing_table")
            previous = rows
            page.wait_for_timeout(420)
        records = items(rows, by_sku=True)
        if not records:
            raise member.UnavailableGrid(409, "请在领星 Listing 的列配置中显示店铺、国家、ASIN、MSKU，以及 FBA 可售、近 30 天销量或价格中的至少一列",
                                         "listing_fields")
        check()
        renewed = {**saved, "tools": {**saved["tools"], "asin": target},
                   "storage": site_browser.capture_session("lingxing", page)}
        return (records, len(rows)-len(records)), json.dumps(renewed, ensure_ascii=False)


def lookup(source, session, kind, query, site, name, check):
    # 新版 Listing 将主表和固定列分开渲染。单品与列表复用相同的行校验。
    if json.loads(session)["tools"][kind].rstrip("/") not in {
        "https://erp.lingxing.com/#/erp/sc/listing", "https://erp.lingxing.com/erp/listing"
    }:
        return site_browser.lookup(source, session, kind, query, site, name, check)
    (rows, _), renewed = read_listing(session, check)
    found = [r for r in rows if (r["asin"], r["site"], r["shop"]) == (query, site, name)]
    if len(found) != 1:
        message = ("同一 ASIN 对应多个 MSKU，请在「我的店铺」更新列表并按 MSKU 查看" if found else
                   "领星当前页没有可核对的该商品，请检查店铺、国家和列表筛选条件")
        raise member.UnavailableGrid(409, message, "listing_match")
    values = {k: v for k, v in found[0].items() if k not in {"asin", "site", "shop"}}
    return ({"provider": "lingxing", "kind": "asin", "query": query, "site": site, "shop": name,
             "values": values, "channel": "visible-grid", "revision": 1}, renewed)


async def sync(revision, actor):
    if not actor:
        raise ServiceError(403, "请登录后手动读取")
    grant = member.permission(LX)
    if not warehouse.enabled() or grant["rev"] != revision:
        raise ServiceError(409, "数据仓已关闭或领星账号已变化，请刷新后再试")
    rows, skipped = await member.listing_page(grant, read_listing)
    _current(revision)
    stamp = time.time()
    batch = []
    grouped = defaultdict(list)
    for item in rows:
        grouped[(item["asin"], item["site"], item["shop"])].append(_validate(item))
    for (asin, site, name), group in grouped.items():
        addr = cache.address(LX, revision, ITEM, asin, site, name)
        value = group[0] if len(group) == 1 else {"asin": asin, "site": site, "shop": name, "skus": group}
        batch.append((*addr, {"data": value, "channel": "visible-grid", "revision": 1, "warnings": []}))
    try:
        with member.report_write(revision, grant):
            store.put_many(batch, 90*policy.DAY, fetched_at=stamp,
                           archive_day=datetime.fromtimestamp(stamp, timezone.utc).date().isoformat())
    except ServiceError:
        raise
    except Exception:
        raise ServiceError(503, "已读取领星，未能写入本机数据仓。请检查磁盘空间") from None
    try:
        store.count(LX, hit=False)
    except Exception:
        logger.warning("未能记录网页读取次数", exc_info=True)
    data = await asyncio.to_thread(snapshot)
    _current(revision)
    return {**data, "imported": len(rows), "skipped": skipped}
