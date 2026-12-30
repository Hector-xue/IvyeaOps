"""真实设备页和提醒组件，事件来自隔离验证台的内存样本。"""
import time

import pytest

import test_digital_employee as digital

capture_dir = digital.capture_dir
page = digital.page


@pytest.mark.parametrize("width", [374, 1280])
def test_companion_alerts(page, width):
    page.goto("/devices", width, "&ga=codex&multiDesk=1", theme="zhumo-light", height=760)
    toggle = '.iav-alerts [aria-label="本机提醒"]'
    progress = '.iav-alerts [aria-label="进度节点"]'
    page.wait(f"document.querySelector('{toggle}')?.getAttribute('aria-checked')==='false'", 55)
    page.click(toggle)
    page.click(progress)
    page.wait(f"document.querySelector('{progress}')?.getAttribute('aria-checked')==='true'")
    page.capture("alerts-"+str(width), ".iav-alerts")
    assert page.js("""(()=>{
      const a=document.querySelector('.iav-alerts');
      return a.scrollWidth<=a.clientWidth+1 && a.getBoundingClientRect().right<=innerWidth+1
    })()""")
    page.wait("Object.keys(localStorage).some(k=>k.startsWith('ivyea.device-alerts.')&&k.endsWith(':desk'))")
    # 通过真实模块的公开快照接口模拟两台电脑的状态。没有直接改 DOM 或计时器。
    page.js("""(async()=>{
      const path=performance.getEntriesByType('resource').find(e=>e.name.includes('/companion/notifications/runtime.ts')).name
      const mod=await import(path)
      window.sample=(status,user='admin')=>mod.publishDeskSnapshot({
        nodes:[{id:'n1',name:'办公室电脑'}, {id:'n2',name:'第二台电脑'}],
        tasks:[{id:'t2',node_id:'n2',status,title:'示例任务'}],confirms:[]},user)
      window.sample('failed','other')
    })()""")
    time.sleep(.5)
    assert not page.js("!!document.querySelector('.iav-alert-banner')")
    # An inactive tab with browser notifications off must not claim a shared event.
    page.js("Object.defineProperty(document,'hidden',{configurable:true,value:true}); window.sample('running')")
    time.sleep(.5)
    assert not page.js("!!document.querySelector('.iav-alert-banner')")
    page.js("delete document.hidden; window.sample('running')")
    page.wait("document.querySelector('.iav-view')?.innerText.includes('第二台电脑')")
    page.click(".iav-dismiss")
    page.js("window.sample('running')")
    time.sleep(.5)
    assert not page.js("!!document.querySelector('.iav-alert-banner')")
    page.js("window.sample('failed')")
    page.wait("document.querySelector('.iav-view')?.innerText.includes('失败')")
    page.click(".iav-view")
    page.wait("location.pathname==='/devices' && location.search.includes('node=n2') && location.search.includes('task=t2')")
    page.click('.ivc-sheet [aria-label="关闭面板"]')
    page.click(toggle)
    page.wait(f"document.querySelector('{toggle}').getAttribute('aria-checked')==='false'")
    page.js("window.sample('expired')")
    time.sleep(.5)
    assert not page.js("!!document.querySelector('.iav-alert-banner')")
    assert not page.errors, page.errors
