"""卖家精灵选产品，强制核验精准匹配、站点和最近 30 天。"""
from __future__ import annotations

import json
import re
import time

from app.core.errors import ServiceError
from . import member, site_browser, sprite_fields, web_tables
from .web_query import ReadUnavailable, ensure_sprite_result


def _raw(page, grid=web_tables._GRID, **options):
    cols = [*web_tables._INFO, *web_tables._MARKET, *web_tables._UNITS, *sprite_fields.PRODUCT]
    raw = page.evaluate(grid, {"allowed": cols, "keys": list(web_tables._INFO), "limit": 100, **options})
    if len(raw) > 100:
        raise ReadUnavailable(409, "选产品当前页超过 100 条，请缩小筛选范围")
    return raw


def _child_ids(row):
    return {v.upper() for key in web_tables._INFO
            for parent, v in web_tables._product_ids(row.get(key, "")) if not parent}


def _items(raw, site, detail=None):
    from ivyea_agent.desk.member import mapping

    items = []
    for row in raw:
        meta = row.get("__detail")
        if meta is not None:
            row = {k: v for k, v in row.items() if k != "__detail"}
        ids = _child_ids(row)
        if len(ids) != 1:
            continue
        asin = ids.pop()
        match = web_tables.sprite_matches([row], "asin", asin, site, recent=True)
        if not match:
            continue
        item = mapping.match("sellersprite", "asin", asin, site, match) or {}
        item.update({k: match[0][k] for k in (*sprite_fields.EXTRA["asin"], "est_sales_min") if k in match[0]})
        if "parent_units_30d" not in item:
            continue
        data = member.sanitize(member.SPRITE, "asin", asin, site,
                               {"provider": "sellersprite", "kind": "asin", "query": asin, "site": site,
                                "values": item, "revision": 1, "channel": "visible-grid"}, builtin=True)
        item = {"asin": asin, **data["values"]}
        if detail:
            item.update(detail(meta, site))
        items.append(item)
    return items


def _rows(page, site):
    return _items(_raw(page), site)


def exact_option(page):
    return page.locator("label.el-radio:visible").filter(has_text=re.compile(r"^\s*精准匹配\s*$"))


def _lookup(page, query, site, check):
    from ivyea_agent.desk.member import browser, mapping

    target = "https://www.sellersprite.com/v3/product-research"
    labels = (site, *mapping.SITES.get(site, ()))
    buttons = page.locator(".type-wrap button:visible")
    place = buttons.filter(has_text=re.compile(r"^\s*(?:"+"|".join(map(re.escape, labels))+r")\s*$"))
    recent = buttons.filter(has_text=re.compile(r"^\s*最近\s*30\s*天\s*$"))
    include = page.locator(".item:visible").filter(has_text=re.compile(r"^\s*包含关键词\s*$"))
    box = include.locator('input[placeholder^="请输入关键词"]:visible')
    submit = page.locator(".filter-footer button:visible").filter(has_text=re.compile(r"^\s*开始筛选\s*$"))
    exact = exact_option(page)

    def guard(verify=False):
        check()
        try:
            browser.guard(page, "sellersprite", site, verify_site=False)
            ensure_sprite_result(page)
            if mapping.page_path("sellersprite", page.url) != target:
                raise ReadUnavailable(409, "已离开卖家精灵选产品页面")
        except browser.Halt as exc:
            site_browser.check_warning(exc)
            raise ServiceError(409, "卖家精灵要求登录或验证，请本人确认") from None
        if verify and page.get_by_text("未登录", exact=True).first.is_visible():
            raise site_browser.LoginExpired(409, "卖家精灵要求登录，请重新授权")
        if verify and any(not active(btn) for btn in (place, recent)):
            raise ReadUnavailable(409, "无法确认选产品的站点和周期，已停止")

    def active(btn):
        return btn.count() == 1 and "active" in (btn.get_attribute("class") or "").split()

    check()
    page.goto(target, wait_until="domcontentloaded", timeout=22000)
    end = time.monotonic()+13
    while True:
        guard()
        if (all(x.count() == 1 for x in (place, recent, box, submit, exact))
                and not page.locator(".el-loading-mask.is-fullscreen:visible").count()
                and not page.get_by_text("未登录", exact=True).first.is_visible()):
            break
        if time.monotonic() >= end:
            if page.get_by_text("未登录", exact=True).first.is_visible():
                raise site_browser.LoginExpired(409, "卖家精灵要求登录，请重新授权")
            raise ReadUnavailable(409, "未找到选产品的站点、包含关键词或开始筛选控件，请核对网页权限", "controls")
        page.wait_for_timeout(350)
    for btn in (place, recent):
        if not active(btn):
            guard()
            btn.click()
            page.wait_for_timeout(450)
    guard(True)
    before = _rows(page, site)
    box.fill(query)
    if not exact.locator("input:checked").count():
        exact.click()
    if exact.locator("input:checked").count() != 1:
        raise ReadUnavailable(409, "未能确认精准匹配，已停止读取")
    exclude = page.locator(".item:visible").filter(has_text=re.compile(r"^\s*排除关键词\s*$"))
    if box.input_value().strip() != query or any(e.input_value() for e in exclude.locator("input:visible").all()):
        raise ReadUnavailable(409, "选产品的关键词筛选条件不一致，尚未提交")
    guard(True)
    submit.click()
    end = time.monotonic()+24
    previous = None
    while time.monotonic() < end:
        page.wait_for_timeout(450)
        guard(True)
        if page.locator(".el-loading-mask:visible").count():
            continue
        rows = _rows(page, site)
        if exact.locator("input:checked").count() != 1:
            raise ReadUnavailable(409, "关键词匹配方式发生变化，已保留原有结果")
        if rows and rows != before and previous == rows and box.input_value().strip() == query:
            return rows
        previous = rows
    raise ReadUnavailable(409, "选产品没有返回可核实的商品与父体销量，请检查站点、品类词和筛选结果", "selection")


def validate(query):
    if not query.strip() or not query.isprintable() or len(query) > 120 or re.search(r"@|https?://|[,，;]", query, re.I):
        raise ServiceError(422, "请输入单个品类词")


async def research(grant, query, site):
    if not member.direct(member.SPRITE, grant) or site not in member.SITES:
        raise ServiceError(409, "请核对本机卖家精灵账号及站点")
    validate(query)

    def read(session, check):
        saved = json.loads(session)
        with site_browser.window(member.SPRITE, storage=saved["storage"]) as page:
            rows = _lookup(page, query, site, check)
            check()
            saved["storage"] = site_browser.capture_session("sellersprite", page)
            return rows, json.dumps(saved, ensure_ascii=False)

    claim = member._reserve(member.SPRITE, grant, time.time())
    return await member._browser(member.SPRITE, grant, claim, read)
