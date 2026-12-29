"""领星销售菜单。活动排期与订单实际使用的编码分开，绝不从成交推测起止时间。"""

from __future__ import annotations

from collections import Counter
import re
import time
from urllib.parse import urlsplit

from . import site_browser, store_fields, store_grid

SCOPE = "promotion_calendar"
TABS = ("秒杀", "价格折扣", "优惠券", "管理促销")
LOADING = ".el-loading-mask:visible,.vxe-loading.is--visible:visible"


def unavailable(reason):
    return store_grid.unavailable("领星促销" + reason, SCOPE)


def guard(page, check, path=None):
    check()
    if (page.is_closed() or not site_browser._url_allowed("lingxing", page.url)
            or urlsplit(page.url).netloc != "erp.lingxing.com"
            or (path and urlsplit(page.url).path.rstrip("/") != path)
            or page.locator('input[type=password]:visible,iframe[src*="captcha" i]:visible').count()):
        raise unavailable("页面已跳转或需要本人验证")
    store_grid.check_notice(page)


def open_report(page, check):
    page.goto(store_grid.ORIGIN + "/erp/listing", wait_until="commit", timeout=45000)
    sales = page.locator(".sideBar-container .el-menu-item:visible").filter(has_text=re.compile(r"^\s*销售\s*$"))
    sales.wait_for(timeout=45000)
    guard(page, check)
    if not site_browser.logged_in(page, "lingxing"):
        raise unavailable("未确认登录状态")
    sales.click(timeout=15000)
    menus = page.locator(".submenu-block:visible:not(.no-auth)")
    schedule = menus.get_by_text("促销活动", exact=True)
    denied = page.locator(".submenu-block.no-auth:visible .no-auth-name:visible").filter(
        has_text=re.compile(r"^\s*促销活动\s*$")
    )
    until = time.monotonic() + 10
    while time.monotonic() < until:
        page.wait_for_timeout(350)
        guard(page, check)
        if schedule.count() == 1:
            schedule.click(timeout=6000)
            page.get_by_text(TABS[0], exact=True).first.wait_for(timeout=35000)
            guard(page, check)
            return "activities", urlsplit(page.url).path.rstrip("/")
        if denied.count():
            orders = menus.get_by_text("订单列表", exact=True)
            if orders.count() != 1:
                raise unavailable("活动和订单列表均无查看权限，请联系领星管理员")
            orders.click(timeout=6000)
            page.wait_for_url(store_grid.ORIGIN + "/erp/orderList**", timeout=35000)
            return "order-codes", "/erp/orderList"
    raise unavailable("菜单未就绪，请核对销售菜单和查看权限")


# 只从指定列取值。订单号、买家、地址、备注连浏览器都不离开。
_EXTRACT = r"""(main, orders) => {
 const headers = [...main.querySelectorAll("thead th")];
 const headings = headers.map(h=>h.textContent.replace(/\s/g,""));
 const column = (...labels) => headings.findIndex(t=>labels.includes(t));
 const shop=column("店铺/国家","店铺"), state=column(orders?"订单状态":"促销状态","状态");
 const stamp=orders?column("下单时间"):column("促销时间","活动时间");
 const name=column(...(orders?["促销编码"]:["促销名称","活动名称"]));
 const product=column("商品信息"), promoId=column("促销ID","活动ID");
 if(Math.min(shop,state,stamp,name,orders?product:promoId)<0)return null;
 const text=el=>el?.textContent?.trim()||"";
 const rows=[...main.querySelectorAll("tbody tr.vxe-body--row")];
 const fields=[shop,state,stamp,name,orders?product:promoId];
 if(rows.some(r=>fields.some(i=>{
   const col=[...headers[i].classList].find(c=>/^col_\d+$/.test(c));
   return !r.cells[i] || (col&&!r.cells[i].classList.contains(col));
 })))return null;
 return rows.map(r=>{
   const c=r.cells, store=text(c[shop]?.querySelector(".oneLine"))||text(c[shop]);
   const common={shop:store, state:text(c[state]), time:text(c[stamp])};
   if(!orders)return {...common,name:text(c[name]?.querySelector(".oneLine"))||text(c[name]),id:text(c[promoId])};
   const asins=[...c[product].querySelectorAll(".order-product-field")].filter(e=>
     /^ASIN\s*[:：]?$/i.test(text(e.querySelector(".ak-quinary-text")))).map(e=>text(e.querySelector(".oneCopyLine")));
   const codes=[...c[name].querySelectorAll(".el-popover__reference")].map(text).filter(Boolean);
   return {...common, codes:codes.length?codes:[text(c[name])], asins:[...new Set(asins)]};
 });
}"""


def _read_table(page, check, path, *, orders, progress):
    page.locator(store_grid.PAGER + ",.vxe-table--empty-content:visible").first.wait_for(timeout=38000)
    table = page.locator(".vxe-table--main-wrapper:visible")
    first = last_page = period = None
    number, rows = 1, []
    while True:
        until = time.monotonic() + 28
        previous = None
        while time.monotonic() < until:
            page.wait_for_timeout(450)
            guard(page, check, path)
            if page.locator(LOADING).count() or table.count() != 1:
                previous = None
                continue
            paging, window = store_grid.paging(page), store_grid.period(page)
            if not window:
                continue
            if paging is None or paging[1] == 0:
                empty = page.locator(".vxe-table--empty-content:visible")
                if number == 1 and empty.count() == 1:
                    label = empty.inner_text().strip()
                    if label not in ("暂无数据", "暂无相关数据", "暂无记录", "没有匹配结果", "无数据", "No data"):
                        raise unavailable("未显示可核对的空结果，请检查报表状态")
                    if page.locator(store_grid.PAGER).count() and (not paging or paging[0] != 1 or paging[2] < 1):
                        raise unavailable("空表的分页信息无法核对")
                    if table.evaluate(_EXTRACT, orders) != []:
                        raise unavailable("空表与字段或记录数不符")
                    evidence = (label, paging, window)
                    if previous == evidence:
                        return [], 1, window
                    page.wait_for_timeout(1400)
                    previous = evidence
                else:
                    previous = None
                continue
            if paging[0] != number:
                continue
            _, total, size = paging
            if not 0 < total <= store_grid.MAX_ROWS or not 0 < size <= 1000:
                raise unavailable("报表范围过大，请缩小查询范围")
            if first and (first != (total, size) or period != window):
                raise unavailable("读取时日期或总数变化，请重试")
            batch = table.evaluate(_EXTRACT, orders)
            if batch is None:
                raise unavailable("缺少日期、店铺或促销列，请核对表头")
            if (len(batch) == min(size, total-len(rows)) and batch == previous
                    and batch != last_page):
                break
            previous = batch
        else:
            raise unavailable(f"第 {number} 页未能核对日期、页码和行数")
        first, period, last_page = (total, size), window, batch
        rows.extend(batch)
        if progress:
            progress(number, (total + size - 1)//size)
        if len(rows) == total:
            return rows, number, period
        guard(page, check, path)
        page.locator(store_grid.PAGER + " button.btn-next:visible").click(timeout=6500)
        number += 1


def order_codes(rows, period):
    counts = Counter()
    for row in rows:
        if row["state"].lower() in ("canceled", "cancelled", "已取消", "取消"):
            continue
        codes = {code.strip() for code in row["codes"] if code.strip() not in ("", "-", "--", "—")}
        if not codes:
            continue
        day = store_fields.text_value(row["time"], "start")
        shop = store_fields.text_value(row["shop"], "shop")
        if not day or not period[0] <= day <= period[1] or not shop or not row["state"]:
            raise unavailable("下单日期、状态或店铺无法核对")
        # 多商品订单的编码属于整笔订单，不逐一归到某件商品。
        asin = store_fields.text_value(row["asins"][0], "asin") if len(row["asins"]) == 1 else ""
        for value in codes:
            code = store_fields.text_value(value, "promotion")
            if not code:
                raise unavailable("编码格式无法核对")
            counts[day, shop, code, asin or ""] += 1
    return [{"day": day, "shop": shop, "code": code, "asin": asin, "orders": count}
            for (day, shop, code, asin), count in sorted(counts.items(), reverse=True)]


def activities(rows, tab):
    result = []
    for row in rows:
        dates = re.findall(r"\d{4}[-/]\d{2}[-/]\d{2}", row["time"])
        values = {key:store_fields.text_value(row[key], key) for key in ("shop", "name", "state", "id")}
        if len(dates) != 2 or not all(values.values()):
            raise unavailable("活动时间或名称无法核对")
        start, end = (store_fields.text_value(d, "start") for d in dates)
        if not start or not end or start > end:
            raise unavailable("起止日期无法核对")
        result.append({"promotion":values["name"], "promotion_id":values["id"], "shop":values["shop"],
                       "state":values["state"], "promo_type":tab, "start":start, "end":end})
    return result


def read_pages(page, check, progress=None):
    mode, path = open_report(page, check)
    if mode == "order-codes":
        raw, pages, window = _read_table(page, check, path, orders=True, progress=progress)
        entries = order_codes(raw, window)
    else:
        entries, pages, window = [], 0, None
        for num, tab in enumerate(TABS, 1):
            guard(page, check, path)
            control = page.get_by_role("tab", name=tab, exact=True)
            if not control.count():
                control = page.get_by_text(tab, exact=True).first
            if control.get_attribute("aria-selected") != "true":
                control.click(timeout=6500)
                page.wait_for_timeout(1350)
                if control.get_attribute("aria-selected") == "false":
                    raise unavailable("活动类型切换未完成")
            rows, count, dates = _read_table(page, check, path, orders=False, progress=None)
            if window and window != dates:
                raise unavailable("各类活动的查询日期不一致")
            entries.extend(activities(rows, tab))
            pages, window = pages + count, dates
            if progress:
                progress(num, len(TABS))
        if len({(r["shop"], r["promo_type"], r["promotion_id"]) for r in entries}) != len(entries):
            raise unavailable("列表中有重复的活动编号")
    guard(page, check, path)
    return {"origin": mode, "rows": entries}, pages, window
