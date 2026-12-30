"""网页查询。只通过网站的正常控件提交一次，在同一页等待可核对的结果。"""
from __future__ import annotations

import logging
import re
import time
from collections import deque
from urllib.parse import urlsplit

from app.core.errors import ServiceError
from . import web_tables, sprite_fields
from .session_errors import LoginExpired

logger = logging.getLogger(__name__)


class ReadUnavailable(ServiceError):
    """这次读取不能完成，但没有发现授权失效。保留原会话，不自动重试。"""

    def __init__(self, status_code, detail, stage="grid"):
        super().__init__(status_code, detail)
        self.stage = stage


def ensure_sprite_result(page):
    # A failed search may leave an older table visible. Never forward page text.
    if page.locator(".el-message--error:visible, .el-alert--error:visible").count():
        raise ReadUnavailable(409, "卖家精灵网页提示错误，已停止读取并保留原有数据", "business")


def _sprite_guard(page, target, site, *, selecting=False):
    from ivyea_agent.desk.member import browser, mapping

    browser.guard(page, "sellersprite", site, verify_site=not selecting)
    # 关键词挖掘工具提交查询后补上末尾斜杠，仍需逐字核实站点和工具路径。
    if mapping.page_path("sellersprite", page.url).removesuffix("/") != target.removesuffix("/"):
        raise ReadUnavailable(409, "卖家精灵已离开查询页，请检查账号的工具权限", "navigation")
    guest = page.get_by_text("未登录", exact=True).first.is_visible()
    if guest and not selecting:
        raise LoginExpired(409, "卖家精灵要求登录，请在「我的账号」重新授权")
    if not guest:
        ensure_sprite_result(page)
    return guest


def wait_for_sprite(page, target, site, check):
    """工具页初始化时账号按钮可能先显示“未登录”。遮罩未撤掉不点选站点。"""

    until = time.monotonic() + 12
    while True:
        check()
        guest = _sprite_guard(page, target, site, selecting=True)
        loading = page.locator(".el-loading-mask.is-fullscreen:visible").count()
        if not guest and not loading:
            return
        if time.monotonic() >= until:
            if guest:
                raise LoginExpired(409, "卖家精灵未能恢复登录，请在「我的账号」重新登录并授权")
            raise ReadUnavailable(409, "卖家精灵工具页仍在加载，尚未提交查询。请稍后再试", "loading")
        page.wait_for_timeout(300)


def _controls(page, kind, site, target, check):
    from ivyea_agent.desk.member import browser

    until = time.monotonic() + 9
    while True:
        check()
        try:
            _sprite_guard(page, target, site)
            box, submit = browser.search_controls(page, kind)
            # 部分按钮在填入查询词之前不可用，点击时由浏览器等待启用。
            if not page.locator(".el-loading-mask.is-fullscreen:visible").count():
                return box, submit
        except browser.NotReady:
            if time.monotonic() >= until:
                raise
        except browser.Halt as exc:
            if str(exc) != "目标控件不是可编辑的查询框":
                raise
        if time.monotonic() >= until:
            raise ReadUnavailable(409, "卖家精灵查询框或按钮不可用，尚未提交查询。请检查会员权限", "controls")
        page.wait_for_timeout(250)


def sprite_lookup(page, kind, query, site, target, check):
    from ivyea_agent.desk.member import browser, mapping

    check()
    page.goto(target, wait_until="domcontentloaded", timeout=20000)
    box, submit = _controls(page, kind, site, target, check)
    before = web_tables.sprite_rows(page, kind, query, site)
    check()
    box.fill(query)
    _sprite_guard(page, target, site)
    if box.input_value().strip() != query:
        raise ReadUnavailable(409, "卖家精灵的查询内容已改变，尚未提交查询", "input")
    pending = deque()
    page.on("response", lambda response: pending.append(response))
    check()
    submit.click()
    submitted = time.monotonic()
    end = submitted + 22
    partial = None
    partial_channel = "page-json"
    previous = None
    stats = {}
    origin = urlsplit(target).netloc
    metric = "est_sales" if kind == "asin" else "monthly_search_volume"
    while time.monotonic() < end:
        page.wait_for_timeout(400)
        check()
        _sprite_guard(page, target, site)
        # 沿用电脑端的同源、查询路径、返回大小与警告检查，不重放请求。
        candidates = []
        while pending:
            rows = browser._result(pending.popleft(), "sellersprite", origin)
            if rows:
                item = mapping.match("sellersprite", kind, query, site, rows)
                # 查竞品首屏已经声明了父体与子体分栏。通用 monthlySales 没有区分，
                # 即使先收到网页响应，也必须等本次查询的子体列渲染并确认周期。
                if item and kind == "asin" and "est_sales" in item and page.locator(
                    "th,[role=columnheader]"
                ).filter(has_text=re.compile(r"子体(?:月)?销量|销量\s*[(（]父[)）]|Child Monthly Sales", re.I)).count():
                    item.pop("est_sales")
                if item:
                    candidates.append(item)
        if candidates:
            if any(item != candidates[0] for item in candidates):
                raise ReadUnavailable(409, "卖家精灵返回多组不同的结果，无法确认本次查询", "ambiguous")
            partial = candidates[0]
            partial_channel = "page-json"
        rows = web_tables.sprite_rows(page, kind, query, site, stats)
        # 同一页的响应常早于表格。优先读取展示列，避免只拿到一项数字或误用未标明口径的销量。
        if partial and partial_channel == "page-json" and metric in partial:
            if kind == "asin" and (stats.get("units") or page.locator("th,[role=columnheader]").filter(
                    has_text=re.compile(r"子体(?:月)?销量|销量\s*[(（]父[)）]|Child Monthly Sales", re.I)).count()):
                partial.pop(metric)
            elif (not rows and not stats.get("rows") and time.monotonic()-submitted > 3 and
                  not page.locator(".el-loading-mask:visible").count()):
                _sprite_guard(page, target, site)
                return partial, partial_channel
        if rows and rows != before and rows == previous and not page.locator(".el-loading-mask:visible").count():
            if len(rows) != 1:
                raise ReadUnavailable(409, "卖家精灵有多条匹配记录，请核对站点和查询条件", "ambiguous")
            item = mapping.match("sellersprite", kind, query, site, rows) or {}
            item.update({k: rows[0][k] for k in sprite_fields.EXTRA[kind] if k in rows[0]})
            if kind == "asin" and "est_sales_min" in rows[0]:
                item["est_sales_min"] = rows[0]["est_sales_min"]
            if metric in item or "est_sales_min" in item or "parent_units_30d" in item:
                _sprite_guard(page, target, site)
                return item, "visible-grid"
            if item and not partial:
                partial = item
                partial_channel = "visible-grid"
        if not rows and not partial and time.monotonic() - submitted > 2:
            empty = page.get_by_text(re.compile(r"^(?:暂无数据|没有搜索结果|未找到相关产品|暂无相关数据|No results found)$", re.I))
            if empty.first.is_visible() and not page.locator(".el-loading-mask:visible").count():
                raise ReadUnavailable(409, "卖家精灵未查到结果，请核对站点和查询条件", "empty")
        previous = rows
    check()
    _sprite_guard(page, target, site)
    if partial:
        logger.info("web lookup source=sellersprite kind=%s result=partial channel=%s", kind, partial_channel)
        return partial, partial_channel
    logger.info("web lookup source=sellersprite kind=%s result=unmatched rows=%s matched_rows=%s units=%s recent=%s identified=%s",
                kind, stats.get("rows", 0), len(previous or []), stats.get("units", False), stats.get("recent", False),
                stats.get("identified", 0))
    if previous and stats.get("units"):
        if not stats["recent"]:
            raise ReadUnavailable(409, "已找到商品，但未能确认卖家精灵的统计周期为最近 30 天。已保留登录", "period")
        raise ReadUnavailable(409, "已找到商品，但没有可核实的子体销量。已保留登录，未采用父体销量或销售额", "units")
    if stats.get("rows") and not previous:
        if kind == "asin" and stats.get("parent"):
            raise ReadUnavailable(409, "卖家精灵在父体栏显示了这个 ASIN。请用具体颜色或规格的子体 ASIN 查销量", "parent")
        field = "子体 ASIN" if kind == "asin" else "完整关键词"
        raise ReadUnavailable(409, f"卖家精灵返回了结果，但没有匹配当前站点和{field}的记录。请核对查询条件", "identity")
    field = "ASIN 和月销量" if kind == "asin" else "完整关键词和月搜索量"
    raise ReadUnavailable(409, f"卖家精灵未返回能核对的{field}。请检查站点、查询条件和会员权限")
