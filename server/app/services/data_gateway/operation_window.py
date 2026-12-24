"""由管理员逐单授权的领星原网页。程序只预填，提交动作来自当前操作人。"""

from __future__ import annotations

import base64
import json
import secrets
import threading
import time
from concurrent.futures import Future, TimeoutError
from queue import Empty, Queue
from urllib.parse import parse_qs, urlsplit

from app.core.errors import ServiceError
from app.services.commerce import assets, ledger
from . import ad_catalog, ad_detail_grid as grid, ads_grid, member, operation_orders as orders
from . import shop_reports, signin, site_browser as web

_active = {}
_lock = threading.Lock()
TTL = 720

permitted = web.operation_path


def prepare(erp, p, check):
    if p["op"] == "listing":
        erp.goto("https://erp.lingxing.com/erp/listing", wait_until="domcontentloaded", timeout=45000)
        erp.get_by_text("MSKU", exact=False).first.wait_for(state="attached", timeout=25000)
        check()
        return erp, "请在销售菜单核对店铺和 SKU，打开刊登或编辑表单。选中输入框后可点右侧资料填入。"
    ad = ads_grid.open_campaigns(erp, check)
    ads_grid.guard(ad, check)
    entry = ad.locator(f'a[href*="{web.TARGET_PATH}"]').first
    entry.wait_for(state="attached", timeout=20000)
    if entry.evaluate("e=>e.origin+e.pathname") != web.ADS_ORIGIN + web.TARGET_PATH:
        raise ServiceError(409, "无法核对投放页面")
    ad.goto(entry.evaluate("e=>e.href"), wait_until="domcontentloaded", timeout=35000)
    ad.locator(grid.ROW).first.wait_for(timeout=30000)
    ads_grid.guard(ad, check, web.TARGET_PATH)
    expected = ad_catalog.store_key(p)
    choices = [t for t in grid.profiles(ad) if t[1] == expected[0] + "-" + expected[1]]
    if len(choices) != 1 or p.get("row", {}).get("profile_id") not in (None, choices[0][0]):
        raise ServiceError(409, "广告店铺与商品不一致，窗口未开放")
    pid, _, label = choices[0]
    scope = p.get("scope", "")
    if p["op"] == "campaign":
        path = web.SP_CREATE
    elif scope.startswith("campaign_"):
        path = web.CAMPAIGN_PATH
    elif scope.startswith("queries_"):
        path = web.SP_SEARCH
    else:
        path = web.TARGET_PATH
    check()
    ad.goto(web.ADS_ORIGIN + path + "?profile_id=" + pid, wait_until="domcontentloaded", timeout=35000)
    if path != web.CAMPAIGN_PATH:
        ad.locator(grid.SHOP).wait_for(timeout=25000)
        if grid.selected(ad) != label:
            raise ServiceError(409, "当前广告账号与工单不一致")
    if urlsplit(ad.url).path != path or not permitted(ad.url, True):
        raise ServiceError(409, "领星未打开预期表单")
    if path == web.SP_CREATE:
        c = p["campaign"]
        if parse_qs(urlsplit(ad.url).query).get("profile_id") != [pid]:
            raise ServiceError(409, "未核对到唯一广告账号")
        ad.get_by_text("手动广告", exact=True).first.click()
        ad.get_by_text("动态竞价-只降低", exact=True).first.click()
        ad.locator("#name").fill(c["name"])
        ad.locator("#dailyBudget").fill(c["budget"])
        if (
            not ad.locator("#manual").is_checked()
            or not ad.locator("#radio_legacyForSales").is_checked()
            or ad.locator("#name").input_value() != c["name"]
            or float(ad.locator("#dailyBudget").input_value() or "-1") != float(c["budget"])
            or grid.selected(ad) != label
        ):
            raise ServiceError(409, "未能确认手动投放、竞价策略或活动名称，未提交")
        return ad, "已填活动名和预算。请核对起止日与投放设置。创建活动后继续添加广告组、商品、投放和否定词。"
    r = p["row"]
    ad.locator(grid.ROW).first.wait_for(timeout=25000)
    if scope.startswith("targets_"):
        ad.locator("#TargetType").select_option("target", force=True)
    if path == web.CAMPAIGN_PATH:
        ad.locator("#CampaignName:visible").fill(r["campaign"])
        _, dates = ads_grid.filters(ad, ads_grid.WINDOWS[scope], check)
    else:
        mode = {"keywords": False, "queries": "queries", "targets": "targets"}[scope.split("_")[0]]
        dates = grid.query(ad, grid.WINDOWS[scope], mode, check, path)
        grid.check_mode(ad, mode)
    check()
    if list(dates) != list(p["period"]):
        raise ServiceError(409, "领星日期与工单不一致，请更新原报表")
    if path == web.CAMPAIGN_PATH:
        row = ad.locator(
            f'.dataTables_scrollBody #contentTable tbody tr:visible[data-campaign_id="{r["campaign_id"]}"]'
        )
    else:
        row = None
        seen = set()
        while True:
            ads_grid.guard(ad, check, path)
            grid.check_mode(ad, mode)
            if grid.selected(ad) != label or ads_grid.period(ad) != dates:
                raise ServiceError(409, "投放店铺或日期发生变化")
            # 使用采集时同一张原表，不依赖模糊搜索命中或固定列副本。
            for _ in range(16):
                snapshot = ad.evaluate(grid.READ, mode)
                if snapshot and snapshot["number"] not in seen:
                    break
                ad.wait_for_timeout(350)
            else:
                raise ServiceError(409, "未能核对投放表格或页码")
            seen.add(snapshot["number"])
            found = []
            for raw in snapshot["rows"]:
                if (
                    raw.get("id") != r["id"]
                    or raw.get("group_id") != r["group_id"]
                    or raw.get("活动编号") != r["campaign_id"]
                ):
                    continue
                x = grid.normalize(raw, choices[0], mode)
                if all(x.get(k) == r.get(k) for k in ("word", "match", "state", "target")):
                    found.append(raw["row_index"])
            if len(found) == 1:
                key = "target_id" if mode == "queries" else "id"
                row = ad.locator(
                    f'.dataTables_scrollBody #contentTable tbody tr:nth-child({found[0] + 1})[data-{key}="{r["id"]}"][data-group_id="{r["group_id"]}"][data-campaign_id="{r["campaign_id"]}"]'
                )
                break
            nxt = ad.locator(".dataTables_paginate li.next:not(.disabled) a:visible")
            if found or nxt.count() != 1:
                raise ServiceError(409, "未能核对词、投放编号、匹配或状态，请先刷新")
            ads_grid.wait_for_redraw(ad, nxt.click)
    if row.count() != 1:
        raise ServiceError(409, "未定位到唯一原投放，请核对广告组、日期和状态后重试")
    if path == web.CAMPAIGN_PATH:
        shop = row.evaluate("""tr=>{
            const columns = Array.from(tr.closest('table').tHead.rows[0].cells,h=>h.innerText.trim());
            return tr.cells[columns.indexOf('店铺')]?.querySelector('span.m-r-5')?.innerText.trim();
        }""")
        if shop != choices[0][1]:
            raise ServiceError(409, "活动店铺不符，操作已取消")
    row.scroll_into_view_if_needed()
    row.evaluate("e=>e.style.outline='3px solid Highlight'")
    plan = p["plan"]
    if plan:
        field = row.locator(
            ".bid-panel input.price:visible"
            if path == web.CAMPAIGN_PATH
            else 'input.price[data-val_key="bid"]:visible'
        )
        if (
            field.count() != 1
            or float(field.get_attribute("data-val") or "-1") != plan["before"]
            or float(field.input_value()) != plan["before"]
        ):
            raise ServiceError(409, "原竞价或预算已变化，未提交")
        # 站点可能失焦即保存。只选中原值，填入与提交均由管理员操作。
        field.select_text()
    return ad, "已定位投放。请核对高亮行、匹配方式和原值，再选择右侧操作资料。部分字段可能失焦即保存。"


class Window:
    def __init__(self, order, origin, grant, claim):
        self.order, self.origin, self.grant, self.claim = order, origin, grant, claim
        self.key = secrets.token_urlsafe(24)
        self.inbox = Queue(maxsize=2)
        self.busy = threading.Lock()
        self.closed = threading.Event()
        self.until = time.monotonic() + TTL
        self.shown = False
        self.file = None
        self.seq = 0

    def guard(self):
        if time.monotonic() >= self.until or self.closed.is_set():
            raise ServiceError(409, "操作窗口已关闭")
        shop_reports.check_grant(self.grant["rev"])

    def screen(self, page, ads, p, cmd):
        from ivyea_agent.desk.member import browser

        def guard():
            self.guard()
            if (
                page.is_closed()
                or not permitted(page.url, ads)
                or web.ads_path(page.url) in ("/erp/login", "/home")
                or page.locator('input[type=password]:visible,iframe[src*="captcha" i]:visible').count()
                or page.get_by_text(browser.WARN).filter(visible=True).count()
            ):
                raise ServiceError(409, "页面已离开操作范围或出现安全验证，请在领星核实后再处理")

        guard()
        for action, value in signin._events(cmd.get("events", [])):
            guard()
            if action == "scroll":
                page.mouse.wheel(0, value)
            elif action == "text":
                page.keyboard.insert_text(value)
            elif action == "key":
                page.keyboard.press(value)
            elif action == "click":
                page.mouse.click(*value)
            else:
                page.mouse.move(*value)
                if action == "down":
                    page.mouse.down()
                elif action == "up":
                    page.mouse.up()
        if cmd.get("insert") is not None:
            text = cmd["insert"]
            if not isinstance(text, str) or len(text) > 48000:
                raise ServiceError(422, "请分批填入")
            guard()
            if (
                page.locator(
                    "input:focus:not([type=password]),textarea:focus,[contenteditable=true]:focus"
                ).count()
                == 1
            ):
                page.keyboard.insert_text(text)
            else:
                return {"warning": "请先在领星网页选中输入框"}
        if cmd.get("image") is not None:
            i = cmd["image"]
            if type(i) != int or i < 0 or i >= len(p.get("images", [])) or not self.file:
                return {"warning": "请先在领星点击选择图片，再选择本工单的成图"}
            data, mime = assets.load(p["images"][i], public=False)
            guard()
            self.file.set_files(
                {"name": f"image-{i + 1}." + mime.split("/")[-1], "mimeType": mime, "buffer": data}
            )
            self.file = None
        guard()
        img = page.screenshot(type="jpeg", quality=78, timeout=6000)
        guard()
        return {
            "image": base64.b64encode(img).decode("ascii"),
            "domain": urlsplit(page.url).hostname,
            "upload": bool(self.file),
        }

    def run(self):
        pending = None
        error = ""
        try:

            def read(saved, check):
                nonlocal pending
                p = self.order["payload"]
                ads = p["op"] != "listing"

                def live():
                    check()
                    self.guard()

                with web.window(
                    orders.LX, storage=json.loads(saved)["storage"], campaign=ads, operator=True
                ) as erp:
                    live()
                    page, hint = prepare(erp, p, live)

                    def bind(tab):
                        tab.set_viewport_size({"width": 1160, "height": 710})
                        tab.on("filechooser", lambda f: setattr(self, "file", f))

                    bind(page)
                    while not self.closed.is_set():
                        live()
                        try:
                            cmd, pending = self.inbox.get(timeout=3)
                        except Empty:
                            continue
                        if cmd.get("action") == "close":
                            break
                        if not ads:
                            pages = [tab for tab in erp.context.pages if permitted(tab.url, False)]
                            if pages and pages[-1] != page:
                                page = pages[-1]
                                bind(page)
                                self.file = None
                        result = self.screen(page, ads, p, cmd)
                        live()
                        self.shown = True
                        pending.set_result({**result, "hint": hint, "key": self.key, "seq": self.seq})
                        pending = None
                return True, saved

            member._local(orders.LX, self.grant, self.claim, read, member.AD_DETAIL_TIMEOUT)
        except Exception as exc:
            error = exc.detail if isinstance(exc, ServiceError) else "未能核对领星表单，请在领星查看实际状态"
        finally:
            self.closed.set()
            with _lock:
                _active.pop(self.key, None)
            member._end(orders.LX, self.grant, self.claim, error, revoke=False)
            status = "uncertain" if self.shown else "blocked"
            note = error or ("操作窗口已关闭，请确认领星实际结果" if self.shown else "未打开操作窗口")
            order = ledger.finish(self.order, status, {"note": note})
            while True:
                if pending and not pending.done():
                    pending.set_result({"closed": True, "order": orders.public(order), "warning": note})
                try:
                    _, pending = self.inbox.get_nowait()
                except Empty:
                    break

    def request(self, cmd):
        if not self.busy.acquire(False):
            raise ServiceError(409, "窗口正在处理上一次操作")
        try:
            if self.closed.is_set() or cmd.get("seq") != self.seq:
                raise ServiceError(409, "窗口已关闭或画面已变化，操作未重放")
            self.seq += 1
            f = Future()
            self.inbox.put_nowait((cmd, f))
            return f.result(timeout=255 if self.seq == 1 else 22)
        except TimeoutError:
            self.closed.set()
            raise ServiceError(504, "网页未响应，已停止操作。请先在工单核实结果")
        finally:
            self.busy.release()


def command(oid, actor, origin, body):
    signin.native_window(origin)
    if not isinstance(body, dict) or not actor:
        raise ServiceError(403, "请由工作台管理员操作")
    if body.get("action") == "open":
        rev = body.get("revision")
        grant = shop_reports.check_grant(rev)
        order = ledger.get(oid, orders.KIND, rev)
        if grant["node"] != member.BUILTIN or body.get("authorize") is not True or order["actor"] != actor:
            raise ServiceError(403, "本次领星网页操作需要本人单独授权")
        orders.verify(order["payload"])
        if body.get("confirmation") != order["payload"]["confirm_text"] or order["status"] != "preview":
            raise ServiceError(409, "工单已失效或确认文字不符，请核对最新工单")
        claim = member._reserve(orders.LX, grant, time.time())
        try:
            order = ledger.claim(oid, orders.KIND, rev, actor, body.get("confirmation"), guard=orders.check_name)
        except Exception:
            member._end(orders.LX, grant, claim, "工单未获确认", revoke=False)
            raise
        win = Window(order, origin, grant, claim)
        with _lock:
            _active[win.key] = win
        threading.Thread(target=win.run, name="lingxing-review", daemon=True).start()
        return win.request({"seq": 0})
    key = body.get("key")
    with _lock:
        win = _active.get(key) if isinstance(key, str) else None
    if (
        not win
        or win.order["id"] != oid
        or win.order["actor"] != actor
        or win.origin != origin
        or body.get("action") not in ("view", "close")
    ):
        raise ServiceError(409, "请返回原操作窗口或查看工单")
    return win.request(body)
