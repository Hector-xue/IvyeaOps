"""数字员工工作流验收。先启动项目的 vite.harness.config.ts --port 5217，只连本机假后端。"""
import base64
import json
import shutil
import subprocess
import time
import urllib.request

import pytest

wsclient = pytest.importorskip("websocket")
ROOT = "http://127.0.0.1:5217"


class Page:
    def __init__(self, socket, folder):
        self.ws, self.folder = socket, folder
        self.errors = []
        self.i = 0
        for method in ("Runtime.enable", "Page.enable", "Log.enable"):
            self.call(method)

    def call(self, method, **params):
        self.i += 1
        self.ws.send(json.dumps({"id":self.i, "method":method, "params":params}))
        while True:
            reply = json.loads(self.ws.recv())
            if reply.get("id") == self.i:
                assert "error" not in reply, reply
                return reply["result"]
            if reply.get("method") == "Runtime.exceptionThrown":
                self.errors.append(str(reply["params"]["exceptionDetails"].get("exception", {}).get("description"))[:450])
            if reply.get("method") == "Log.entryAdded":
                log = reply["params"]["entry"]
                if log["level"] == "error":
                    self.errors.append([log.get("url", "")[:140], log["text"][:200]])

    def js(self, expr):
        r = self.call("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True)
        assert "exceptionDetails" not in r, r
        return r["result"].get("value")

    def wait(self, expr, timeout=15):
        until = time.monotonic() + timeout
        while time.monotonic() < until:
            if self.js("Boolean(" + expr + ")"):
                return
            time.sleep(.15)
        pytest.fail(f"未出现 {expr} {self.errors[:5]} {self.js('location.href')} {self.js('document.body.innerText.slice(0,200)')}")

    def goto(self, route, width, more="", *, theme="ivy-light", height=910):
        self.errors.clear()
        self.call("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=1,
                  mobile=width < 800, screenWidth=width, screenHeight=height)
        self.call("Page.navigate", url=ROOT + "/?r=" + route + "&t=" + theme + more)
        self.wait("location.pathname !== '/' && document.querySelector('#root')?.children.length", 30)

    def click(self, sel):
        self.wait(f"document.querySelector('{sel}')")
        self.js(f"document.querySelector('{sel}').click()")

    def capture(self, name, sel):
        self.wait(f"document.querySelector('{sel}')")
        self.js(f"document.querySelector('{sel}').scrollIntoView({{block:'start',behavior:'instant'}})")
        time.sleep(.45)
        file = self.folder / (name + ".png")
        file.write_bytes(base64.b64decode(self.call("Page.captureScreenshot", format="png")["data"]))
        sizes = self.js(f"""(()=>{{const root=document.querySelector('{sel}');
          const box=root.getBoundingClientRect();
          return {{width:innerWidth, x:box.x, y:box.y, right:box.right, page:document.documentElement.scrollWidth,
            overflow:[...root.querySelectorAll('button,select,div,pre,code,label')].filter(el=>el.clientWidth>0&&
             el.scrollWidth>el.clientWidth+2&&getComputedStyle(el).overflowX!=='auto').map(el=>el.tagName+'.'+el.className)}}
        }})()""")
        print(file, sizes)
        assert sizes["page"] <= sizes["width"] + 1
        assert sizes["x"] >= -1 and sizes["right"] <= sizes["width"] + 1
        assert sizes["y"] < 800
        assert not sizes["overflow"], sizes["overflow"]


@pytest.fixture(scope="module")
def capture_dir(tmp_path_factory):
    if not shutil.which("google-chrome"):
        pytest.skip("需要本机 Chrome")
    try:
        with urllib.request.urlopen(ROOT, timeout=2) as r:
            assert "Ivyea · 验证台" in r.read().decode()
    except OSError:
        pytest.skip("先启动本机验证台")
    return tmp_path_factory.mktemp("employee")


@pytest.fixture
def page(capture_dir, tmp_path):
    # 每个场景使用全新的浏览器。避免跨用例保留登录、工作单和 Vite 的模块连接。
    profile = tmp_path / "profile"
    proc = subprocess.Popen(["google-chrome", "--headless", "--disable-gpu", "--no-sandbox",
                             "--disable-background-networking", "--remote-debugging-port=0", "--hide-scrollbars",
                             "--user-data-dir=" + str(profile), "about:blank"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        file = profile / "DevToolsActivePort"
        for _ in range(100):
            if file.exists() and len(file.read_text().splitlines()) >= 2:
                break
            time.sleep(.1)
        port = int(file.read_text().splitlines()[0])
        tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=5))
        tab = next(t for t in tabs if t["type"] == "page")
        ws = wsclient.create_connection(tab["webSocketDebuggerUrl"], timeout=35, suppress_origin=True)
        try:
            yield Page(ws, capture_dir)
        finally:
            ws.close()
    finally:
        proc.terminate()
        proc.wait(timeout=10)


@pytest.mark.parametrize("width", [390, 1440, 320])
def test_desk(page, width):
    page.goto("/hub-settings", width)
    page.click("#desk .hsf-hd")
    page.click(".dnx-link")
    page.wait("document.querySelector('.dnx-play li')")
    page.js("""const select=document.querySelectorAll('.dnx-fields select')[1];select.value='desk.goal';
             select.dispatchEvent(new Event('change',{bubbles:true}))""")
    page.wait("document.querySelector('.dnx-box > input')")
    page.capture("desk-" + str(width), ".dnx-panel")
    assert page.js("document.querySelector('.dnx-box .primary').disabled")
    page.click(".dnx-confirm button")
    page.wait("!document.querySelector('.dnx-confirm')")
    assert page.js("document.querySelector('.dnx-item').innerText.includes('已停止')")


def test_first_pair(page):
    page.goto("/hub-settings", 390, "&noDesk=1")
    page.click("#desk .hsf-hd")
    page.capture("pair", ".dnx-play")
    assert page.js("document.querySelector('.dnx-play').innerText.includes('ivyea node pair')")


def enter(page, selector, value):
    page.wait(f"document.querySelector('{selector}')")
    if page.js(f"document.querySelector('{selector}').matches('button[role=combobox]')"):
        page.js(f"document.querySelector('{selector}').scrollIntoView({{block:'center',behavior:'instant'}})")
        page.click(selector)
        page.click(f'.dsx-field-popup [role=option][value="{value}"]')
        page.wait(f"document.querySelector('{selector}').value==={json.dumps(value)} && !document.querySelector('.dsx-field-popup')")
        return
    page.js(f"""(()=>{{let el=document.querySelector('{selector}');let desc=Object.getOwnPropertyDescriptor(
      Object.getPrototypeOf(el),'value');desc.set.call(el,{json.dumps(value)});
      el.dispatchEvent(new Event(el.tagName==='SELECT'?'change':'input',{{bubbles:true}}))}})()""")


@pytest.mark.parametrize("width,channel", [(390, "desk"), (1440, "sp"), (320, "sp")])
def test_publish(page, width, channel):
    page.goto("/listing", width, "&channel=" + channel)
    page.click(".lsx-step:last-child")
    page.wait("document.querySelector('.cmx-sku')")
    page.capture("publish-" + str(width), ".cmx-listing")
    assert page.js("""[...document.querySelectorAll('.cmx .dsx-field-select')].every(e=>{
        const s=getComputedStyle(e);return e.clientHeight-parseFloat(s.paddingTop)-parseFloat(s.paddingBottom)
        >=parseFloat(s.fontSize)*1.2})""")
    if width < 600:
        assert page.js("document.querySelector('.cmx').clientWidth >= innerWidth-44")
    enter(page, ".cmx-sku", "W-18")
    enter(page, ".cmx-publish-intent", "edit")
    page.click(".cmx-box .cmx-checkbox input")
    page.click(".cmx-reviewed")
    page.click(".cmx-preview")
    page.wait("document.querySelector('.cmx-approve')")
    page.capture("review-" + str(width), ".cmx-review")
    assert page.js("document.querySelector('.cmx-submit').disabled")
    enter(page, ".cmx-confirm", "W-18")
    page.wait("!document.querySelector('.cmx-submit').disabled")
    page.click(".cmx-submit")
    if channel == "desk":
        page.wait("document.querySelector('.cmx-review a')")
    else:
        page.click(".cmx-refresh")
        page.wait("document.querySelector('.cmx-review').innerText.includes('BUYABLE')")
    assert not page.errors, page.errors[:3]


@pytest.mark.parametrize("width", [390, 1440, 320])
def test_ads(page, width):
    page.goto("/store", width, "&tab=ads&seg=launch&sid=7")
    page.wait("document.querySelector('.cmx-ad-sku')")
    page.capture("launch-" + str(width), ".cmx-launch")
    for key, value in (("sku","W-18"), ("brand","West"), ("price","24.99"), ("daily","50"),
                       ("target_acos_pct","25"), ("conversion_pct","10"), ("terms","travel bag\nportable case")):
        enter(page, ".cmx-ad-"+key, value)
    page.click(".cmx-ad-plan")
    page.wait("document.querySelectorAll('.cmx-campaign').length === 4")
    page.click(".cmx-campaign:nth-child(2)")
    page.capture("ads-review-"+str(width), ".cmx-plan")
    assert page.js("document.querySelector('.cmx-review').innerText.includes('travel bag')")
    assert page.js("document.querySelector('.cmx-submit').disabled")
    enter(page, ".cmx-confirm", "W-18")
    page.click(".cmx-submit")
    page.wait("document.querySelector('.cmx-review').innerText.includes('已创建并暂停')")
    page.click(".cmx-to-rules")
    page.wait("document.querySelectorAll('.cmx-grade .cmx-rule').length===4")
    page.capture("rules-"+str(width), ".cmx-grade")
    page.capture("week-"+str(width), ".cmx-week")
    assert page.js("document.querySelector('.cmx-grade .cmx-submit').disabled")
    page.click(".cmx-rule input")
    assert not page.js("document.querySelector('.cmx-grade .cmx-submit').disabled")
    assert not page.errors, page.errors


@pytest.mark.parametrize("width", [390, 1440, 320])
def test_gateway(page, width):
    page.goto("/hub-settings", width)
    page.wait("document.querySelector('#market-gateway .hsf-hd')")
    assert page.js("document.querySelector('#market-gateway').dataset.nav==='本机数据仓'")
    page.capture("entry-"+str(width), "#market-gateway")
    page.click("#market-gateway .hsf-hd")
    enter(page, ".gw-input", "B0TESTA123")
    assert page.js("document.querySelector('.gw-source').value==='stored' && !document.querySelector('.gw-fetch')")
    page.click(".gw-search")
    page.wait("document.querySelector('.gw-result')?.innerText.includes('1234')")
    assert page.js("window.__gateway.cache_only && window.__gateway.source==='stored'")
    page.capture("gateway-"+str(width), ".gw-panel")
    page.click(".gw-tab-help")
    page.click(".gw-try")
    page.click(".gw-try")
    assert page.js("document.querySelector('.gw-example').innerText.includes('累计 1 次') && window.__gatewayCalls.length===1")
    page.capture("how-"+str(width), ".gw-example")
    page.click(".gw-tab-connect")
    page.click(".gw-manage summary")
    page.click(".gw-paired summary")
    enter(page, ".gw-node", "n1")
    page.capture("grant-"+str(width), ".gw-panel")
    assert page.js("document.querySelector('.gw-grant').disabled")
    page.click(".gw-demand")
    page.click(".gw-consent")
    page.click(".gw-grant")
    page.wait("document.querySelector('.gw-source')?.value==='web:sellersprite'")
    enter(page, ".gw-site", "CA")
    page.wait("document.querySelector('.gw-hint')?.innerText.includes('未登记')")
    assert not page.js("document.querySelector('.gw-search').disabled")
    enter(page, ".gw-site", "US")
    page.click(".gw-fetch")
    page.wait("document.querySelector('.gw-result')?.innerText.includes('已查询并入库')")
    assert page.js("window.__gateway.manual && !window.__gateway.cache_only && window.__gateway.source==='web:sellersprite'")
    page.capture("fresh-"+str(width), ".gw-panel")
    page.click(".gw-fetch")
    page.wait("document.querySelector('.gw-result')?.innerText.includes('已复用')")
    page.capture("reuse-"+str(width), ".gw-panel")
    page.click(".gw-tab-records")
    page.wait("document.querySelector('.dwh-stats')?.innerText.includes('折合 Sorftime')")
    page.capture("records-"+str(width), ".gw-panel")
    page.click(".gw-record button")
    page.wait("document.querySelector('.gw-result')?.innerText.includes('已复用')")
    assert page.js("window.__gateway.cache_only && !window.__gateway.manual")
    page.click(".gw-tab-connect")
    page.click(".gw-manage summary")
    assert not page.js("document.querySelector('.gw-manage').innerText.includes('工作台每日上限')")
    page.click(".gw-disable")
    page.click(".confirm-card .confirm-foot button:first-child")
    assert page.js("!!document.querySelector('.gw-disable')")
    page.click(".gw-disable")
    page.click(".confirm-card .confirm-ok-danger")
    page.wait("!document.querySelector('.gw-disable')")
    page.click(".gw-tab-query")
    enter(page, ".gw-cap", "search_volume")
    enter(page, ".gw-input", "travel bag")
    page.click(".gw-search")
    page.wait("document.querySelector('.gw-result')?.innerText.includes('7654')")
    assert page.js("window.__gateway.cache_only && window.__gateway.keyword==='travel bag'")
    assert not page.errors, page.errors


@pytest.mark.parametrize("width", [390, 1440, 320])
def test_gateway_lingxing(page, width):
    page.goto("/hub-settings%23market-gateway",width)
    page.wait("document.querySelector('.gw-panel')")
    enter(page,".gw-cap","lingxing_item")
    page.click(".gw-go-setup")
    page.wait("document.querySelector('.gw-account')?.dataset.account==='web:lingxing'")
    assert not page.js("document.querySelector('.gw-account').querySelector('.gw-demand')!==null")
    page.click(".gw-bridge-tab")
    enter(page,".gw-endpoint","https://api.example.com/v1/item")
    assert page.js("document.querySelector('.gw-bind').disabled")
    page.click(".gw-bridge summary")
    page.capture("bridge-"+str(width),".gw-panel")
    enter(page,".gw-token","demo-test")
    page.click(".gw-bind")
    page.wait("document.querySelector('.gw-source')?.value==='rest:lingxing'")
    enter(page,".gw-input","B0TESTA123")
    assert page.js("document.querySelector('.gw-fetch').disabled")
    enter(page,".gw-shop","Demo-US")
    page.click(".gw-fetch")
    page.wait("document.querySelector('.gw-result')?.innerText.includes('BAG-01')")
    assert page.js("window.__gateway.manual && window.__gateway.shop==='Demo-US' && window.__gateway.source==='rest:lingxing'")
    assert page.js("[...document.querySelectorAll('.gw-result dd')].some(x=>x.innerText==='0')")
    page.capture("shop-"+str(width),".gw-panel")
    assert not page.errors,page.errors


@pytest.mark.parametrize("path", ["market","playbook"])
def test_gateway_report(page,path):
    page.goto("/"+path,1440,"&gw=on")
    page.click(".mkx-src .dsx-picker")
    market = "[...document.querySelectorAll('.dsx-menu-item')].find(el=>el.innerText.includes('卖家精灵网页'))"
    page.wait(market)
    page.js(market + ".click()")
    enter(page,".mkx-q input","travel bag")
    if path=="playbook":
        enter(page,".mkx-num input","24.99")
    assert page.js("!window.__gateway")
    page.click(".mkx-row .primary")
    page.wait("window.__reportRequest?.data_source==='web:sellersprite'")
    assert page.js("window.__gatewayCalls.length===1 && window.__gateway.workbench && window.__gateway.keyword==='travel bag' && !window.__reportRequest.cross_sources.length")
    assert not page.errors,page.errors


@pytest.mark.parametrize("width", [390, 1440, 320])
def test_console_handoff(page, width):
    page.goto("/console",width)
    page.wait("document.querySelector('.cc-bot-toggle')")
    assert page.js("document.querySelector('.cc-chip-goal').getAttribute('aria-pressed')==='false'")
    enter(page, ".cc-composer textarea","先调研美国站背包，然后做三张表格")
    page.click(".cc-bot-toggle")
    page.wait("document.querySelector('.cc-bot-info')")
    assert page.js("document.querySelector('.cc-composer textarea').value.startsWith('/bot ')")
    page.click(".cc-bot-info button")
    page.wait("!document.querySelector('.cc-bot-info')")
    page.capture("handoff-"+str(width),".cc-composer")
    assert page.js("document.querySelector('.cc-chip-goal').getAttribute('aria-pressed')==='false'")
    enter(page, ".cc-composer textarea","/bot 先调研美国站背包，然后做三张表格")
    page.capture("bot-command-"+str(width),".cc-composer")
    assert page.js("!window.__mission")
    page.click(".cc-composer .cc-send")
    page.wait("location.pathname.startsWith('/bots/m')")
    assert page.js("window.__mission.goal==='先调研美国站背包，然后做三张表格' && window.__mission.auto_start && window.__mission.from_console")
    assert page.js("window.__mission.reasoning_effort==='adaptive'")
    assert not page.errors, page.errors


@pytest.mark.parametrize("width",[390,1440])
def test_console_model_and_effort(page, width):
    page.goto("/console", width, "&ga=codex&slowModel=1", theme="zhumo-light")
    page.wait("document.querySelector('button.cc-effort')")
    page.capture("effort-"+str(width), ".cc-composer")
    for selector, text in [(".cc-chip-model", "demo-fixed"), (".cc-chip-model", "demo-fast"), (".cc-effort", "中 · medium")]:
        page.click(selector)
        rows = "[...document.querySelectorAll('.pop-row')].filter(b=>b.offsetWidth && b.innerText.includes('" + text + "'))"
        page.wait(rows + ".length===1")
        if selector == ".cc-effort":
            assert not page.js("[...document.querySelectorAll('.pop-row')].some(b=>b.innerText.includes('high'))")
        page.js(rows + "[0].click()")
        if text == "demo-fixed":
            page.wait("document.querySelector('.cc-effort.is-fixed') && !document.querySelector('button.cc-effort')")
    enter(page, ".cc-composer textarea", "翻译这段文字")
    page.click(".cc-composer .cc-send")
    page.wait("window.__lastChatBody?.reasoning_effort==='medium' && window.__lastChatBody?.model==='demo-fast'")
    page.wait("document.querySelector('.cc-turn-tuning')?.innerText.includes('medium')")
    assert not page.errors, page.errors


def test_bot_logo_and_manual_effort(page):
    page.goto("/bots", 1280, "&tab=team", theme="zhumo-light")
    page.wait("document.querySelector('.bw-mark img[src*=hermes]')?.naturalWidth > 0")
    page.js("[...document.querySelectorAll('.dsx-tab')].find(b=>b.innerText.includes('工作单')).click()")
    page.wait("document.querySelector('.bx-composer-foot .cc-effort')?.innerText.includes('自动')")
    page.click(".bx-composer-foot .cc-effort")
    page.wait("document.querySelector('.pop-row')")
    page.js("[...document.querySelectorAll('.pop-row')].find(b=>b.innerText.includes('高 · high')).click()")
    enter(page, ".bx-composer textarea", "排查数据变化的原因")
    page.click(".bmc-mode-work")
    page.click(".bx-composer-foot .bmg-direct")
    page.wait("window.__mission?.reasoning_effort==='high'")
    page.wait("document.querySelectorAll('.bw-turns .bw-turn').length >= 3 || document.body.innerText.includes('找浪费的词')")
    page.js("[...document.querySelectorAll('.dsx-tab')].find(b=>b.innerText.includes('白板')).click()")
    page.wait("document.querySelectorAll('.bx-tile').length>=3")
    page.js("[...document.querySelectorAll('.bx-tile')].find(b=>b.innerText.includes('拉上周广告')).click()")
    page.wait("document.querySelector('.bx-edit')")
    assert not page.js("!!document.querySelector('.bx-edit .cc-effort')")
    page.js("[...document.querySelectorAll('.bx-tile')].find(b=>b.innerText.includes('找浪费')).click()")
    page.wait("document.querySelector('.bx-facts')?.innerText.includes('推理 · 高')")
    page.click(".bx-edit .cc-effort")
    page.wait("document.querySelector('.pop-row')")
    page.js("[...document.querySelectorAll('.pop-row')].find(b=>b.innerText.includes('中 · medium')).click()")
    page.click(".bx-edit-acts button:first-child")
    page.wait("document.querySelector('.bx-facts')?.innerText.includes('推理 · 中')")
    assert not page.errors, page.errors


@pytest.mark.parametrize("width",[390,1440])
def test_console_suggest(page,width):
    page.goto("/console",width,"&session=multi")
    page.wait("document.querySelector('.cce-tobots.is-suggested')")
    page.capture("bot-suggest-"+str(width), ".cce-tobots")
    assert page.js("!window.__mission && location.pathname==='/console'")
    page.click(".cce-tobots button")
    page.click(".bw-pd-acts .primary")
    page.wait("location.pathname.startsWith('/bots/m')")
    assert page.js("window.__mission.from_session==='multi' && window.__mission.attachments[0].text.includes('规格和文案')")
    assert not page.errors, page.errors


@pytest.mark.parametrize("width", [390, 1440, 320])
def test_new_product_employee(page, width):
    page.goto("/bots", width, "&tab=employees")
    page.click(".bw-staff-check")
    page.click(".bw-staff-launch")
    page.wait("document.querySelector('.bw-staff')?.innerText.includes('2 个市场')")
    assert page.js("!!document.querySelector('.bw-staff-query') && !window.__launch")
    page.click(".bw-up-modes button:last-child")
    page.click(".bw-staff-report")
    page.wait("document.querySelector('.bw-up-preview')?.innerText.includes('29.99')")
    page.capture("team-" + str(width), ".bw-staff")
    page.click(".bw-staff-create")
    page.wait("document.querySelector('.bw-staff-choice')")
    assert page.js("window.__launch.report_id==='abc123de4567' && !window.__launch.confirmed && !window.__launch.query")
    page.capture("spec-" + str(width), ".bw-staff-flow")
    assert page.js("document.querySelector('.bw-staff-sign').disabled")
    page.click(".bw-staff-confirm")
    enter(page, ".bw-staff-choice", "容量 7 L")
    assert page.js("document.querySelector('.bw-staff-sign').disabled")
    page.click(".bw-staff-confirm")
    page.click(".bw-staff-sign")
    page.wait("document.querySelector('.bw-staff-supply')")
    page.click(".bw-staff-pause")
    page.wait("!document.querySelector('.bw-staff-supply')")
    page.wait("!document.querySelector('.bw-staff-pause').disabled")
    page.click(".bw-staff-pause")
    page.wait("document.querySelector('.bw-staff-supply')")
    page.wait("!document.querySelector('.bw-staff-now fieldset').disabled")
    page.click(".bw-staff-project")
    page.click(".bw-staff-back")
    page.wait("document.querySelector('.bw-staff-supply')")
    enter(page, ".bw-staff-mode", "existing")
    page.click(".bw-staff-confirm")
    page.click(".bw-staff-supply")
    page.click(".bw-staff-publish")
    page.wait("document.querySelector('.cmx-listing')")
    page.click(".bw-staff-back")
    page.click(".bw-staff-refresh")
    page.click(".bw-staff-ad")
    page.wait("document.querySelector('.cmx-ad-sku')?.value==='CASE-8L'")
    assert page.js("""document.querySelector('.cmx-ad-sid').disabled &&
        document.querySelector('.cmx-ad-sku').readOnly && document.querySelector('.cmx-ad-brand').readOnly &&
        document.querySelector('.cmx-ad-price').readOnly && document.querySelector('.cmx-ad-price').value==='29.99'""")
    for key, value in (("daily", "30"), ("target_acos_pct", "25"), ("conversion_pct", "10"), ("terms", "travel case")):
        enter(page, ".cmx-ad-"+key, value)
    page.click(".cmx-ad-plan")
    page.click(".cmx-campaign")
    assert not page.js("document.querySelector('.cmx-ad-daily').readOnly")
    enter(page, ".cmx-confirm", "CASE-8L")
    page.click(".cmx-submit")
    page.wait("document.querySelector('.cmx-ad-daily').readOnly")
    page.click(".bw-staff-back")
    page.click(".bw-staff-ad")
    page.wait("document.querySelector('.cmx-ad-daily')?.readOnly")
    assert page.js("""document.querySelector('.cmx-ad-daily').value==='30' &&
        document.querySelector('.cmx-ad-terms').value==='travel case' &&
        document.querySelector('.cmx-ad-terms').readOnly""")
    page.click(".cmx-ad-plan")
    page.wait("document.querySelector('.cmx-campaign')?.innerText.includes('已创建并暂停')")
    page.click(".cmx-campaign")
    page.wait("document.querySelector('.cmx-review')")
    assert not page.js("document.querySelector('.cmx-submit')")
    page.click(".cmx-campaign:nth-child(2)")
    page.wait("document.querySelector('.cmx-submit')?.disabled")
    page.click(".bw-staff-back")
    page.click(".bw-staff-refresh")
    page.wait("document.querySelector('.bw-staff-propose')")
    page.capture("activate-" + str(width), ".bw-staff-flow")
    assert page.js("document.querySelector('.bw-staff-propose').disabled")
    enter(page, ".bw-staff-sku", "CASE-8L")
    page.click(".bw-staff-propose")
    page.wait("!document.querySelector('.bw-staff-propose')")
    page.wait("document.querySelectorAll('.bw-staff-ticket').length===4")
    assert page.js("""[...document.querySelectorAll('.bw-staff-ticket')].every((a,i)=>
        a.pathname==='/store' && a.search==='?tab=tickets&source=api&focus=order'+i && a.innerText.includes('复核中'))""")
    page.wait("!document.querySelector('.bw-staff-refresh').disabled")
    page.click(".bw-staff-refresh")
    page.wait("document.querySelectorAll('.bw-staff-recap').length===2")
    page.capture("recap-" + str(width), ".bw-staff-recap")
    assert page.js("document.querySelector('.bw-staff-recap').innerText.includes('119 / 120')")
    assert page.js("document.querySelector('.bw-staff-recap').innerText.includes('低 1.67 个百分点')")
    page.click(".bw-staff-breakdown summary")
    page.wait("document.querySelector('.bw-staff-breakdown').innerText.includes('29 / 30 天')")
    page.capture("details-" + str(width), ".bw-staff-breakdown")
    page.click(".bw-staff-recount")
    page.wait("document.querySelector('.bw-staff-recap').innerText.includes('120 / 120')")
    assert not page.js("document.querySelector('.bw-staff-recap .cmx-warn')")
    assert not page.errors, page.errors


def test_new_product_estimate(page):
    page.goto("/bots", 390, "&tab=employees")
    page.click(".bw-staff-launch")
    enter(page, ".bw-staff-query", "travel organizer")
    page.wait("document.querySelector('.bw-up-match')")
    assert page.js("!window.__launch")
    page.click(".bw-staff-agree")
    page.wait("!document.querySelector('.bw-staff-create').disabled")
    enter(page, ".bw-staff-query", "travel bag")
    assert page.js("document.querySelector('.bw-staff-create').disabled")
    page.click(".bw-staff-agree")
    page.click(".bw-staff-create")
    page.wait("document.querySelector('.bw-staff-choice')")
    assert page.js("window.__launch.confirmed && window.__launch.query==='travel bag' && !window.__launch.report_id")


@pytest.mark.parametrize("width", [390, 1440, 320])
def test_campaign_approval_shows_identity_and_money_before_click(page, width):
    page.goto("/store", width, "&tab=tickets&focus=order0&startTickets=1")
    page.wait("document.querySelector('.lxt-start-budget')?.innerText.includes('USD 12')")
    page.wait("document.querySelector('.lxt-switch.on')")
    page.wait("document.querySelectorAll('.lxt-list-check input').length===4")
    page.click(".lxt-d-foot-end button:last-child")
    page.wait("document.querySelector('.confirm-msg')?.innerText.includes('启用活动')")
    text = page.js("document.querySelector('.confirm-msg').innerText")
    assert all(v in text for v in ("SID 7", "12230", "USD 12", "CASE-8L", "花费"))
    page.capture("approve-" + str(width), ".confirm-card")
    page.click(".confirm-foot button")
    page.click(".lxt .lxo-check input")
    page.click(".lxt-batch button")
    page.wait("document.querySelector('.confirm-msg')?.innerText.includes('12233')")
    summary = page.js("document.querySelector('.confirm-msg').innerText")
    assert all("USD "+str(v) in summary for v in (12,9,6,3))
    assert summary.count("启用活动") == 4
    page.capture("approve-four-" + str(width), ".confirm-card")
    assert page.js("document.querySelector('.confirm-foot').getBoundingClientRect().bottom<=innerHeight")
    page.click(".confirm-foot button")
    assert not page.errors, page.errors


@pytest.mark.parametrize("tab,button,key", [("keyword", ".kw-idle button", "keyword"), ("competitor", ".amx-icon[aria-label=刷新]", "asin")])
def test_gateway_watchlist(page,tab,button,key):
    page.goto("/dashboard",1440,"&gw=on&tab="+tab)
    page.click(".dsx-picker[title=选择数据源]")
    market = "[...document.querySelectorAll('.dsx-menu-item')].find(el=>el.innerText.includes('卖家精灵网页'))"
    page.wait(market)
    page.js(market + ".click()")
    page.wait("document.body.innerText.includes('全部仅读库')")
    assert page.js("!window.__gateway")
    page.click(button)
    page.wait("window.__gateway?.workbench")
    assert page.js(f"window.__gatewayCalls.length===1 && window.__gateway.manual && !!window.__gateway.{key}")
    page.js("[...document.querySelectorAll('button')].find(el=>el.innerText==='全部仅读库').click()")
    page.wait("window.__gatewayCalls?.length>=3")
    page.wait("document.body.innerText.includes('全部仅读库')")
    assert page.js("window.__gatewayCalls.slice(1).every(r=>r.cache_only && !r.manual && r.source==='web:sellersprite')")
    assert not page.errors,page.errors


def test_gateway_unavailable_is_not_an_api_fallback(page):
    page.goto("/hub-settings",390)
    page.js("localStorage.setItem('ivyea-ops-data-source','web:sellersprite');localStorage.setItem('ivyea-ops.source-all.market','1')")
    page.goto("/market",390)
    page.wait("document.querySelector('.mkx-q input')")
    enter(page,".mkx-q input","test")
    page.wait("document.querySelector('.mkx-row .primary')?.disabled")
    assert page.js("document.body.innerText.includes('卖家精灵网页')")
    assert page.js("!window.__gateway && !window.__reportRequest")
    page.click(".mkx-src .dsx-picker")
    page.click(".dsx-source-settings")
    page.wait("document.querySelector('.gw-panel')")
    page.capture("dialog-390",".gw-panel")
    assert not page.errors,page.errors


@pytest.mark.parametrize("width",[390,1440,320,820])
def test_warehouse_page(page,width):
    page.goto("/warehouse",width,"&gw=new")
    page.wait("document.querySelector('.gw-cap')")
    page.capture("start-"+str(width),".gw-panel")
    assert page.js("!window.__gateway && !document.querySelector('.gw-downloads,.gw-node,.gw-grant')")
    enter(page,".gw-input","https://www.amazon.com/dp/B0TESTA123?ref=foo")
    page.click(".gw-signin")
    page.wait("document.querySelector('.gw-approve')")
    page.capture("consent-"+str(width),".gw-login")
    assert page.js("""(()=>{const t=document.querySelector('.gw-login').innerText;
      return t.includes('付费会员不限查询次数') && t.includes('不设每日次数上限') && !t.includes('消耗会员')})()""")
    assert page.js("window.__logins.join(',')==='start,view' && !window.__gateway")
    page.click(".gw-approve")
    page.wait("document.querySelector('.gw-source')?.value==='web:sellersprite'")
    assert page.js("""document.querySelector('.gw-query .gw-hint').innerText.includes('付费会员不限查询次数') &&
      !document.querySelector('.gw-advanced').textContent.includes('消耗额度')""")
    assert page.js("document.querySelector('.gw-input').value==='B0TESTA123' && !document.querySelector('.gw-hint .cmx-warn')")
    page.click(".gw-preference summary")
    page.wait("document.querySelector('.gw-prefer')")
    page.js("localStorage.setItem('ivyea-ops.source-all.market','1')")
    page.click(".gw-prefer")
    assert page.js("localStorage.getItem('ivyea-ops-data-source')==='web:sellersprite' && localStorage.getItem('ivyea-ops.source-all.market')==='0'")
    assert page.js("!window.__gateway")
    enter(page,".gw-input","B0TESTA123")
    page.click(".gw-fetch")
    page.wait("document.querySelector('.gw-result')?.innerText.includes('已查询并入库')")
    page.wait("document.querySelector('.gw-result').getBoundingClientRect().bottom<=innerHeight+1")
    page.capture("show-result-"+str(width),".gw-result")
    enter(page,".gw-input","B0DEMO0800")
    page.click(".gw-fetch")
    page.wait("document.querySelector('.gw-result .gw-metric dd')?.innerText==='至少 8,000 件'")
    assert page.js("document.querySelector('.gw-result .gw-metric dt').innerText.includes('子体购买量')")
    assert page.js("document.querySelector('.gw-result').innerText.includes('近 30 天子体购买量下限')")
    page.capture("minimum-"+str(width), ".gw-result")
    assert not page.errors,page.errors


@pytest.mark.parametrize("width,theme", [(320, "zhumo-light"), (320, "ivy-white"), (360, "zhumo-light"),
                                          (390, "ivy-white"), (1440, "zhumo-light"), (1440, "ivy-white")])
def test_warehouse_fixed_navigation(page, width, theme):
    page.goto("/warehouse%3Ftab%3Dhelp", width, theme=theme, height=640)
    page.wait("document.querySelector('.gw-page .dsx-tabs .gw-tab-help[aria-selected=true]')")
    page.js("document.fonts.ready.then(()=>true)")
    time.sleep(.4)
    rects = "[...document.querySelectorAll('.gw-page .dsx-head,.gw-page .dsx-tabs,.gw-reload')].map(e=>e.getBoundingClientRect().top)"
    before = page.js(rects)
    assert len(before) == 3 and min(before) >= 0
    assert page.js("getComputedStyle(document.querySelector('.gw-page .dsx-head')).position === 'sticky'")
    assert page.js("document.querySelector('.gw-page .dsx-tabs').scrollWidth <= document.querySelector('.gw-page .dsx-tabs').clientWidth + 1")
    assert page.js("""(()=>{const tabs=document.querySelector('.gw-page .dsx-tabs'), area=tabs.getBoundingClientRect();
      const buttons=[...tabs.querySelectorAll('.dsx-tab')];
      return buttons.length===5 && buttons.every(b=>{
        const r=b.getBoundingClientRect(), range=document.createRange();
        range.selectNodeContents(b);
        const text=range.getBoundingClientRect();
        return r.width>0 && r.height>0 && text.width>0 && text.left>=r.left-1 && text.right<=r.right+1 &&
          r.left>=area.left-1 &&
          r.right<=area.right+1 && document.elementFromPoint(r.left+r.width/2,r.top+r.height/2)?.closest('button')===b;
      });
    })()""")
    (page.folder / f"warehouse-tabs-{theme}-{width}.png").write_bytes(
        base64.b64decode(page.call("Page.captureScreenshot", format="png")["data"]))
    for pos in (24, 240, 9999):
        page.js(f"document.querySelector('.content').scrollTop={pos}")
        if page.js("document.querySelector('.content').scrollHeight>document.querySelector('.content').clientHeight"):
            page.wait("document.querySelector('.content').scrollTop>0")
        time.sleep(.2)
        assert page.js(rects) == pytest.approx(before, abs=1)
    page.click(".gw-tab-connect")
    page.wait("document.querySelector('.gw-node') && document.querySelector('.content').scrollTop === 0")
    page.wait("document.querySelectorAll('.gw-symbol img').length===3 && [...document.querySelectorAll('.gw-symbol img')].every(e=>e.naturalWidth && e.getBoundingClientRect().width>0)")
    page.capture("brand-"+str(width),".gw-accounts")
    assert not page.errors, page.errors


@pytest.mark.parametrize("width,height", [(320,568), (360,640), (390,844), (820,960), (1440,900)])
def test_zhumo_warehouse_first_screen(page, width, height):
    page.goto("/warehouse", width, theme="zhumo-light", height=height)
    page.wait("document.querySelector('.gw-input')")
    page.js("document.fonts.ready.then(()=>true)")
    page.wait("document.documentElement.dataset.theme==='zhumo-light'")
    enter(page, ".gw-input", "B0TESTA123")
    # 首屏原位测量，capture() 会自动滚动到目标而掩盖按钮被挤到屏外的问题。
    page.wait("!document.querySelector('.gw-search').disabled")
    time.sleep(.35)
    assert page.js("""(()=>{const b=document.querySelector('.gw-search'),r=b.getBoundingClientRect();
      const tab=document.querySelector('.gw-tab-query'),other=document.querySelector('.gw-tab-connect');
      return document.documentElement.scrollWidth<=innerWidth && r.bottom<=innerHeight && r.top>=0
        && [r.left+16,r.left+r.width/2,r.right-16].every(x=>document.elementFromPoint(x,r.top+r.height/2)?.closest('button')===b)
        && tab.getAttribute('aria-selected')==='true' && other.getAttribute('aria-selected')==='false'
        && getComputedStyle(tab).color!==getComputedStyle(other).color
        && document.querySelector('.gw-source').value==='stored' && !document.querySelector('.gw-fetch')
        && (!window.__gateway)})()""")
    if width < 600:
        assert page.js("""document.querySelector('.gw-search').offsetHeight>=44 &&
          document.querySelector('.gw-panel').clientWidth>=innerWidth-40 &&
          document.querySelector('.gw-site').getBoundingClientRect().top===document.querySelector('.gw-input').getBoundingClientRect().top""")
    page.click(".gw-search")
    page.wait("document.querySelector('.gw-result .gw-metric dd')?.innerText==='1234'")
    assert page.js("window.__gateway.cache_only && window.__gateway.source==='stored'")
    page.click(".gw-tab-help")
    page.click(".gw-try")
    assert page.js("window.__gatewayCalls.length===1")
    assert not page.errors, page.errors


@pytest.mark.parametrize("width,height,theme", [(320,568,"zhumo-light"), (390,844,"zhumo-light"),
                                               (1440,900,"zhumo-light"), (390,844,"ivy-light")])
def test_employee_chat_and_team_actions(page, width, height, theme):
    page.goto("/bots", width, "&tab=employees", theme=theme, height=height)
    page.wait("document.querySelector('.bw-staff')")
    assert page.js("!document.querySelector('.bw-staff-install,.bw-staff-start') && !window.__mission")
    page.wait("document.querySelectorAll('.bw-staff-chat:enabled').length===4")
    page.click(".bw-staff-example")
    page.wait("document.querySelector('.bw-staff-conversation textarea')?.value.includes('最近的监控记录')")
    assert page.js("!window.__lastChatBody && !window.__mission")
    page.click(".app-dialog-close")
    page.click(".bw-staff-launch")
    assert page.js("document.documentElement.dataset.theme") == theme
    if width < 600:
        assert page.js("[...document.querySelectorAll('.bw-staff-chat')].every(b=>b.offsetHeight>=44)")
    enter(page, ".bw-staff-query", "未提交的选品条件")
    page.click(".bw-staff-chat")
    page.wait("document.querySelector('.bw-staff-conversation textarea')")
    assert page.js("location.pathname==='/bots' && document.querySelector('.app-dialog-title').innerText.includes('选品员')")
    page.click(".bw-staff-conversation .cc-scene")
    page.wait("document.querySelector('.bw-staff-conversation textarea').value.length>0")
    assert page.js("!window.__lastChatBody && !window.__mission")
    assert page.js("""(()=>{const t=document.querySelector('.bw-staff-conversation textarea').getBoundingClientRect();
        return t.left>=0 && t.right<=innerWidth && t.bottom<=innerHeight &&
          document.documentElement.scrollWidth<=innerWidth})()""")
    enter(page,".bw-staff-conversation textarea","选品专属记录")
    page.click(".bw-staff-conversation .cc-send")
    page.wait("document.querySelector('.bw-staff-conversation')?.innerText.includes('已收到你的问题')")
    sid=page.js("window.__lastChatBody.session_id")
    assert sid and page.js("new URL(document.querySelector('.bw-staff-expand').href).searchParams.get('session')") == sid
    if width == 390:
        # 模拟软键盘缩小可视区域。布局视口没有变化，输入器仍需露在键盘上方。
        page.js("""Object.defineProperty(visualViewport, 'height', {configurable:true,value:445});
          visualViewport.dispatchEvent(new Event('resize'))""")
        page.wait("document.querySelector('.bw-staff-conversation .cc-send').getBoundingClientRect().bottom<=445")
        page.js("delete visualViewport.height;visualViewport.dispatchEvent(new Event('resize'))")
        page.wait("document.querySelector('.bw-staff-conversation .cc-send').getBoundingClientRect().top>445")
    page.click(".app-dialog-close")
    assert page.js("document.querySelector('.bw-staff-query').value==='未提交的选品条件'")
    page.click(".bw-staff-role:nth-child(3) .bw-staff-chat")
    page.wait("document.querySelector('.bw-staff-conversation .cc-scene')")
    assert page.js("new URL(document.querySelector('.bw-staff-expand').href).searchParams.get('session')") != sid
    assert page.js("!document.querySelector('.app-dialog').innerText.includes('选品专属记录')")
    page.click(".app-dialog-close")
    page.click(".bw-staff-chat")
    page.wait("document.querySelector('.bw-staff-conversation')?.innerText.includes('选品专属记录')")
    page.click(".app-dialog-close")
    page.click(".bw-staff-discuss")
    page.wait("document.querySelectorAll('.bxe-checks input:checked').length===4")
    assert page.js("document.querySelector('.bxe-acts button.primary').disabled && !window.__mission")
    page.js("[...document.querySelectorAll('.dsx-tab')].find(b=>b.innerText==='数字员工').click()")
    page.click(".bw-staff-work")
    page.wait("document.querySelector('.bx-composer .bw-goal')")
    assert page.js("!window.__mission")
    assert not page.errors, page.errors


def test_employee_non_admin_keeps_work_view(page):
    page.goto("/bots", 390, "&as=operator&tab=employees", theme="zhumo-light")
    page.wait("document.querySelector('.bx-composer')")
    assert page.js("!document.querySelector('.bw-staff,.bw-staff-install,.bw-staff-chat')")
    assert not page.errors, page.errors


def test_warehouse_user_tutorial(page):
    page.goto("/warehouse",390,"&as=user")
    page.wait("document.querySelector('.gw-help')")
    assert not page.js("document.querySelector('.gw-node,.gw-form,.gw-tabs,.gw-search,.gw-downloads') !== null")
    page.click(".gw-try")
    assert page.js("!window.__gateway")
    assert not page.errors,page.errors


@pytest.mark.parametrize("width",[390,1440])
def test_warehouse_store_entry(page,width):
    page.goto("/store",width,"&tab=inventory&source=api")
    page.wait("document.querySelector('.stp-source button:last-child.on')")
    page.click(".stp-source button:first-child")
    page.wait("document.querySelector('.stp-login')")
    page.click("a[href*=warehouse][href*=lingxing_item]")
    page.wait("document.querySelector('[data-account=\"web:lingxing\"]')")
    page.click('[data-account="web:lingxing"] .gw-signin')
    page.click(".gw-approve")
    page.wait("document.querySelector('.gw-cap')?.value==='lingxing_item'")
    assert page.js("!window.__gateway && !window.__shopReads")
    page.capture("lx-entry-"+str(width),".gw-panel")
    page.click('.gw-query a[href*="source=web"]')
    page.wait("document.querySelector('.stp-read')")
    assert page.js("!window.__shopReads && !document.querySelector('.stp-login')")
    assert not page.errors,page.errors


@pytest.mark.parametrize("width,theme",[(1440,"zhumo-light"),(390,"quiet-dark"),(320,"ivy-light")])
def test_store_local_login_and_inventory(page,width,theme):
    page.goto("/store",width,"&gw=new&slowOps=1&tab=inventory",theme=theme)
    page.wait("document.querySelector('.stp-login')")
    assert page.js("!window.__storeApis && !window.__shopReads && !window.__logins")
    page.click(".stp-login")
    page.wait("document.querySelector('.gw-approve')")
    assert page.js("!window.__shopReads")
    page.click(".gw-approve")
    page.wait("document.querySelector('.inv-params') && document.querySelector('.wref-run:enabled')")
    page.click(".stp-drill summary")
    page.wait("document.querySelectorAll('li.stp-grid').length===5")
    assert page.js("!window.__storeApis && !window.__shopReads && __refreshCommands.some(v=>v.scope==='listing'&&v.action==='ensure')")
    assert page.js("document.documentElement.dataset.theme")==theme
    page.capture("store-local-"+str(width),".stp-page")
    page.click('[data-stock="low"]')
    page.wait("document.querySelectorAll('li.stp-grid').length===1")
    assert page.js("document.querySelector('li.stp-grid').innerText.includes('8 天')")
    page.click('[data-stock="unknown"]')
    assert page.js("document.querySelector('li.stp-grid').innerText.includes('PACK-NAVY')")
    page.click('[data-stock="all"]')
    enter(page,".stp-site","CA")
    page.wait("document.querySelectorAll('li.stp-grid').length===2")
    enter(page,".stp-filters input","BAG-SAND")
    assert page.js("document.querySelector('li.stp-grid').innerText.includes('CAD 42.99')")
    assert page.js("!window.__gateway && !window.__storeApis && !window.__shopReads")
    page.click(".stp-source button:last-child")
    page.wait("window.__storeApis?.includes('/store/inventory') && document.querySelector('.inv-params')")
    assert page.js("!document.querySelector('.wref-board') && !document.querySelector('.stp-grid')")
    page.click(".stp-source button:first-child")
    page.wait("document.querySelector('.inv-params') && document.querySelector('.wref-board')")
    page.click(".stp-drill summary")
    page.wait("document.querySelectorAll('li.stp-grid').length===5")
    assert page.js("!window.__shopReads && localStorage.getItem('ivyea-ops-store-source:admin')==='web'")
    page.click('a[href*=warehouse][href*=lingxing_item]')
    page.wait("document.querySelector('[data-account=\"web:lingxing\"] .gw-disable')")
    page.click('[data-account="web:lingxing"] .gw-disable')
    page.click(".confirm-card .confirm-ok-danger")
    page.wait("!document.querySelector('[data-account=\"web:lingxing\"] .gw-disable')")
    page.js("history.back()")
    page.wait("document.querySelector('.stp-login')")
    assert page.js("!document.querySelector('.stp-grid') && !window.__shopReads")
    assert not page.errors,page.errors


@pytest.mark.parametrize("width,theme", [
    (320, "zhumo-light"), (360, "zhumo-light"), (373, "zhumo-light"), (390, "ivy-light"),
    (390, "quiet-dark"), (481, "zhumo-light"), (1440, "zhumo-light"),
])
def test_ad_filter_layout(page, width, theme):
    page.goto("/store", width, "&gw=shop&source=web&tab=ads&seg=suggest", theme=theme)
    page.wait("window.__lastAdvice?.scope==='keywords_7d' && document.querySelector('.ads-proof-tools .dsx-seg')")
    assert page.js("document.documentElement.dataset.theme") == theme

    rows, fits, radius = page.js("""(() => {
        const group = document.querySelector('.ads-proof-tools > .dsx-seg');
        const counts = new Map();
        for (const b of group.children) counts.set(b.offsetTop, (counts.get(b.offsetTop) || 0) + 1);
        const fits = [group, ...group.children].every(el => el.clientWidth && el.scrollWidth <= el.clientWidth + 1);
        return [[...counts.values()], fits, parseFloat(getComputedStyle(group).borderTopLeftRadius)];
    })()""")
    assert rows == ([3, 2] if width < 360 else [5])
    assert fits and page.js("document.documentElement.scrollWidth <= innerWidth + 1")
    if theme == "zhumo-light" and width <= 640:
        assert radius <= 12
        # 只改卡片内部。上方的导航、范围、时间和模式保持原来的胶囊及自然宽度。
        assert page.js("""(() => {
            const tabs = [...document.querySelectorAll('.ads-toolbar .dsx-toolbar-start > .dsx-seg')];
            const pill = el => parseFloat(getComputedStyle(el).borderTopLeftRadius) >= el.offsetHeight / 2;
            return tabs.length === 4 && tabs.every(el => pill(el) && pill(el.querySelector('.on'))
                && el.offsetWidth < el.parentElement.clientWidth) &&
                (innerWidth > 390 || new Set(tabs.map(el => el.offsetTop)).size === 4);
        })()""")
    page.click(".ads-proof-tools .dsx-seg button:last-child")
    page.wait("window.__lastAdvice?.scope==='campaign_7d' && document.querySelector('.ads-proof-tools button:last-child.on')")
    assert not page.errors, page.errors


@pytest.mark.parametrize("width",[390,1440])
def test_web_store_reports(page,width):
    page.goto("/store",width,"&gw=shop&source=web&tab=profit")
    page.wait("document.querySelector('.pf-store') && document.querySelector('.wref-run:enabled')")
    assert page.js("__boards.includes('profit') && __refreshCommands.some(c=>c.action==='ensure' && c.scope==='settlement')")
    page.capture("web-profit-"+str(width),".home-ops-scroll")
    page.click(".stp-drill summary")
    page.wait("document.querySelector('.srep-scroll')")
    def tab(name):
        page.js("[...document.querySelectorAll('.dsx-tabs button')].find(b=>b.innerText.trim()==='"+name+"').click()")
    assert page.js("document.querySelectorAll('.srep-scroll tbody tr').length===2")
    enter(page,".srep-filters .dsx-field-select:nth-child(2)","CAD")
    page.wait("document.querySelector('.srep-metrics').innerText.includes('9,100')")
    enter(page,".srep-filters .dsx-field-select:nth-child(2)","USD")
    page.wait("document.querySelector('.srep-metrics').innerText.includes('1,620')")
    assert page.js("document.querySelector('.srep-metrics').innerText.includes('300')")
    page.click(".wref-run")
    page.wait("window.__refreshCommands?.at(-1)?.action==='run' && document.querySelector('.wref-clock:enabled')")
    page.click(".wref-clock")
    page.click(".wref-save")
    page.wait("document.querySelector('.wref-clock').innerText.includes('08:00')")
    tab("广告")
    def ad(label):
        page.js("[...document.querySelectorAll('.ads-toolbar button')].find(b=>b.innerText.trim()==='"+label+"').click()")
    page.wait("document.querySelector('.ads-tbl')?.innerText.includes('桌面灯') && document.querySelector('.wref-clock:enabled')")
    assert page.js("""!document.querySelector('.ads-actions button') && __adReads.at(-1).days===7 &&
        __refreshCommands.at(-1).scope==='campaign_7d' && __refreshCommands.at(-1).action==='ensure' &&
        !document.querySelector('.wref-clock').innerText.includes('08:00')""")
    page.click(".ads-toggle")
    page.wait("document.querySelector('.ads-detail')?.innerText.includes('直接订单')")
    if width<500:
        assert page.js("""document.querySelector('.ads-row td').getBoundingClientRect().width < innerWidth*.62 &&
            [...document.querySelectorAll('.ads-detail-metrics dd')].every(e=>e.getBoundingClientRect().right<=innerWidth)""")
    page.capture("web-ads-"+str(width),".home-ops-scroll")
    assert page.js("document.documentElement.scrollWidth<=innerWidth+1")
    page.click(".wref-run:enabled")
    page.wait("__refreshCommands.some(x=>x.action==='run' && x.scope==='campaign_7d')")
    page.click(".wref-clock:enabled")
    page.click(".wref-save")
    page.wait("document.querySelector('.wref-clock').innerText.includes('08:00')")
    assert page.js("__refreshCommands.at(-1).scope==='campaign_7d' && __refreshCommands.at(-1).action==='enable'")
    ad("关键词投放")
    page.wait("document.querySelector('.ads-words')?.innerText.includes('reading light')")
    ad("用户搜索词")
    page.wait("__reports.includes('terms_7d') && document.querySelector('.ads-words')")
    page.capture("web-terms-"+str(width),".home-ops-scroll")
    ad("近 14 天")
    page.wait("document.querySelector('.ads-asof')?.innerText.includes('11-24') && __refreshCommands.some(c=>c.scope==='campaign_14d'&&c.action==='ensure') && __reports.includes('terms_14d')")
    assert page.js("__adReads.at(-1).days===14 && !document.querySelector('.wref-clock').innerText.includes('08:00')")
    ad("优化建议")
    page.wait("document.querySelector('.lxo-rule')?.innerText.includes('归因')")
    assert page.js("__reports.includes('keywords_14d') && document.querySelector('.lxo-target').innerText.includes('reading light') && document.querySelector('.ads-context').innerText.includes('777')")
    page.js("""(()=>{const i=document.querySelector('.ads-proof-tools input[type=number]');Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(i,'26');i.dispatchEvent(new Event('input',{bubbles:true}));})()""")
    ad("近 7 天")
    page.wait("window.__lastAdvice?.scope==='keywords_7d' && Number(__lastAdvice.goal)===26")
    ad("近 14 天")
    page.wait("window.__lastAdvice?.scope==='keywords_14d' && Number(__lastAdvice.goal)===26 && document.querySelector('.lxo-target')")
    assert page.js("!document.querySelector('.lxo-item-act button')")
    ad("AI 分析")
    page.click(".ads-proof-tools button.primary")
    page.wait("document.querySelector('.ads-pick')?.innerText.includes('归因窗口')")
    page.click(".ads-pick input")
    page.js("[...document.querySelectorAll('.ads-proof-tools button')].find(b=>b.innerText.includes('生成本机工单')).click()")
    page.wait("window.__task?.status==='pending'")
    page.capture("web-ai-"+str(width),".home-ops-scroll")
    ad("规则引擎")
    ad("商品广告")
    page.wait("document.querySelector('.lxo-target')?.innerText.includes('PACK-NAVY')")
    ad("看板")
    page.wait("document.querySelector('.ads-tbl')?.innerText.includes('BAG-SAND') && document.querySelector('.wref-clock')?.innerText.includes('08:00')")
    tab("促销")
    page.wait("document.querySelector('.pr-sales')?.innerText.includes('120')")
    page.capture("web-promo-"+str(width),".home-ops-scroll")
    page.js("[...document.querySelectorAll('.pr-sales button')].find(b=>b.innerText.trim()==='7 天').click()")
    page.wait("document.querySelectorAll('.pr-spark button').length===7 && document.querySelector('.pr-sales').innerText.includes('7 / 7 天')")
    page.click(".pr-spark button")
    page.wait("document.querySelector('.pr-spark [aria-pressed=true]') && document.querySelector('.pr-sales tbody').innerText.includes('4')")
    page.click(".pr-sections button:nth-child(2)")
    page.click(".pr-import summary")
    page.wait("document.querySelector('.pr-card')?.innerText.includes('2027-04-10') && document.querySelector('.srep-scroll')")
    page.click(".pr-sections button:nth-child(3)")
    page.wait("document.querySelector('.srep-scroll')?.innerText.includes('-32')")
    tab("库存")
    page.wait("document.querySelector('.inv-params') && document.querySelector('.dsx-table-wrap')?.innerText.includes('180')")
    page.click(".wref-run:enabled")
    page.wait("window.__refreshCommands.at(-1)?.scope==='fba' && window.__refreshCommands.at(-1)?.action==='run'")
    page.click(".stock-more")
    page.wait("document.querySelector('.stock-breakdown')?.innerText.includes('99')")
    page.capture("web-fba-"+str(width),".home-ops-scroll")
    assert page.js("!window.__storeApis && !window.__logins && !window.__shopReads")
    tab("工单")
    page.wait("document.querySelector('.lxt .ads-task') && !document.querySelector('.lxt-switch, .lxt-list-main')")
    page.wait("document.querySelector('.ads-task')?.innerText.includes('归因窗口')")
    enter(page,".ads-task input","已在后台核查")
    page.js("[...document.querySelectorAll('.ads-task button')].find(b=>b.innerText==='记录已处理').click()")
    page.wait("document.querySelector('.ads-task')?.innerText.includes('人工已处理')")
    assert page.js("!window.__storeApis && !document.querySelector('.lxt-list-main,.lxt-status-filter')")
    assert not page.errors,page.errors


@pytest.mark.parametrize("width,theme", [(320,"ivy-light"), (390,"zhumo-light"), (768,"quiet-dark"), (1440,"zhumo-light")])
def test_promotion_detail(page,width,theme):
    page.goto("/store",width,"&gw=shop&source=web&tab=promo&promoFixture=long",theme=theme)
    page.wait("document.querySelector('.pr-name-row button')")
    assert page.js("!window.__reports && window.__refreshCommands.at(-1).scope==='performance' && __promoZone===Intl.DateTimeFormat().resolvedOptions().timeZone")
    assert page.js("!document.querySelector('.pr-products tbody tr:last-child .pr-name-row button')")
    page.capture("promo-products-"+str(width),".pr-products-head")
    assert page.js("""(()=>{const wrap=document.querySelector('.pr-products'),row=wrap.querySelector('tbody tr');
        const title=row.querySelector('.pr-product-name'),rect=wrap.getBoundingClientRect();
        const nums=[...row.querySelectorAll('td.num')];
        return wrap.scrollWidth<=wrap.clientWidth+1 && title.clientHeight<=2*parseFloat(getComputedStyle(title).lineHeight)+1 &&
          row.innerText.includes('B0DEMO0031') && row.innerText.includes('云杉户外-US') && nums.length===6 &&
          nums.map(n=>n.textContent.trim()).join('|')==='212,345.67|-15,876.54|17.2%|7,821|6,510|1,234,567.89' &&
          nums.every(n=>n.getBoundingClientRect().right<=rect.right+1 && n.getBoundingClientRect().width>0) &&
          [...document.querySelectorAll('.pr-sales .dsx-metric-value')].every(n=>
              n.scrollWidth<=n.clientWidth+1 && n.clientHeight<=parseFloat(getComputedStyle(n).lineHeight)+2)})()""")
    page.click(".pr-name-row button")
    page.wait("document.querySelector('.pr-product-name').clientHeight>60")
    page.click(".pr-name-row button")
    page.wait("document.querySelector('.pr-product-name').clientHeight<50")
    enter(page,".pr-products-head .dsx-field-select","off")
    enter(page,".pr-products-head input","整理套装")
    page.wait("document.querySelectorAll('.pr-products tbody tr').length===1")
    enter(page,".pr-products-head input","没有这个商品")
    page.wait("document.querySelector('.pr-sales').innerText.includes('没有匹配')")
    enter(page,".pr-products-head input","")
    enter(page,".pr-scope .dsx-field-select","青屿生活-US")
    page.wait("document.querySelector('.pr-sales tbody')?.innerText.includes('1,815')")
    page.click(".pr-sections button:nth-child(2)")
    page.click(".pr-import summary")
    page.wait("document.querySelector('.pr-card') && document.querySelector('.srep-scroll')")
    if width<=390:
        enter(page,".pr-types .dsx-field-select","vip_discount")
        page.wait("!document.querySelector('.pr-card')")
        enter(page,".pr-types .dsx-field-select","all")
    page.click(".srep-format summary")
    for view in ["import","settlement"]:
        if view=="settlement":
            page.click(".pr-sections button:nth-child(3)")
            page.wait("document.querySelector('.srep-scroll')?.innerText.includes('-32') && document.querySelector('.srep .wref-run')")
        page.capture("promo-"+view+"-"+str(width),".srep")
        assert page.js("""(()=>{const panel=document.querySelector('.srep'), rect=panel.getBoundingClientRect();
            const table=panel.querySelector('.srep-scroll');
            return table.scrollWidth<=table.clientWidth+1 && [...panel.children].every(el=>!el.clientWidth || (el.getBoundingClientRect().left>=rect.left+14 &&
                el.getBoundingClientRect().right<=rect.right-14)) && panel.querySelectorAll('h2').length===1})()""")
    assert not page.errors,page.errors


@pytest.mark.parametrize("width", [390,1440])
def test_promotion_api_calendar(page,width):
    page.goto("/store",width,"&gw=shop&source=api&tab=promo",theme="zhumo-light")
    page.wait("document.querySelectorAll('.pr-card').length===4")
    assert page.js("!!document.querySelector('.pr-count b') && !document.querySelector('.pr-sections,.srep,.pr-sales')")
    assert page.js("[...document.querySelectorAll('.pr-name')].every(n=>n.scrollWidth<=n.clientWidth+1)")
    if width<500:
        enter(page,".pr-types .dsx-field-select","vip_discount")
    else:
        page.click(".pr-types .dsx-seg button:last-child")
    page.wait("document.querySelectorAll('.pr-card').length===1")
    assert page.js("document.querySelector('.pr-kind').title==='会员折扣'")
    assert not page.errors,page.errors


def test_promotion_empty_and_slow(page):
    page.goto("/store",390,"&gw=shop&source=web&tab=promo&promoFixture=empty&slowOps=1",theme="zhumo-light")
    page.wait("document.querySelector('.pr-sales')?.innerText.includes('暂无产品表现')")
    page.click(".pr-sections button:nth-child(2)")
    page.wait("document.querySelector('.pr-calendar-bar .wref-run') && document.querySelector('.pr-board').innerText.includes('暂无活动记录')")
    assert not page.js("document.querySelector('.srep-file')")
    page.click(".pr-import summary")
    page.wait("document.querySelector('.srep-file input')")
    assert not page.js("document.querySelector('.pr-search,.pr-types,.pr-card')")
    page.click(".pr-sections button:nth-child(3)")
    page.wait("document.querySelector('.srep')?.innerText.includes('暂无结算报表')")
    assert not page.js("document.querySelector('.srep-file,.pr-sales,.pr-card,.srep-scroll')")
    assert not page.errors,page.errors


@pytest.mark.parametrize("width", [320,390,1440])
def test_promotion_automatic_calendar(page,width):
    page.goto("/store",width,"&gw=shop&source=web&tab=promo&promoFixture=codes",theme="zhumo-light")
    page.wait("document.querySelector('.pr-sales .wref-run:enabled')")
    page.click(".pr-sections button:nth-child(2)")
    page.wait("document.querySelector('.pr-usage') && window.__refreshCommands.at(-1)?.scope==='promotion_calendar'")
    assert page.js("window.__refreshCommands.at(-1).action==='ensure' && !window.__reports && !document.querySelector('.srep-file,.pr-card')")
    assert page.js("document.querySelectorAll('.pr-days button').length===8 && document.querySelector('.pr-code-row').innerText.includes('44 单')")
    page.capture("promo-order-codes-"+str(width),".pr-calendar-bar")
    page.click(".pr-days button:first-child")
    page.wait("document.querySelectorAll('.pr-code-row').length===1 && document.querySelector('.pr-code-row strong').innerText==='2 单'")
    page.click(".pr-usage-bar button")
    enter(page,".pr-usage input","winter")
    page.wait("document.querySelectorAll('.pr-code-row').length===1 && document.querySelector('.pr-code-row strong').innerText==='8 单'")
    page.click(".pr-calendar-bar .wref-run:enabled")
    page.wait("window.__refreshCommands.at(-1).scope==='promotion_calendar' && window.__refreshCommands.at(-1).action==='run'")
    assert not page.errors,page.errors


def test_promotion_calendar_scheduled(page):
    page.goto("/store",390,"&gw=shop&source=web&tab=promo&promoFixture=schedule",theme="zhumo-light")
    page.click(".pr-sections button:nth-child(2)")
    page.wait("document.querySelector('.pr-card')?.innerText.includes('2027-01-04')")
    assert not page.js("window.__reports || document.querySelector('.pr-usage,.srep-file')")
    enter(page,".pr-types .dsx-field-select","price_discount")
    enter(page,".pr-search input","DEMO-DEAL")
    page.wait("document.querySelector('.pr-card')?.innerText.includes('年末背包促销')")
    page.capture("promo-schedule-390",".pr-calendar-bar")
    assert not page.errors,page.errors


@pytest.mark.parametrize("width", [390,1440])
def test_patrol_global_choice(page,width):
    page.goto("/bots",width,"&tab=patrol&mockPrimary=codex",theme="zhumo-light")
    page.wait("document.body.innerText.includes('跟随全局 · Codex')")
    assert page.js("document.querySelector('.bxe-run-hd').innerText.includes('IvyeaAgent')")
    page.capture("patrol-choice-"+str(width),".bxe-row")
    assert not page.errors,page.errors


def test_store_existing_and_single(page):
    page.goto("/store",390,"&gw=shop&source=web&tab=inventory")
    page.click(".stp-drill summary")
    page.wait("document.querySelectorAll('li.stp-grid').length===5")
    assert page.js("!window.__logins && !window.__shopReads && !window.__storeApis")
    page.js("window.__shopFail=true")
    page.click(".stp-read")
    page.wait("document.querySelector('.stp-error') && document.querySelector('.stp-single')")
    assert page.js("document.querySelectorAll('li.stp-grid').length===5")
    enter(page,".stp-single label:first-child input","Demo")
    enter(page,".stp-single label:last-of-type input","https://www.amazon.com/dp/B0TEST0001")
    page.click(".stp-single button[type=submit]")
    page.wait("window.__gateway?.source==='web:lingxing' && document.querySelector('.stp-grid')?.parentElement.innerText.includes('B0TEST0001')")
    assert page.js("window.__gateway.shop==='Demo' && __gateway.revision && !window.__storeApis && window.__shopReads.length===1")
    assert page.js("document.querySelectorAll('li.stp-grid').length===1")
    page.click(".stp-clear")
    page.wait("document.querySelectorAll('li.stp-grid').length===6")
    assert not page.errors,page.errors


@pytest.mark.parametrize("width,height",[(1440,838),(1280,650)])
def test_employee_side_bottom(page,width,height):
    page.goto("/bots",width,"&tab=employees",theme="zhumo-light",height=height)
    page.wait("document.querySelector('.bw-add-persona')")
    time.sleep(.45)
    page.call("Input.dispatchMouseEvent",type="mouseWheel",x=width-170,y=390,deltaX=0,deltaY=2200)
    page.wait("""(()=>{let el=document.querySelector('.bx-home-side .dsx-card-bd');
      return el.scrollTop>0 && el.scrollTop+el.clientHeight>=el.scrollHeight-2})()""")
    assert page.js("""(()=>{let b=document.querySelector('.bw-add-persona'),r=b.getBoundingClientRect();
      return document.querySelector('.content').scrollTop===0 && r.bottom<innerHeight &&
        b.contains(document.elementFromPoint(r.right-10,r.bottom-10))})()""")
    assert not page.errors,page.errors


@pytest.mark.parametrize("width", [390,1440])
def test_discussion_minutes(page,width):
    page.goto("/bots",width,"&tab=discuss",theme="zhumo-light")
    page.wait("document.querySelector('.bxe-disc-row')")
    page.js(r"""(()=>{const d=window.__botsExtras.discussions[0]; d.rounds=2;
      d.entries=[...d.entries,...d.entries.map(e=>({...e,round:2}))];d.summary.goal='';
      d.entries[0].text="**先核算成本。**\n\n| 方案 | 金额 |\n| --- | --- |\n| 甲 | 100 |\n| 乙 | 200 |";})()""")
    page.click(".bw-disc-page .dsx-card-hd .bw-disc-link")
    page.wait("document.querySelectorAll('.bw-disc-reply').length===6")
    assert page.js("""document.querySelector('.bxe-sum').getBoundingClientRect().top < innerHeight/2 &&
      document.querySelector('.bw-disc-text strong') && !document.querySelector('.bw-disc-text table')""")
    page.click(".bw-disc-expand")
    page.wait("document.querySelector('.bw-disc-text table')")
    assert page.js("!document.querySelector('.bw-disc').innerText.includes('**') && document.documentElement.scrollWidth<=innerWidth")
    page.click(".bw-disc-log .dsx-seg button:last-child")
    page.wait("document.querySelectorAll('.bw-disc-reply').length===3 && !document.querySelector('.bw-disc-text table')")
    page.click(".bw-disc-task .dsx-btn")
    page.wait("document.querySelector('.bw-disc-task textarea')")
    assert page.js("document.querySelector('.bw-disc-task .dsx-btn').disabled")
    assert not page.errors,page.errors


def test_warehouse_slow_and_cancel_keeps_query(page):
    page.goto("/warehouse", 390, "&gw=new&slowOps=1")
    page.wait("document.querySelector('.gw-loading')")
    assert page.js("!window.__logins && !window.__gateway")
    enter(page, ".gw-input", "B0TESTA123")
    page.click(".gw-search")
    page.wait("document.querySelector('.gw-search:disabled')")
    page.wait("document.querySelector('.gw-hint')?.innerText.includes('还没有')")
    page.click(".gw-signin")
    page.wait("document.querySelector('.gw-login [role=status]')")
    page.click(".app-dialog-close")
    page.wait("window.__logins?.includes('cancel')")
    assert page.js("!window.__logins.includes('approve') && window.__gatewayCalls.length===1 && window.__gateway.cache_only")
    assert page.js("document.querySelector('.gw-input').value==='B0TESTA123' && !document.querySelector('.gw-fetch')")
    assert not page.errors, page.errors


def test_warehouse_existing_account_and_cache_miss(page):
    page.goto("/warehouse", 1440, "&gw=existing")
    page.wait("document.querySelectorAll('.gw-choose').length===3")
    page.capture("existing", ".gw-panel")
    enter(page, ".gw-source", "sellersprite")
    assert page.js("document.querySelector('.gw-query .gw-hint').innerText.includes('接口额度')")
    enter(page, ".gw-source", "stored")
    enter(page, ".gw-input", "B0TESTA123")
    page.click(".gw-search")
    page.wait("document.querySelector('.gw-once')")
    assert page.js("window.__gateway.cache_only && window.__gatewayCalls.length===1")
    page.click(".gw-once")
    page.wait("document.querySelector('.gw-result .gw-metric dd')?.innerText==='1234'")
    assert page.js("!window.__gateway.cache_only && window.__gatewayCalls.length===2 && window.__gateway.source==='sorftime'")
    page.click(".gw-tab-connect")
    page.wait("document.querySelector('.gw-grant-state')")
    official = page.js("""document.querySelector('[data-account="web:helium10"]').innerText""")
    assert "官方接口已配置" in official and "网页未授权" in official and "已连接" not in official
    assert page.js("!document.querySelector('.gw-node,.gw-grant,.gw-downloads')")
    assert not page.errors, page.errors


def test_warehouse_helium_official_return(page):
    page.goto("/warehouse%3Ftab%3Dconnect", 390, "&gw=new")
    page.wait("document.querySelector('.gw-oauth')")
    page.js("""window.open=()=>window.popup={location:{replace:()=>{window.redirected=true}},close:()=>{}}""")
    page.click(".gw-oauth")
    page.wait("window.redirected")
    page.js("""window.dispatchEvent(new MessageEvent("message",{source:window,origin:location.origin,
             data:{type:"ivyea-mcp-oauth",ok:true}}))""")
    assert page.js("document.querySelector('.gw-oauth').disabled")
    page.js("""const e=new MessageEvent("message",{origin:location.origin,data:{type:"ivyea-mcp-oauth",ok:true}});
               Object.defineProperty(e,"source",{value:window.popup});window.dispatchEvent(e)""")
    page.wait("document.querySelector('.gw-source')?.value==='helium10'")
    assert page.js("!window.__logins && !window.__gateway")
    assert not page.errors, page.errors


def test_employee_slow_checks_independent_of_chat(page):
    page.goto("/bots", 390, "&tab=employees&slowOps=1")
    page.wait("document.body.innerText.includes('正在查看团队')")
    page.wait("document.querySelectorAll('.bw-staff-chat:enabled').length===4")
    page.click(".bw-staff-auto button")
    page.wait("document.querySelector('.bw-staff-auto button').getAttribute('aria-checked')==='true'")
    assert page.js("!document.querySelector('.bw-staff-note') && !window.__mission")
    page.click(".bw-staff-check")
    page.wait("document.querySelectorAll('.bw-staff-note').length===4")
    assert page.js("document.querySelectorAll('.bw-staff-chat:enabled').length===4 && !window.__lastChatBody")
    assert not page.errors, page.errors


@pytest.mark.parametrize("width,theme", [(1440, "zhumo-light"), (390, "ivy-light"), (320, "lucent-dark")])
def test_warehouse_open_menu(page, width, theme):
    page.goto("/warehouse", width, theme=theme, height=844 if width > 320 else 568)
    page.wait("document.querySelector('.gw-cap')")
    assert not page.js("!!document.querySelector('.gw-panel select')")
    page.js("document.querySelector('.gw-cap').focus()")
    page.click(".gw-cap")
    page.wait("document.querySelector('.dsx-field-popup [aria-selected=true]')")
    time.sleep(.25)
    assert page.js("document.documentElement.dataset.theme") == theme
    assert page.js("""(()=>{const m=document.querySelector('.dsx-field-popup'),r=m.getBoundingClientRect(),
        e=m.querySelector('[aria-selected=true]'),s=getComputedStyle(e), a=e.getBoundingClientRect();
      return r.top>=0 && r.left>=0 && r.right<=innerWidth && r.bottom<=innerHeight &&
        m.innerText.includes('更多指标') && m.innerText.includes('关键词搜索量') &&
        s.backgroundColor!=='rgba(0, 0, 0, 0)' && m.contains(document.elementFromPoint(a.x+14,a.y+12)) &&
        m.querySelector('.dsx-field-list').scrollWidth<=m.clientWidth &&
        (innerWidth>680 || (a.height>=44 && r.bottom>=innerHeight-25));
    })()""")
    for key in ["ArrowDown", "Enter"]:
        page.call("Input.dispatchKeyEvent", type="keyDown", key=key)
        page.call("Input.dispatchKeyEvent", type="keyUp", key=key)
    page.wait("document.querySelector('.gw-cap').value==='search_volume'")
    assert page.js("document.activeElement.matches('.gw-cap') && !window.__gateway")
    enter(page, ".gw-source", "sorftime")
    page.click(".gw-site")
    page.call("Input.dispatchKeyEvent", type="keyDown", key="Escape")
    page.wait("!document.querySelector('.dsx-field-popup')")
    assert page.js("document.querySelector('.gw-site').value==='US' && !window.__gateway")
    page.click(".gw-cap")
    page.wait("document.querySelectorAll('.dsx-field-popup [role=option]').length===15")
    page.js("document.querySelector('.dsx-field-popup [role=option]:last-child').scrollIntoView({block:'nearest'})")
    time.sleep(.25)
    assert page.js("""(()=>{const e=document.querySelector('.dsx-field-popup [role=option]:last-child');
        const r=e.getBoundingClientRect();return e.contains(document.elementFromPoint(r.left+25,r.top+r.height/2))})()""")
    page.click('.dsx-field-popup [value="home_market_sales_series"]')
    page.wait("document.querySelector('.gw-cap').value==='home_market_sales_series'")
    assert page.js("!window.__gateway && !document.querySelector('.dsx-field-popup')")
    assert not page.errors, page.errors


def test_warehouse_extra_source_menu(page):
    page.goto("/warehouse", 320, theme="zhumo-light", height=568)
    enter(page, ".gw-site", "SA")
    assert page.js("""(()=>{let e=document.querySelector('.gw-site .dsx-picker-label');
        return e.textContent==='沙特阿拉伯' && e.scrollWidth<=e.clientWidth+1})()""")
    page.click(".gw-tab-connect")
    page.click(".gw-more button.dsx-btn:not(.gw-bridge-tab)")
    page.click(".cds .hs-save-btn")
    page.click(".cds-adv-hd button")
    enter(page, ".cds-auth", "header")
    page.wait("document.querySelector('.cds-adv input[placeholder=X-API-Key]')")
    assert page.js("!document.querySelector('.gw-panel select,.gw-panel datalist') && !window.__gateway")
    assert not page.errors, page.errors


def test_launch_small_screen(page):
    page.goto("/bots", 320, "&tab=employees", theme="zhumo-light", height=568)
    page.click(".bw-staff-launch")
    page.wait("document.querySelector('.bw-up-examples')")
    time.sleep(.35)
    assert page.js("""(()=>{const button=document.querySelector('.bw-staff-create'),b=button.getBoundingClientRect();
        return b.bottom<innerHeight && button.contains(document.elementFromPoint(b.right-15,b.bottom-8))})()""")
    enter(page, ".bw-up-site", "AU")
    assert page.js("""(()=>{let e=document.querySelector('.bw-up-site .dsx-picker-label');
        return e.textContent==='澳大利亚' && e.scrollWidth<=e.clientWidth+1 && !window.__launch})()""")
    assert not page.errors, page.errors


def test_launch_empty_and_example(page):
    page.goto("/bots", 390, "&tab=employees&specDemo=empty", theme="zhumo-light", height=844)
    page.click(".bw-staff-launch")
    page.wait("document.querySelector('.bw-staff-query')")
    assert page.js("!document.querySelector('.bw-up-modes, .bw-up select') && !window.__launch")
    page.click(".bw-up-examples button")
    page.wait("document.querySelector('.bw-staff-agree')")
    assert page.js("""document.querySelector('.bw-staff-query').value==='travel organizer' &&
      document.querySelector('.bw-staff-create').disabled && !window.__launch &&
      document.querySelector('.bw-staff-create').getBoundingClientRect().bottom<innerHeight-90""")
    page.click(".bw-staff-agree")
    enter(page, ".bw-up-site", "DE")
    page.wait("document.querySelector('.bw-staff-agree') && !document.querySelector('.bw-staff-agree').checked")
    assert page.js("!window.__launch && document.querySelector('.bw-staff-create').disabled")
    page.click(".bw-up-output summary")
    enter(page, ".bw-up-output .cmx-grid input", "4")
    page.wait("document.querySelector('.bw-up-output [role=alert]')")
    assert not page.errors, page.errors


def test_launch_report_handoff(page):
    page.goto("/tools", 1440, "&specReport=abc123de4567")
    page.wait("document.querySelector('[data-tool=spec] .ins-head-acts')")
    assert page.js("document.querySelector('[data-tool=spec] .ins-report').innerText.includes('收纳包')")
    page.click("[data-tool=spec] .ins-head-acts button:nth-child(2)")
    page.wait("document.querySelector('.bw-up-preview')")
    assert page.js("""document.querySelector('.bw-up-preview').innerText.includes('travel organizer') &&
        new URL(document.querySelector('.bw-up-preview a').href).searchParams.get('specReport')==='abc123de4567' &&
        !window.__launch""")
    page.click(".bw-staff-create")
    page.wait("document.querySelector('.bw-staff-choice')")
    assert page.js("window.__launch.report_id==='abc123de4567' && !window.__launch.query")
    assert not page.errors, page.errors


@pytest.mark.parametrize("spec,report", [("broken", "abc123de4567"), ("empty", "123400000000")])
def test_launch_unusable_report_never_substitutes(page, spec, report):
    page.goto("/bots", 390, "&tab=employees&specDemo="+spec+"&report="+report)
    page.wait("document.querySelector('.bw-staff-start [role=alert]')")
    assert page.js("!document.querySelector('.bw-staff-create') && !window.__launch")
    if spec == "broken":
        page.click(".bw-up-preview button")
        page.wait("document.querySelector('.bw-staff-query')?.value==='travel organizer'")
        assert page.js("!window.__launch && document.querySelector('.bw-staff-create').disabled")
    assert not page.errors, page.errors


def test_launch_slow_report_switch(page):
    page.goto("/bots", 1440, "&tab=employees&specDemo=slow&report=abc123de4567")
    page.wait("document.querySelector('.bw-staff-start [role=status]')")
    assert not page.js("!!document.querySelector('.bw-staff-create')")
    page.click(".bw-up-report-head button")
    page.click('.bw-staff-report[value="bcd234ef5678"]')
    page.wait("document.querySelector('.bw-up-preview')?.innerText.includes('Wasserkocher')")
    time.sleep(1)
    assert page.js("!window.__launch && document.querySelector('.bw-up-preview').innerText.includes('德国站')")
    page.click(".bw-staff-create")
    page.wait("window.__launch?.report_id==='bcd234ef5678'")
    assert not page.errors, page.errors


def test_launch_without_source_can_still_reuse(page):
    page.goto("/bots", 390, "&tab=employees&specDemo=missing")
    page.click(".bw-staff-launch")
    page.wait("document.querySelector('.bw-up-cost a')?.hash==='#conn:market'")
    assert page.js("document.querySelector('.bw-staff-create').disabled")
    page.click(".bw-up-modes button:last-child")
    page.click(".bw-staff-report")
    page.wait("document.querySelector('.bw-staff-create:enabled')")
    assert page.js("!window.__launch && !document.querySelector('.bw-staff-agree')")
    assert not page.errors, page.errors


@pytest.mark.parametrize("width", [390, 1440])
def test_website_login_navigation_refresh_without_duplicate_cancel(page, width):
    page.goto("/warehouse", width, "&gw=new")
    page.wait("document.querySelector('.gw-signin')")
    page.js("""window.__screenStub=body=>({
        native:false, domain:'example.test',id:'sample',pending:body.action==='start',
        ready:body.action==='view' && !!window.__websiteReady
    })""")
    enter(page, ".gw-input", "B0TESTA123")
    page.click(".gw-signin")
    page.wait("document.querySelector('.gw-login [role=status]')?.textContent.includes('无需重复提交')")
    page.capture("refresh-login-"+str(width),".gw-login")
    page.js("window.__websiteReady=true")
    page.wait("document.querySelector('.gw-approve')")
    page.click(".app-dialog-close")
    page.wait("window.__logins.includes('cancel')")
    assert page.js("window.__logins.filter(a=>a==='start').length===1 && window.__logins.filter(a=>a==='cancel').length===1")
    assert page.js("!window.__logins.includes('approve') && !window.__gateway && document.querySelector('.gw-input').value==='B0TESTA123'")
    assert not page.errors, page.errors


@pytest.mark.parametrize("width", [320, 390, 1440])
def test_website_login_approve_resumes_same_window(page, width):
    page.goto("/store", width, "&gw=new")
    page.wait("document.querySelector('.stp-login')")
    page.js("""window.__screenStub=body=>{
        if(body.action==='approve'){
            window.__resume=true;
            throw Object.assign(new Error('waiting'),{isAxiosError:true,response:{status:409,data:{resume:true}}});
        }
        if(body.action==='view' && window.__resume){
            if(body.id!=='sample' || body.events.length)throw new Error('wrong window or replay');
            if(window.__confirmed)window.__screenStub=undefined;
            return {native:false,domain:'example.test',id:'sample',ready:!!window.__confirmed};
        }
        return {native:false,domain:'example.test',id:'sample',ready:body.action==='view'};
    }""")
    page.click(".stp-login")
    page.wait("document.querySelector('.gw-approve')")
    page.click(".gw-login details summary")
    assert page.js("document.querySelector('.gw-login details').innerText.includes('访问间隔') && !document.querySelector('.gw-login input[type=number]')")
    page.click(".gw-approve")
    page.wait("document.querySelector('.gw-login small')?.textContent.includes('已保留原窗口')")
    assert page.js("!window.__shopReads && !document.querySelector('.gw-approve')")
    page.js("window.__confirmed=true")
    page.wait("document.querySelector('.gw-login h3')?.textContent.includes('再次授权')")
    page.capture("resume-login-"+str(width),".gw-login")
    assert page.js("!window.__shopReads && document.querySelector('.gw-login').innerText.includes('不设每日次数上限')")
    assert page.js("window.__logins.filter(a=>a==='approve').length===1")
    page.click(".gw-approve")
    page.wait("document.body.innerText.includes('本机授权已开启 · 网站会话待验证') && document.body.innerText.includes('广告销售额') && !document.body.innerText.includes('领星 · 已连接')")
    assert page.js("!window.__shopReads && window.__logins.filter(a=>a==='start').length===1")
    assert page.js("window.__refreshCommands.some(c=>c.scope==='campaign_7d' && c.action==='ensure')")
    assert page.js("window.__logins.filter(a=>a==='approve').length===2 && !window.__logins.includes('cancel')")
    assert not page.errors, page.errors


@pytest.mark.parametrize("tab,width", [("market",390), ("market",1440), ("competitor",1440),
                                       ("keyword",390), ("own",390), ("listing",390)])
def test_direct_refresh(page, tab, width):
    box=".stp-drill .wref" if tab=="listing" else ".wref"
    if tab == "listing":
        page.goto("/store",width,"&gw=shop&source=web&tab=inventory&view=listing")
    else:
        page.goto("/dashboard",width,"&gw=direct&tab="+tab)
        page.click(".dsx-picker[title=选择数据源]")
        item="[...document.querySelectorAll('.dsx-menu-item')].find(e=>e.innerText.includes('本机数据仓 · 卖家精灵'))"
        page.wait(item)
        page.js(item+".click()")
    page.wait(f"document.querySelector('{box} .wref-clock:enabled')")
    assert page.js("!window.__gateway && !window.__shopReads")
    assert page.js(f"window.__refreshCommands.some(c=>c.scope==='{tab}') && __refreshCommands.every(c=>c.action==='ensure')")
    if tab == "market":
        page.wait("document.querySelectorAll('.mt .trend-pair .lc-svg').length===4")
        assert page.js("window.__refreshCommands[0].query==='wireless earbuds' && document.querySelector('.cw-top').innerText.includes('B0DEMO0002')")
        page.click(".mt-chip:nth-child(2) .mt-chip-name")
        page.wait("window.__refreshCommands.at(-1).query==='yoga mat' && document.querySelector('.cw-resolved')?.innerText.includes('yoga mat')")
        assert page.js("document.querySelector('.mt').innerText.includes('榜内父体近 30 天销量')")
    page.click(box+" .wref-clock")
    enter(page,".wref-edit input","07:45")
    page.capture("refresh-"+tab+str(width),box)
    page.click(".wref-save")
    page.wait(f"document.querySelector('{box} .wref-clock')?.innerText.includes('07:45')")
    assert page.js(f"""window.__refreshCommands.at(-1).scope==='{tab}'&&__refreshCommands.at(-1).action==='enable'&&
        __refreshCommands.at(-1).zone===Intl.DateTimeFormat().resolvedOptions().timeZone""")
    page.click(box+" .wref-clock")
    page.click(".wref-off")
    page.wait(f"window.__refreshCommands.at(-1).action==='disable' && document.querySelector('{box} .wref-clock:enabled')")
    if tab not in ("listing","market"):
        page.click(".wref-run")
        page.wait("window.__refreshCommands.at(-1).action==='run'")
    if tab=="competitor":
        page.click(".amx-icon[aria-label=刷新]")
        page.wait("window.__gateway?.workbench")
        assert page.js("window.__gateway.force && __gateway.manual && __gateway.source==='web:sellersprite'")
    assert not page.errors, page.errors


def test_direct_selection_and_details(page):
    page.goto("/warehouse",390,"&gw=direct")
    enter(page,".gw-source","web:sellersprite")
    enter(page,".gw-input","B0DEMO0900")
    page.click(".gw-fetch")
    page.wait("document.querySelector('.gw-result')?.innerText.includes('父体销量')")
    page.capture("direct-metrics",".gw-result")
    assert page.js("['1,345 件','41,700','至少 200 件','桌面阅读灯','B0DEMO0002'].every(v=>document.querySelector('.gw-result').innerText.includes(v))")
    page.js("localStorage.setItem('ivyea-ops-data-source','web:sellersprite')")
    page.goto("/tools",390,"&gw=direct")
    page.wait("document.querySelector('#selection .sel-src-notes')?.innerText.includes('父体销量去重')")
    assert page.js("!document.querySelector('#selection .sel-src-tag') && !window.__gateway")
    assert not page.errors,page.errors


def test_terminal_touch_scrollback_and_tui(page):
    page.call("Emulation.setTouchEmulationEnabled", enabled=True, maxTouchPoints=2)
    page.call("Page.addScriptToEvaluateOnNewDocument", source=r"""
        localStorage.setItem('ivyea-ops-terminal-current-session','s-1');
        const Native = window.WebSocket;
        window.written=[];
        window.WebSocket = class extends Native {
          constructor(url, ...args) {
            if(!url.includes('/api/terminal/live/')){ super(url,...args); return; }
            const ws={readyState:1,send(line){const m=JSON.parse(line);if(m.type==='input')window.written.push(m.data)},
              close(){this.readyState=3},output(data){this.onmessage({data:JSON.stringify({type:'output',data})})}};
            setTimeout(()=>{window.live=ws;ws.onopen()},100);
            return ws;
          }
        };
    """)
    page.goto("/terminal",390, height=844)
    page.wait("window.live && document.querySelector('.cli-host .xterm-screen')?.clientHeight>60")
    page.js(r"live.output('line of history\r\n'.repeat(220))")
    top="document.querySelector('.cli-host .xterm-viewport').scrollTop"
    page.wait(top+">100")
    time.sleep(.3)
    x,y=page.js("""(()=>{const r=document.querySelector('.cli-host .xterm-screen').getBoundingClientRect();
        return [r.x+r.width/2,r.y+r.height/2]})()""")
    def swipe(d):
        for i in range(39):
            page.call('Input.dispatchTouchEvent',type='touchMove' if i else 'touchStart',
                      touchPoints=[{"x":x,"y":y+i*d}])
        page.call('Input.dispatchTouchEvent',type='touchEnd',touchPoints=[])
        time.sleep(.12)
    start=page.js(top)
    swipe(3)
    assert page.js(top)<start and not page.js("written.length")
    page.js(r"live.output('\x1b[?1049h\x1b[?1003h\x1b[?1006h\x1b[HFull screen')")
    page.wait("document.querySelector('.cli-host .enable-mouse-events')")
    swipe(3)
    swipe(-3)
    data=page.js("written.join('')")
    assert "[<64;" in data and "[<65;" in data and ";1;1M" not in data, data
    assert not page.errors,page.errors


@pytest.mark.parametrize("width", [390,1440])
def test_bi_shared_source(page,width):
    page.goto("/bi",width,"&source=web&gw=shop")
    page.wait("document.querySelector('.bi-hero-num') && document.querySelector('.wref-run:enabled')")
    assert page.js("""document.querySelector('.stp-source button:first-child.on') &&
        !window.__storeApis && __biCalls.every(v=>v.source==='web' && v.revision) &&
        __refreshCommands.some(v=>v.scope==='performance' && v.action==='ensure' && v.query.endsWith('/1'))""")
    assert page.js("""!document.querySelector('.bi-hero-delta') &&
        !document.body.innerText.includes('拉动最多') && !document.body.innerText.includes('销售额环比') &&
        !document.body.innerText.includes('已确认 30/30 天') && document.body.innerText.includes('已确认 29/30 天')""")
    page.capture("bi-web-"+str(width),".bi-page .dsx-title")
    page.click(".dsx-tabs button:last-child")
    page.wait("window.__biCalls.some(v=>v.path==='/bi/table' && v.revision)")
    page.click('.bi-scroll a[href^="/asin/"]')
    page.wait("window.__asinSource==='web' && document.body.innerText.includes('我的库存与利润 · 本机账号')")
    assert page.js("""window.__asinMarketplace==='US' && new URLSearchParams(location.search).get('marketplace')==='US'
        && document.body.innerText.includes('我的库存与利润 · 本机账号 · US')""")
    page.js("history.back()")
    page.wait("location.pathname==='/bi' && document.querySelector('.stp-source button:first-child.on')")
    page.click(".stp-source button:last-child")
    page.wait("window.__biCalls.some(v=>v.path==='/bi/status'&&!v.revision)")
    page.wait("""document.querySelector('.stp-source button:last-child.on') &&
        document.querySelector('.dsx-tabs button:last-child[aria-selected=true]') &&
        !document.querySelector('.wref-run') && __biCalls.some(v=>v.path==='/bi/table'&&!v.revision)""")
    page.capture("bi-api-"+str(width),".bi-page .dsx-title")
    page.goto("/store",width,"&gw=shop&tab=profit")
    page.wait("document.querySelector('.stp-source button:last-child.on')")
    page.click(".stp-source button:first-child")
    page.wait("document.querySelector('.stp-source button:first-child.on') && document.querySelector('.wref-clock')")
    page.goto("/bi",width,"&gw=shop")
    page.wait("document.querySelector('.bi-hero-num') && document.querySelector('.wref-clock:enabled')")
    assert page.js("!window.__storeApis && __biCalls.every(v=>v.source==='web' && v.revision)")
    page.click(".wref-clock")
    page.click(".wref-save")
    page.wait("window.__refreshCommands.some(v=>v.action==='enable' && v.scope==='performance')")
    page.click(".wref-run:enabled")
    page.wait("window.__refreshCommands.some(v=>v.action==='run' && v.scope==='performance' && v.query.endsWith('/1'))")
    assert not page.errors,page.errors


def test_bi_shared_signed_out(page):
    page.goto("/bi",390,"&source=web&gw=new&slowOps=1")
    page.wait("document.querySelector('.stp-login')")
    assert page.js("!window.__biCalls && !window.__storeApis && !window.__logins")
    page.click(".stp-login")
    page.click(".gw-approve")
    page.wait("document.querySelector('.bi-hero-num')")
    assert page.js("!window.__storeApis && __biCalls.every(v=>v.source==='web' && v.revision)")
    assert not page.errors,page.errors


def test_bi_shared_empty_switch_and_config(page):
    page.goto("/store",390,"&source=web&tab=profit&gw=shop")
    page.wait("document.querySelector('.wref-run:enabled') && !location.search.includes('source=')")
    page.js("window.__biEmpty=true")
    page.click('.topbar button[aria-label="打开侧边栏"]')
    page.click('a[href="/bi"]')
    page.wait("document.body.innerText.includes('所选日期暂无产品表现') && document.querySelector('.wref-clock:enabled')")
    assert page.js("!window.__storeApis && !document.querySelector('.bi-hero-num')")
    page.capture("bi-local-empty",".bi-page .dsx-title")
    page.js("window.__biEmpty=false")
    page.click(".stp-source button:last-child")
    page.wait("document.querySelector('.stp-source button:last-child.on')")
    page.click(".stp-source button:first-child")
    page.wait("document.querySelector('.bi-hero-num') && document.querySelector('.wref-clock:enabled')")
    assert page.js("window.__biCalls.filter(c=>c.path==='/bi/overview').every(c=>c.source==='web') && !document.body.innerText.includes('数据到 11-28')")
    page.js("sessionStorage.setItem('fixture-source','api');localStorage.setItem('ivyea-ops-store-source:admin','api');window.dispatchEvent(new StorageEvent('storage',{key:'ivyea-ops-store-source:admin',newValue:'api'}))")
    page.wait("document.querySelector('.stp-source button:last-child.on') && !document.querySelector('.wref-run')")
    page.js("history.back()")
    # history.back 会先更新地址，旧的经营分析和店铺页均有 .stp-source，等待店铺页真实挂载。
    page.wait("location.pathname==='/store' && document.querySelector('[data-tour=home-ops-status] .stp-source button:last-child.on')")
    page.click("[data-tour=home-ops-status] .stp-source button:first-child")
    page.wait("document.querySelector('.stp-source button:first-child.on') && document.querySelector('.wref-clock')")
    page.goto("/store",390,"&gw=shop&panel=config&tab=profit")
    page.click(".app-dialog-close")
    page.wait("document.querySelector('.stp-source button:first-child.on') && document.querySelector('.wref-clock')")
    assert not page.errors,page.errors


@pytest.mark.parametrize("width",[390,1440])
def test_keyword_strategy_to_website(page,width):
    page.goto("/keywords",width,"&gw=shop&kwdemo=1")
    page.click(".rh-row")
    page.wait("[...document.querySelectorAll('button')].some(b=>b.innerText.includes('通过领星创建广告活动'))")
    page.js("[...document.querySelectorAll('button')].find(b=>b.innerText.includes('通过领星创建广告活动')).click()")
    page.wait("document.querySelectorAll('.wop-target').length===2")
    assert page.js("document.querySelector('.wop-target input').value==='reading light' && document.querySelectorAll('.wop-target select')[1].value==='否定精准'")
    page.js("""(()=>{let e=document.querySelector('.wop-grid select');e.value='1';e.dispatchEvent(new Event('change',{bubbles:true}));
    let i=document.querySelector('.wop-grid input[type=number]'); Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(i,'12');
    i.dispatchEvent(new Event('input',{bubbles:true}))})()""")
    page.wait("[...document.querySelectorAll('button:enabled')].some(b=>b.innerText.includes('生成本组领星工单'))")
    page.capture("strategy-campaign-"+str(width),".wop-grid")
    page.js("[...document.querySelectorAll('button')].find(b=>b.innerText.includes('生成本组领星工单')).click()")
    page.wait("document.querySelector('.wop-check')")
    assert page.js("window.__draft?.payload.msku==='BAG-INK-L' && __draft.payload.campaign.budget==='12' && document.querySelector('.wop .wop-check').closest('section').querySelector('button.primary').disabled")
    page.capture("strategy-review-"+str(width),".wop-info")
    assert not page.errors,page.errors


@pytest.mark.parametrize("width", [320,390,1440])
def test_data_health_page(page,width):
    page.goto("/warehouse%3Ftab%3Dhealth",width,theme="zhumo-light",height=740)
    page.wait("document.querySelectorAll('.gw-datasets article').length===2")
    assert page.js("document.querySelector('.gw-health').innerText.includes('缺失或待确认的日期')")
    page.click(".gw-health details summary")
    page.capture("data-health-"+str(width),".gw-health")
    assert page.js("!window.__shopReads && !window.__refreshCommands")
    assert not page.errors,page.errors


@pytest.mark.parametrize("width",[320,390,1440])
def test_save_image_without_float_interception(page,width):
    page.goto("/hub-settings%23image",width,theme="zhumo-light",height=860)
    page.wait("document.querySelector('#image .hsf-hd')")
    page.js("if(!document.querySelector('#image .imgsrc-box'))document.querySelector('#image .hsf-hd').click()")
    page.wait("document.querySelector('#image .imgsrc-box')")
    save = "[...document.querySelectorAll('#image button')].find(b=>b.innerText.trim()==='保存')"
    page.wait(save)
    page.js("document.fonts.ready.then(()=>true)")
    time.sleep(.8)
    for y in (786,830,540):
        page.js("(()=>{let r=("+save+").getBoundingClientRect();document.querySelector('.content').scrollTop+=r.y+r.height/2-"+str(y)+"})()")
        time.sleep(.55)
        hit = page.js("(()=>{let e="+save+""",r=e.getBoundingClientRect(),t=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);
            return [e.contains(t),r.x,r.y,e.disabled,getComputedStyle(e).pointerEvents,t?.tagName,t?.className,
              [...document.querySelectorAll('.qfab,.ivyea-agent-fab')].map(b=>[b.getBoundingClientRect().top,!!b.closest('[data-yield-control]')])]})()""")
        print(width,y,hit)
        (page.folder/f"save-{width}-{y}.png").write_bytes(base64.b64decode(page.call("Page.captureScreenshot",format="png")["data"]))
        assert hit[0],hit
        assert page.js("(()=>{let e="+save+""",r=e.getBoundingClientRect(),x=r.x+r.width/2,y=r.y+r.height/2;
          return [0,1,2].every(()=>e.contains(document.elementFromPoint(x,y)))&&
            [...document.querySelectorAll('.ivyea-agent-fab,.fab-acc-item')].every(b=>{
              const a=b.getBoundingClientRect();
              return x<a.left || x>a.right || y<a.top || y>a.bottom || getComputedStyle(b).opacity==='0'
            })})()""")
    assert not page.errors,page.errors


@pytest.mark.parametrize("route",["bots","automation","approvals","capabilities","hub-settings"])
def test_member_without_access_keeps_public_pages(page,route):
    page.goto("/"+route,390,"&as=user")
    page.wait("location.pathname==='/dashboard' && document.querySelector('.content')")
    assert page.js("!document.querySelector('.bx-composer,.auto-list,.gw-node')")
    assert not page.errors,page.errors


def test_store_preference_beats_another_device_and_failed_lookup(page):
    page.goto("/store",390,"&gw=shop&source=api")
    page.wait("document.querySelector('.stp-source button:last-child.on')")
    page.js("localStorage.setItem('ivyea-ops-store-source:admin','api');sessionStorage.setItem('fixture-source','web')")
    page.goto("/bi",390,"&gw=shop&prefError=1")
    page.wait("document.body.innerText.includes('未能核实店铺来源')")
    assert page.js("!window.__storeApis && !window.__biCalls && !window.__refreshCommands")
    page.js("window.__prefError=false")
    page.click('.cmx-box[role="alert"] button')
    page.wait("document.querySelector('.bi-hero-num')")
    assert page.js("__biCalls.every(v=>v.source==='web') && !window.__storeApis")
    page.goto("/bi",390,"&gw=shop&source=api")
    page.wait("document.querySelector('.stp-source button:last-child.on')")
    assert page.js("sessionStorage.getItem('fixture-source')==='web'")


@pytest.mark.parametrize("width", [320, 390, 768, 1440])
def test_warehouse_grant_state_is_not_live_login(page, width):
    page.goto("/warehouse", width, "&gw=grants")
    page.click(".gw-tab-connect")
    page.wait("document.querySelectorAll('.gw-account').length===3")
    rows = page.js("[...document.querySelectorAll('.gw-account')].map(e=>e.innerText)")
    assert all("已连接" not in row for row in rows), rows
    assert "网页授权已保存" in rows[0] and "会话待验证" in rows[0]
    assert "官方接口已配置" in rows[1] and "网页授权已暂停" in rows[1] and "人工验证" in rows[1]
    assert "网页授权缺失" in rows[2]
    page.capture("grant-status-" + str(width), ".gw-accounts")
    page.click('[data-account="web:helium10"] .gw-manage summary')
    assert page.js("""!!document.querySelector('[data-account="web:helium10"] .gw-disable')""")
    assert page.js("!window.__logins && !window.__gatewayCalls")
    assert not page.errors, page.errors
