"""真实工作台与模拟工作单。对照、摘选和另开不应启动任务。"""
import time
import pytest
import test_digital_employee as d

capture_dir = d.capture_dir
page = d.page


def snap(page, name):
    import base64
    time.sleep(.3)
    png = page.call("Page.captureScreenshot", format="png")["data"]
    (page.folder / (name + ".png")).write_bytes(base64.b64decode(png))
    assert page.js("""(() => {
        const r=document.querySelector('.bst-studio').getBoundingClientRect()
        return document.documentElement.scrollWidth<=innerWidth && r.left>=0 && r.right<=innerWidth+1 &&
          [...document.querySelectorAll('.bst-head button,.bst-source,.bst-toggle,.bst-grid,.bst-panel,.bst-reader,.bst-row')]
          .every(el=>el.scrollWidth<=el.clientWidth+1)
    })()""")


@pytest.mark.parametrize("width,height", [(1440,910),(1280,720),(390,823),(320,696)])
def test_studio_pair(page,width,height):
    page.goto("/bots",width,theme="zhumo-light" if width in [390,1440] else "ivy-light",height=height)
    page.wait("document.querySelector('.bst-body')",30)
    snap(page,"studio-"+str(width))
    page.click('.bst-row[data-id="m0000000002"]')
    page.wait("document.querySelector('.bst-read .bst-body') && document.querySelector('.bst-read h3')?.textContent.includes('机械键盘')")
    assert page.js("document.querySelector('.bst-compare').offsetWidth>0")
    page.js("""const body=document.querySelector('.bst-body'); const range=document.createRange();
      const node=body.querySelector('.md-p');range.selectNodeContents(node);
      const s=getSelection();s.removeAllRanges();s.addRange(range);
      window.__portion=s.toString().trim();window.__full=body.innerText""")
    page.click(".bst-cut")
    page.wait("document.querySelector('.bst-body').textContent===window.__portion")
    page.click(".bst-compare")
    page.wait("document.querySelector('.bst-pick')")
    assert page.js("""document.querySelector('.bst-row[data-id="m0000000002"]').disabled""")
    d.enter(page, ".bst-search input", "露营椅 00001")
    page.wait("document.querySelectorAll('.bst-row').length===1")
    page.click('.bst-row[data-id="m0000000001"]')
    page.wait("document.querySelectorAll('.bst-pair .bst-body').length===2")
    page.click(".bst-swap")
    page.wait("document.querySelector('.bst-A h3')?.textContent.includes('露营椅')")
    assert page.js("document.querySelector('.bst-B .bst-body').textContent===window.__portion")
    page.js("document.querySelector('.bst-studio').scrollIntoView({block:'start',behavior:'instant'})")
    if width < 500:
        assert page.js("""[...document.querySelectorAll('.bst-toggle button span')].every(el=>
            el.clientHeight <= parseFloat(getComputedStyle(el).lineHeight)+1)""")
        assert page.js("document.querySelector('.bst-A').offsetWidth>0 && !document.querySelector('.bst-B').offsetWidth")
        page.click(".bst-toggle button:last-child")
        page.wait("document.querySelector('.bst-B').offsetWidth>0 && !document.querySelector('.bst-A').offsetWidth")
    assert page.js("document.querySelectorAll('.bst-metric').length===4")
    page.click(".bst-B .bst-cut")
    page.wait("document.querySelector('.bst-B .bst-body').innerText===window.__full")
    if width < 500:
        page.click(".bst-toggle button:first-child")
        page.wait("document.querySelector('.bst-A').offsetWidth>0")
    snap(page,"pair-"+str(width))
    page.click(".bst-branch")
    page.wait("document.querySelectorAll('.bmc-source').length===2 && document.querySelector('.bx-composer textarea')?.value.includes('对照')")
    assert page.js("""!window.__managerBody && !window.__mission && !location.href.includes('露营椅') &&
        document.querySelectorAll('.bmc-source pre')[1].textContent.includes("30-60 美元") &&
        document.querySelector('.bmc-source a').getAttribute('href').includes('m0000000001')""")
    page.click(".bmc-source-remove")
    page.wait("document.querySelectorAll('.bmc-source').length===1")
    assert not page.errors, page.errors


def test_studio_loading_recovery_and_late_response(page):
    page.call("Page.addScriptToEvaluateOnNewDocument", source="window.__studioDelay='m0000000003'; window.__studioFail='m0000000002'")
    page.goto("/bots",1440)
    page.wait("document.querySelector('.bst-body')",30)
    page.click('.bst-row[data-id="m0000000003"]')
    page.wait("document.querySelector('.bst-panel [role=status]') && !document.querySelector('.bst-body')")
    page.click('.bst-row[data-id="m0000000002"]')
    page.wait("document.querySelector('.bst-panel [role=alert]') && document.querySelector('.bst-branch').disabled")
    page.js("window.__studioFail=''")
    page.click(".bst-panel [role=alert] button")
    page.wait("document.querySelector('.bst-body')")
    time.sleep(1.5)
    assert page.js("document.querySelector('.bst-panel').dataset.id==='m0000000002' && document.querySelector('.bst-source select').value==='report'")
    d.enter(page,".bst-search input","根本不存在的目标")
    page.wait("!document.querySelector('.bst-row') && !document.querySelector('.bst-branch')")
    page.click(".bst-empty button")
    page.wait("document.querySelector('.bst-body')")
    assert not page.errors, page.errors


def test_studio_empty(page):
    page.call("Page.addScriptToEvaluateOnNewDocument", source="window.__studioEmpty=true")
    page.goto("/bots",390)
    page.wait("document.querySelector('.bst-empty') && document.querySelector('.bx-composer')")
    assert not page.errors, page.errors
