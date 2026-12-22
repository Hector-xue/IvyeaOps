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
        self.ws.send(json.dumps(dict(id=self.i, method=method, params=params)))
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

    def goto(self, route, width, more=""):
        self.errors.clear()
        self.call("Emulation.setDeviceMetricsOverride", width=width, height=910, deviceScaleFactor=1,
                  mobile=width < 800, screenWidth=width, screenHeight=910)
        self.call("Page.navigate", url=ROOT + "/?r=" + route + "&t=ivy-light" + more)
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
            if file.exists():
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
    page.js(f"""(()=>{{let el=document.querySelector('{selector}');let desc=Object.getOwnPropertyDescriptor(
      Object.getPrototypeOf(el),'value');desc.set.call(el,{json.dumps(value)});
      el.dispatchEvent(new Event(el.tagName==='SELECT'?'change':'input',{{bubbles:true}}))}})()""")


@pytest.mark.parametrize("width,channel", [(390, "desk"), (1440, "sp"), (320, "sp")])
def test_publish(page, width, channel):
    page.goto("/listing", width, "&channel=" + channel)
    page.click(".lsx-step:last-child")
    page.wait("document.querySelector('.cmx-sku')")
    page.capture("publish-" + str(width), ".cmx-listing")
    assert page.js("""[...document.querySelectorAll('.cmx select')].every(e=>{
        const s=getComputedStyle(e);return e.clientHeight-parseFloat(s.paddingTop)-parseFloat(s.paddingBottom)
        >=parseFloat(s.fontSize)*1.2})""")
    if width < 600:
        assert page.js("document.querySelector('.cmx').clientWidth >= innerWidth-44")
    enter(page, ".cmx-sku", "W-18")
    enter(page, ".cmx-listing select", "edit")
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
    market = "[...document.querySelectorAll('.cnx-card')].find(el=>el.innerText.includes('市场数据'))"
    page.wait(market)
    page.js(market + ".click()")
    page.click("#market-gateway .hsf-hd")
    enter(page, ".gw-input", "B0TESTA123")
    assert page.js("document.querySelector('.gw-panel .cmx-checkbox input').checked")
    assert page.js("document.querySelector('.gw-source').options.length===2")
    page.click(".gw-search")
    page.wait("document.querySelector('.gw-result')?.innerText.includes('1234')")
    assert page.js("window.__gateway.cache_only && window.__gateway.source==='auto'")
    page.capture("gateway-"+str(width), ".gw-panel")
    page.click(".gw-member summary")
    enter(page, ".gw-member select", "n1")
    page.capture("grant-"+str(width), ".gw-member")
    assert page.js("document.querySelector('.gw-member .primary').disabled")
    page.click(".gw-member input[type=checkbox]")
    page.click(".gw-member .primary")
    page.wait("document.querySelector('.gw-source').options.length===3")
    enter(page, ".gw-source", "web:sellersprite")
    assert page.js("document.querySelector('.gw-panel .cmx-checkbox input').checked")
    page.click(".gw-panel .cmx-checkbox input")
    enter(page, ".gw-panel .cmx-grid label:nth-child(3) input", "CA")
    assert page.js("document.querySelector('.gw-search').disabled")
    enter(page, ".gw-panel .cmx-grid label:nth-child(3) input", "US")
    page.click(".gw-search")
    page.wait("document.querySelector('.gw-result')?.innerText.includes('卖家精灵网页')")
    assert page.js("window.__gateway.manual && !window.__gateway.cache_only && window.__gateway.source==='web:sellersprite'")
    page.click(".gw-member > button")
    page.wait("document.querySelector('.gw-source').value==='' && document.querySelector('.gw-search').disabled")
    enter(page, ".gw-cap", "search_volume")
    enter(page, ".gw-input", "travel bag")
    page.click(".gw-search")
    page.wait("document.querySelector('.gw-result')?.innerText.includes('7654')")
    assert page.js("window.__gateway.cache_only && window.__gateway.keyword==='travel bag'")
    assert not page.errors, page.errors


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
    page.click(".bw-staff-install")
    page.click(".bw-staff-check")
    page.wait("document.querySelector('.bw-staff')?.innerText.includes('2 个市场')")
    page.capture("team-" + str(width), ".bw-staff")
    page.click(".bw-staff-create")
    page.wait("document.querySelector('.bw-staff-choice')")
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
        a.pathname==='/store' && a.search==='?tab=tickets&focus=order'+i && a.innerText.includes('复核中'))""")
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
    page.click(".bw-staff-install")
    page.wait("document.querySelector('.bw-staff-check')")
    page.click(".bw-staff-start [aria-pressed=false]")
    enter(page, ".bw-staff-query", "travel organizer")
    page.click(".bw-staff-agree")
    page.wait("!document.querySelector('.bw-staff-create').disabled")
    enter(page, ".bw-staff-query", "travel bag")
    assert page.js("document.querySelector('.bw-staff-create').disabled")
    page.click(".bw-staff-agree")
    page.click(".bw-staff-create")
    page.wait("document.querySelector('.bw-staff-choice')")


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
