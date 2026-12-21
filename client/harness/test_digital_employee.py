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
def page(tmp_path_factory):
    if not shutil.which("google-chrome"):
        pytest.skip("需要本机 Chrome")
    try:
        with urllib.request.urlopen(ROOT, timeout=2) as r:
            assert "Ivyea · 验证台" in r.read().decode()
    except OSError:
        pytest.skip("先启动本机验证台")
    folder = tmp_path_factory.mktemp("employee")
    profile = folder / "profile"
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
            yield Page(ws, folder)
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
