"""User-level actions. All APIs and streams are offline fixtures."""

import json
from decimal import Decimal
from pathlib import Path

from PIL import Image, ImageChops, ImageStat
from playwright.sync_api import expect

from routes import ADS, FEE, GALLERY, PROMO, SETUP, TICKETS
from session import goto, open_page


def require(value, message):
    if not value:
        raise AssertionError(message)


def press(node, touch):
    if touch:
        node.tap()
    else:
        node.click()


def ad_task(page, touch, out):
    choice = page.locator(".ads-proof-tools > .dsx-seg")
    expect(page.locator(".ads-pick")).to_contain_text("reading light", timeout=12000)
    labels = ["关键词", "搜索词明细", "搜索词", "商品投放", "活动"]
    expect(choice.locator("button")).to_have_text(labels)
    require(
        choice.evaluate("""bar => {
      const boxes=[...bar.children].map(b=>b.getBoundingClientRect());
      return boxes.every(r=>Math.abs(r.top-boxes[0].top)<1 && r.left>=-1 && r.right<=innerWidth+1)
        && [...bar.children].every(b=>b.scrollWidth<=b.clientWidth+1)
    }"""),
        "投放类型换行、越界或裁字",
    )
    for label, key in zip(labels[1:] + labels[:1], ["queries", "terms", "targets", "campaign", "keywords"]):
        press(choice.get_by_role("tab", name=label, exact=True), touch)
        page.wait_for_function('key=>window.__lastAdvice?.scope===key+"_7d"', arg=key)
    query = page.get_by_label("筛选优化建议")
    item = page.locator(".ads-pick input")
    press(item, touch)
    query.fill("unlikely_QA_product_123")
    expect(page.locator(".ads-pick")).to_have_count(0)
    query.fill("reading light")
    expect(item).not_to_be_checked()
    press(item, touch)
    press(page.get_by_role("button", name="生成本机工单（1）"), touch)
    page.wait_for_function('window.__task?.status==="pending"')
    press(page.get_by_role("button", name="查看工单", exact=True), touch)
    task = page.locator(".ads-task")
    expect(task).to_contain_text("reading light")
    cancel = task.get_by_role("button", name="取消工单")
    expect(cancel).to_be_disabled()
    task.get_by_placeholder("人工处理结果或取消原因").fill("QA-重复投放")
    press(cancel, touch)
    expect(task).to_contain_text("已取消")
    expect(task).to_contain_text("QA-重复投放")
    require(
        page.evaluate('window.__task?.status==="cancelled" && !window.__storeApis'), "工单状态未闭环或调用了 API 店铺"
    )
    return "五个类型请求范围正确，筛选清空勾选，reading light → pending → 已取消，原因回显"


def switch_source(page, touch, out):
    expect(page.locator(".lxt")).to_contain_text("暂无本机广告工单")
    source = page.locator(".stp-source")
    press(source.get_by_role("tab", name="领星 API"), touch)
    expect(page.locator(".lxt-list-main")).to_have_count(8)
    # ds-craft.css switches to the segmented filter above 760px for five statuses.
    if touch:
        press(page.locator(".lxt-status-filter .dsx-field-select"), touch)
        press(page.locator('.dsx-field-popup [value="rejected"]'), touch)
    else:
        tab = page.locator(".lxt-status-filter").get_by_role("tab", name="已驳回")
        press(tab, touch)
        expect(tab).to_have_attribute("aria-selected", "true")
    expect(page.locator(".lxt-list-main")).to_have_count(3)
    press(source.get_by_role("tab", name="本机账号"), touch)
    expect(page.locator(".lxt")).to_contain_text("暂无本机广告工单")
    reads = page.evaluate("(window.__storeApis||[]).length")
    page.wait_for_timeout(5300)
    require(page.evaluate("(window.__storeApis||[]).length") == reads, "转本机后跨轮询继续访问 API")
    expect(page.locator(".lxt-list-main")).to_have_count(0)
    return "本机空态 → API 8 单 → 拒绝 3 单 → 本机空态，5.3 秒未增加跨来源请求"


def console_cancel(page, touch, out):
    goal = page.locator(".cc-chip-goal")
    press(goal, touch)
    expect(goal).to_have_attribute("aria-pressed", "false")
    expect(page.locator(".wb-toast").last).to_contain_text("只读")
    press(page.locator(".cc-chip-menu.cc-chip-mode"), touch)
    press(page.locator(".pop-row.tone-warn"), touch)
    press(goal, touch)
    expect(goal).to_have_attribute("aria-pressed", "true")
    field = page.locator(".cc-composer textarea")
    press(field, touch)
    if touch:
        page.set_viewport_size({"width": 390, "height": 512})
    query = "请检查库存，列出依据。" + "测试-" * 240
    field.fill(query)
    send = page.locator(".cc-send")
    expect(send).to_be_in_viewport(ratio=0.95)
    press(send, touch)
    page.wait_for_function("window.__lastChatBody?.goal_mode===true")
    body = page.evaluate("window.__lastChatBody")
    require(
        body["message"] == query and body["approval"] == "remote" and body["plan_mode"] is False, "正文或审批参数失真"
    )
    press(page.locator(".cc-stop-secondary"), touch)
    expect(page.locator("body")).to_contain_text("已停止：你中止了这一轮", timeout=20000)
    expect(page.locator(".cc-stop-secondary")).to_have_count(0)
    return "只读不能开目标，逐步审批携带完整长输入和 remote，收到模拟 cancelled 回执并收尾"


def gallery(page, touch, out):
    tiles = page.locator(".itx-tile")
    expect(tiles).to_have_count(144)
    press(tiles.first, touch)
    press(tiles.last, touch)
    press(page.locator(".itx-lang").first, touch)
    if touch:
        press(page.locator(".itx-next"), touch)
    action = page.locator(".itx-go")
    expect(action).to_be_enabled()
    expect(action).to_contain_text("2 张")
    expect(action).to_be_in_viewport(ratio=0.95)
    action.click(trial=True)
    return "滚动选择 144 张中首尾两张，2 张按钮可点击，未生成付费图片"


def keyboard(page, touch, out):
    # 先确认目标路由已挂载，根节点的过渡文案不能代表市场页面可交互。
    expect(page.locator(".market-page")).to_be_visible()
    page.keyboard.press("Control+k")
    search = page.get_by_role("textbox", name="全局搜索")
    expect(search).to_be_focused()
    search.fill("本机数据仓")
    page.keyboard.press("Escape")
    expect(search).to_be_hidden()
    page.keyboard.press("Control+k")
    expect(search).to_be_focused()
    search.fill("本机数据仓")
    expect(page.locator(".dir-cell.cursor .dir-go b")).to_have_text("本机数据仓")
    page.keyboard.press("Enter")
    page.wait_for_function('location.pathname==="/warehouse" && !!document.querySelector(".gw-page")')
    page.go_back()
    page.wait_for_function('location.pathname==="/market"')
    return "Ctrl+K 聚焦，Esc 关闭，Enter 跳到数据仓，浏览器返回市场调研"


def first_run(page, touch, out):
    press(page.get_by_role("button", name="开始配置 →"), touch)
    expect(page.locator("body")).to_contain_text("IvyeaAgent 检测")
    press(page.get_by_role("button", name="下一步 →"), touch)
    expect(page.locator("body")).to_contain_text("全局智能体")
    return "欢迎页 → Agent 检测 → 连接配置，未触发安装"


def visual_candidate(page, out):
    expect(page.locator(".ads-pick")).to_contain_text("reading light", timeout=12000)
    page.evaluate("document.fonts.ready")
    target = page.locator(".ads-proof-tools > .dsx-seg")
    target.scroll_into_view_if_needed()
    page.wait_for_timeout(350)
    name = f"filters-{page.viewport_size['width']}.png"
    file = out / "shots" / name
    target.screenshot(path=str(file), animations="disabled")
    session = page.context.new_cdp_session(page)
    try:
        session.send("DOM.enable")
        session.send("CSS.enable")
        root = session.send("DOM.getDocument")["root"]["nodeId"]
        nodes = session.send(
            "DOM.querySelectorAll", {"nodeId": root, "selector": ".ads-proof-tools > .dsx-seg > button"}
        )["nodeIds"]
        fonts = [session.send("CSS.getPlatformFontsForNode", {"nodeId": node})["fonts"] for node in nodes]
        require(len(fonts) == 5 and all(fonts), "未取得五个标签的实际字体")
    finally:
        session.detach()
    file.with_suffix(".json").write_text(json.dumps(fonts, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return file, fonts


def visual(page, touch, out):
    file, fonts = visual_candidate(page, out)
    base = Path(__file__).parent / "baseline" / file.name
    expected = json.loads(base.with_suffix(".json").read_text(encoding="utf-8"))
    require(fonts == expected, "实际渲染字体或字形数不同，需核查环境与字体加载")
    with Image.open(base) as old, Image.open(file) as current:
        require(
            abs(old.width - current.width) <= 2 and abs(old.height - current.height) <= 2,
            f"投放类型条 {old.size} → {current.size}",
        )
        # Compare coarse lightness cells to reduce dependence on subpixel text rasterization.
        ref, got = [im.convert("L").resize((60, 6), Image.Resampling.BOX) for im in (old, current)]
        error = ImageStat.Stat(ImageChops.difference(ref, got)).rms[0]
        require(error <= 15, f"投放类型条亮度 RMS={error:.2f} > 15")
        return f"{current.size}，亮度 RMS={error:.2f}"


def promotion(page, touch, out):
    # Independent totals for mockGateway.ts, 30 daily rows plus the outlier on the last day.
    card = page.locator(".pr-sales")
    chart = card.locator(".pr-spark button")
    rows = card.locator(".pr-products tbody tr")
    for days in (30, 7):
        if days == 7:
            press(card.get_by_role("tab", name="7 天", exact=True), touch)
        expect(chart).to_have_count(days)
        daily = [Decimal(20 + i * 11 % 85) for i in range(30 - days, 30)]
        daily[-1] += Decimal("212345.67")
        amount = sum(daily)
        gross = Decimal("1234567.89") + 330 * days
        discount = Decimal("-15876.54") - 5 * days
        values = [
            f"{amount:,.2f}",
            f"{gross:,.2f}",
            f"{amount / gross:.1%}",
            f"{discount:,.2f}",
            f"{7821 + 4 * days:,}",
            f"{6510 + 3 * days:,}",
        ]
        for value in values:
            expect(card).to_contain_text(value)
        titles = chart.evaluate_all("buttons => buttons.map(b=>b.title)")
        amounts = [Decimal(t.split(" · ")[1].replace(",", "")) for t in titles]
        require(amounts == daily, "日期柱与逐日原始金额不一致")
        sums = rows.locator('td[data-label="促销销售额"]').all_text_contents()
        require(sum(Decimal(n.replace(",", "")) for n in sums) == amount, "商品明细与促销合计不一致")
    press(chart.last, touch)
    expect(chart.last).to_have_attribute("aria-pressed", "true")
    card.get_by_label("搜索促销商品").fill("B0DEMO0031")
    expect(rows).to_have_count(1)
    expect(rows.first).to_contain_text("212,345.67")
    press(card.get_by_role("button", name="展开品名 B0DEMO0031"), touch)
    expect(card.get_by_role("button", name="收起品名 B0DEMO0031")).to_have_attribute("aria-expanded", "true")
    return "30 天和 7 天六项 KPI、每日图柱金额与商品表合计一致，按日、ASIN 筛选并展开长品名"


def fee_only(page, touch, out):
    expect(page.locator(".pf-store-v")).to_contain_text("-US$12.34", timeout=12000)
    expect(page.locator(".pf-store")).to_have_count(1)
    for label in ("已计入店铺合计", "结算快照已过期", "毛利率 —", "TACoS —"):
        expect(page.locator("body")).to_contain_text(label)
    expect(page.locator(".wref-status")).to_contain_text("0 / 1")
    require(not page.evaluate("Boolean(window.__storeApis)"), "本机快照请求串到 API 账号")
    return "−12.34 USD 仅计入一店，零销售分母为横线，未产生成本以外的商品排名，快照过期和刷新进度可见"


CHECKS = [
    (ADS, ad_task, "关键词至活动五项可用，切换条件不保留旧选择，工单取消需原因且回显"),
    (TICKETS, switch_source, "来源、状态筛选、切回后的请求和待办一致"),
    ("/console?followups=1", console_cancel, "目标模式保留审批，长输入完整，停止后等待回执"),
    (GALLERY, gallery, "144 张图库首尾可选，两张进入下一步"),
    ("/market", keyboard, "全局搜索键盘聚焦、退出、跳转和返回"),
    (SETUP, first_run, "从首启进入连接管理"),
    (ADS, visual, "投放类型控件的字体和字形数一致，宽高变化不超过 2px，灰度 RMS ≤15"),
    (PROMO, promotion, "促销图、表、卡片在不同日期与商品筛选下可复算，长品名可展开"),
    (FEE, fee_only, "慢响应下过期警示和刷新进度可见，负费用正确归店，零分母不显示比率"),
]


def run_journeys(audit, engine, origin):
    with (audit.out / "journeys.jsonl").open("w", encoding="utf-8") as log:
        for i, (path, action, expected) in enumerate(CHECKS, 1):
            for w, h in [(390, 844), (1440, 900)]:
                uid = f"UI-J{i:02}-{w}"
                errors = []
                page = open_page(engine, origin, w, h)
                page.on("pageerror", lambda e: errors.append(str(e)[:140]))
                status, evidence = "PASS", "journeys.jsonl"
                try:
                    goto(page, origin, path)
                    result = action(page, w == 390, audit.out)
                    require(not errors, "浏览器错误 " + str(errors))
                    require(page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), "页面横溢")
                    if action == ad_task:
                        evidence = f"shots/{uid}.png"
                        page.screenshot(path=str(audit.out / evidence))
                except Exception as exc:
                    result = str(exc).splitlines()[0][:180]
                    errors.append(str(exc)[:450])
                    status = "FAIL"
                    try:
                        page.screenshot(path=str(audit.out / "shots" / (uid + ".png")))
                        evidence = f"shots/{uid}.png"
                    except Exception as capture_error:
                        errors.append(str(capture_error)[:120])
                finally:
                    page.close()
                audit.register(uid, path, expected, result, status, evidence)
                log.write(
                    json.dumps({"id": uid, "status": status, "result": result, "errors": errors}, ensure_ascii=False)
                    + "\n"
                )
                log.flush()
