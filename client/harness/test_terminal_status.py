"""主终端读失败不可据此发起写入。全程使用离线适配器。"""
import pytest
import test_digital_employee as digital

capture_dir = digital.capture_dir
page = digital.page


@pytest.mark.parametrize("width", [390, 1440])
def test_unknown_legacy_status_does_not_allow_start(page, width):
    page.call("Page.addScriptToEvaluateOnNewDocument", source="""
        localStorage.setItem('ivyea-ops-terminal-current-session','__legacy_ttyd__')
    """)
    page.goto("/terminal", width, "&qaLegacy=1")
    page.wait("document.querySelector('.terminal-pane-wrap .terminal-empty')")
    start = """[...document.querySelectorAll('.terminal-main button,.terminal-mobile-sheet button')].filter(
        b=>/^(启动|停止)(服务|主终端)$/.test(b.textContent.trim())&&!b.disabled).map(b=>b.textContent.trim())"""
    assert not page.js(start), "状态获取失败时仍能启停"
    page.wait("document.querySelector('.terminal-empty')?.innerText.includes('状态未知')")
    if width < 760:
        page.click(".terminal-unified-chip:last-of-type")
        page.wait("document.querySelector('.terminal-mobile-sheet')")
        assert not page.js(start)
        page.click(".terminal-sheet-backdrop")
    page.js("window.__qaLegacyState='empty'")
    page.click(".terminal-empty button")
    page.wait("document.querySelector('.terminal-empty')?.innerText.includes('状态未知')")
    assert not page.js(start)
    page.js("window.__qaLegacyState='inactive'")
    page.click(".terminal-empty button")
    page.wait("document.querySelector('.terminal-empty')?.innerText.includes('未运行')")
    assert sorted(page.js(start)) == sorted(["启动服务", "启动主终端"])
    page.js("window.__qaLegacyState='active'")
    page.click(".terminal-inline-actions button")
    page.wait("document.querySelector('.terminal-legacy-frame')")
    assert page.js(start) == ["停止服务"]
    page.js("window.__qaLegacyState='offline'")
    page.click(".terminal-inline-actions button")
    page.wait("document.querySelector('.terminal-empty')?.innerText.includes('状态未知')")
    assert not page.js(start) and not page.js("window.__qaLegacyWrite")
    assert not page.errors


@pytest.mark.parametrize("width", [390, 1440])
def test_live_input_requires_open_unchanged_socket(page, width):
    # Only replace the synthetic session transport. Keep the Vite development socket untouched.
    page.call("Page.addScriptToEvaluateOnNewDocument", source="""
      Object.defineProperty(navigator, 'clipboard', {value:{readText:async()=> 'lamp-USD'}});
      window.terminalPeers=[];
      class Peer {
        constructor(){
          this.readyState=0;
          this.inputs=[];
          window.terminalPeers.push(this);
          setTimeout(()=>{this.readyState=1;this.onopen?.()},50);
        }
        send(raw) {
          const frame=JSON.parse(raw);
          if(frame.type==='input')this.inputs.push(frame.data);
        }
        close(){this.readyState=3;this.onclose?.()}
      }
      window.WebSocket=class extends WebSocket {
        constructor(url,...extra) {
          if(new URL(url,location.origin).pathname==='/api/terminal/live/s-1/ws')return new Peer();
          super(url,...extra);
        }
      };
    """)
    page.goto("/terminal", width)
    page.wait("document.querySelector('.terminal-live-pane .cli-status.live')")
    if width < 760:
        page.click(".xterm-mobile-tools .mobile-primary button:nth-child(3)")
        page.wait("document.querySelector('.xterm-mobile-shortcuts')")
    paste = '.terminal-live-pane button[title="从系统剪贴板粘贴到终端"]'
    message = "document.querySelector('.xterm-feedback')?.textContent"
    def press(active):
        page.click(paste)
        page.wait(message+" === "+("'已粘贴'" if active else "'终端未连接，请重连后再试'"))
        if width < 760:
            page.click(".xterm-mobile-shortcuts button")
            page.wait(message+" === "+("'已发送 Esc'" if active else "'终端未连接，请重连后再试'"))
    press(True)
    expected = ["lamp-USD"] + (["\x1b"] if width < 760 else [])
    assert page.js("terminalPeers[0].inputs")==expected
    page.js("terminalPeers[0].close()")
    page.wait("document.querySelector('.terminal-live-pane .cli-status.dead')")
    press(False)
    assert page.js("terminalPeers[0].inputs")==expected
    page.js("[...document.querySelectorAll('.terminal-live-pane button')].find(b=>b.innerText.includes('重连')).click()")
    page.wait("document.querySelector('.terminal-live-pane .cli-status.live')")
    press(True)
    assert page.js("terminalPeers.map(peer=>peer.inputs)")==[expected,expected]
    # A late clipboard result must never be delivered to a different connection.
    page.js("navigator.clipboard.readText=()=>new Promise(resolve=>{window.releaseText=resolve})")
    page.click(paste)
    page.wait("window.releaseText")
    page.js("terminalPeers[1].close()")
    page.wait("document.querySelector('.terminal-live-pane .cli-status.dead')")
    page.js("[...document.querySelectorAll('.terminal-live-pane button')].find(b=>b.innerText.includes('重连')).click()")
    page.wait("document.querySelector('.terminal-live-pane .cli-status.live')")
    page.js("releaseText('late clipboard')")
    page.wait(message+" === '终端连接已变化，请重新粘贴'")
    assert page.js("terminalPeers.map(peer=>peer.inputs)")==[expected,expected,[]]
    assert not page.errors
    # Even a late close/error from A cannot disconnect the active socket.
    page.js("terminalPeers[0].close(); terminalPeers[0].onerror()")
    page.js("new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(true))))")
    assert page.js("!!document.querySelector('.terminal-live-pane .cli-status.live')")
    assert not page.js("!!document.querySelector('.terminal-live-error')")
    page.js("navigator.clipboard.readText=async()=> 'qa-paste'")
    page.js("terminalPeers[2].send=()=>{throw new Error('offline')}")
    page.click(paste)
    page.wait(message+" === '发送失败，请检查终端连接'")
    assert page.js("terminalPeers[2].inputs")==[]
    assert not page.errors
