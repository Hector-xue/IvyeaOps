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

from . import cache, member, routing, shop, site_browser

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
    days = cache.schedule()[ITEM]
    now = time.time()
    enabled = warehouse.enabled()
    rows = []
    if enabled and account["enabled"]:
        ttl = days * policy.DAY
        for key, args, payload, stamp in store.gateway_rows(LX+"#gateway", ITEM, now-ttl):
            try:
                if args["revision"] != rev or not policy.fresh(stamp, ttl, now):
                    continue
                item = _validate(payload["data"])
                expected = cache.address(LX, rev, ITEM, item["asin"], item["site"], item["shop"])
                if expected[0] != key or payload["channel"] != "visible-grid":
                    continue
                rows.append({**item, "fetched_at": datetime.fromtimestamp(stamp, timezone.utc).isoformat()})
            except (KeyError, ValueError, TypeError, AttributeError, ServiceError):
                continue
        _current(rev)
    return {"account": account, "enabled": enabled, "days": days, "rows": rows, "sites": sorted(member.SITES),
            "api_ready": lingxing_service.is_master_enabled() and lingxing_openapi.is_configured()}


def items(rows):
    """同一站点和店铺下，同 ASIN 有多个 MSKU 时不选第一条，不跨店累加。"""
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
        groups[(names.pop(), markets.pop(), asin)].append(row)
    records = []
    for (name, site, asin), group in groups.items():
        if len(group) != 1:
            continue
        values = mapping.shop_item(asin, site, name, group)
        if values:
            try:
                records.append(_validate({"asin": asin, "site": site, "shop": name, **values}))
            except ServiceError:
                continue
    return records


# 只传回允许的可见列。表头与数据不齐、虚拟列表的隐藏行、固定列的重复副本都不能拼接。
_GRID = """({allowed,limit})=>{
  const visible=e=>e.getClientRects().length && getComputedStyle(e).visibility==='visible';
  const text=e=>e.innerText.trim();
  const rows=[];
  for (const table of document.querySelectorAll('table,[role=table],[role=grid]')) {
    if(!visible(table))continue;
    if(table.closest('.el-table__fixed,.el-table__fixed-right,.vxe-table--fixed-wrapper'))continue;
    let head=table;
    if(!table.querySelector('th,[role=columnheader]')){
      // 表头与数据拆成两张表时，只在同一控件中唯一匹配。固定列副本不参与。
      const grid=table.closest('.el-table,.vxe-table,.ant-table');
      const sibling=grid && [...grid.querySelectorAll('.el-table__header-wrapper table,.vxe-table--header-wrapper table,.ant-table-header table')].filter(visible);
      if(sibling?.length!==1)continue;
      head=sibling[0];
    }
    const heads=[...head.querySelectorAll('thead th,th[scope=col],[role=columnheader],tr:first-child>th')]
      .filter(e=>visible(e)&&!e.matches('.gutter,.col--gutter,.ant-table-cell-scrollbar')).map(text);
    if(!heads.includes('ASIN') || heads.length>100 || heads.some((h,i)=>allowed.includes(h)&&heads.indexOf(h)!==i))continue;
    const fields=heads.map((h,i)=>allowed.includes(h)?i:-1).filter(i=>i>=0);
    for (const row of table.querySelectorAll('tr,[role=row]')) {
      if(!visible(row))continue;
      const cells=[...row.querySelectorAll(':scope>td,:scope>[role=cell],:scope>[role=gridcell]')].filter(visible);
      if(!cells.length||cells.length!==heads.length||cells.some(c=>c.colSpan>1||c.rowSpan>1))continue;
      rows.push(Object.fromEntries(fields.map(i=>[heads[i],text(cells[i])])));
      if(rows.length>limit)return rows;
    }
  }
  return rows;
}"""


def read_listing(session, check):
    from ivyea_agent.desk.member import browser, mapping

    saved = json.loads(session)
    target = saved["tools"]["asin"]
    columns = [*SHOP_COLUMNS, *SITE_COLUMNS]
    for aliases in mapping.SOURCES["lingxing"]["asin"].values():
        columns.extend(aliases)
    if mapping.page_path("lingxing", target) != target or "listing" not in target.lower():
        raise member.UnavailableGrid(409, "未找到领星商品列表，请使用查单品")
    with site_browser.window(LX, storage=saved["storage"]) as page:
        check()
        page.goto(target, wait_until="domcontentloaded", timeout=20000)
        end = time.monotonic() + 14
        previous = None
        while True:
            check()
            try:
                # 不同店铺可跨站点，全页不猜当前站点，下面逐行核对站点列。
                browser.guard(page, "lingxing", "", verify_site=False)
                if mapping.page_path("lingxing", page.url) != target:
                    raise ServiceError(409, "领星页面已跳转，请重新登录后再试")
            except browser.Halt:
                raise ServiceError(409, "领星需要登录或安全验证，请重新登录后再试") from None
            rows = page.evaluate(_GRID, {"allowed": columns, "limit": LIMIT})
            if len(rows) > LIMIT:
                raise member.UnavailableGrid(409, "本页超过 100 行，请缩小领星列表或直接查单品")
            if rows and rows == previous:
                break
            if time.monotonic() >= end:
                raise member.UnavailableGrid(409, "没有读到可核对的商品表格，可直接查单品")
            previous = rows
            page.wait_for_timeout(420)
        records = items(rows)
        if not records:
            raise member.UnavailableGrid(409, "未找到店铺、站点、ASIN 和 MSKU 都能核实的商品，可直接查单品")
        check()
        renewed = {**saved, "storage": site_browser.capture_session("lingxing", page)}
        return (records, len(rows)-len(records)), json.dumps(renewed, ensure_ascii=False)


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
    for item in rows:
        addr = cache.address(LX, revision, ITEM, item["asin"], item["site"], item["shop"])
        batch.append((*addr, {"data": _validate(item), "channel": "visible-grid", "revision": 1, "warnings": []}))
    try:
        store.put_many(batch, 90*policy.DAY, fetched_at=stamp,
                       archive_day=datetime.fromtimestamp(stamp, timezone.utc).date().isoformat())
    except Exception:
        raise ServiceError(503, "已读取领星，未能写入本机数据仓。请检查磁盘空间") from None
    try:
        store.count(LX, hit=False)
    except Exception:
        logger.warning("未能记录网页读取次数", exc_info=True)
    data = await asyncio.to_thread(snapshot)
    _current(revision)
    return {**data, "imported": len(batch), "skipped": skipped}
