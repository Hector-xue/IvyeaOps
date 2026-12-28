"""使用现有验证台，固定合成回补账本。"""
import pytest

import test_digital_employee as digital

capture_dir = digital.capture_dir
page = digital.page


@pytest.mark.parametrize("width", [390, 1440])
def test_lingxing_backfill_controls(page, width):
    page.call("Page.addScriptToEvaluateOnNewDocument", source="""
    let status="running";
    window.__metricSnapshot=(url,p,c)=>{
      if(url!=="/data-sources/backfill")return;
      const action=c.data&&JSON.parse(c.data).action;
      if(action)status=({pause:'paused',resume:'queued',cancel:'cancelled'})[action];
      return {revision:"demo",ready:true,currency:"USD",kinds:["performance","campaign_7d","fba","listing"],
        stores:[{sid:33,name:"合成店",country:"US"}],
        jobs:[{id:"demo",start:"2024-02-28",end:"2024-03-01",status,kinds:["performance"],
               done:1,skipped:1,failed:0,total:3,rows:7}],
        intervals:p.id?[{kind:"performance",sid:0,start:"2024-03-01",status:"done",rows:7}]:undefined};
    }
    """)
    page.goto("/warehouse%3Ftab%3Drecords", width)
    page.wait("document.querySelector('.gw-open-backfill')")
    page.click(".gw-open-backfill")
    page.wait("document.querySelector('.gw-backfill .gw-record')?.innerText.includes('已核对 2 / 3 批')")
    assert not page.js("document.documentElement.scrollWidth>innerWidth+1")
    page.capture(f"backfill-{width}", ".gw-backfill")
    page.click(".gw-backfill .gw-record .dsx-btn")
    page.wait("document.querySelector('.gw-backfill .gw-record')?.innerText.includes('已暂停')")
    page.click(".gw-backfill .gw-record .gw-text")
    page.wait("document.querySelector('.gw-backfill .cmx-results')?.innerText.includes('7 行')")
    page.click(".gw-backfill .cmx-nav button:last-child")
    page.wait("document.querySelector('.gw-backfill')?.innerText.includes('合成店')")
    assert not page.errors, page.errors
