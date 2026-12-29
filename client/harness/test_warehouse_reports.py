"""报表管理的合成页面回归，测试请求均由验证台截获。"""
import pytest
import test_digital_employee as digital

capture_dir = digital.capture_dir
page = digital.page

MOCK = """
window.steps=[];
window.grant="active";
let row={id:"demo",kind:"performance",currency:"USD",origin:"center",can_inspect:true,shops:["合成店铺"],
         status:"failed",filename:"合成店铺-产品表现.csv",start:"2024-02-29",end:"2024-02-29",
         detail:"待核实币种",bytes:1024,attempts:1,remote_id:"",imported:0,sha256:"0".repeat(64),
         updated:1709293200,generation:"已生成",download:"已保存",parse:"失败"};
window.__metricSnapshot=async (url,p,c)=>{
  const base="/data-sources/reports";
  if(!url.startsWith(base))return;
  if(url===base){
    if(window.grant==="denied")throw {response:{status:403,data:{detail:"权限待核实"}}};
    const items=p.q&&!row.shops.includes(p.q)?[]:[row];
    return {items,total:items.length,revision:"123456789abcdef0",enabled:window.grant==="active",
            grant_state:window.grant,storage_bytes:row.bytes};
  }
  const body=url===base+"/upload"?{action:"upload",revision:c.data.get("revision"),filename:c.data.get("file").name}:JSON.parse(c.data);
  window.steps.push(body);
  const done=body.action==="commit"||body.action==="retry";
  row={...row,detail:"",status:done?"imported":"ready",imported:done?19:0,parse:done?"完成":"待确认",
       preview:{...row,rows:20,duplicates:1,warnings:[],proof:"demo-proof"}};
  return row;
};
"""


@pytest.mark.parametrize("width", [390, 1440])
def test_reports_reparse_scope_and_permission(page, width):
    page.call("Page.addScriptToEvaluateOnNewDocument", source=MOCK)
    page.goto("/warehouse%3Ftab%3Dreports", width)
    page.wait("document.querySelector('.wr-inspect:enabled')")
    page.capture(f"report-{width}", ".wr-page")
    assert "待核实币种" in page.js("document.querySelector('.wr-record').innerText")
    page.click(".wr-inspect")
    page.click(".wr-preview")
    page.wait("document.querySelector('.wr-commit:enabled')")
    assert page.js("window.steps.map(x=>x.action)") == ["inspect"]
    assert "重复 1" in page.js("document.querySelector('.wr-result').innerText")
    # 预览后列表会复核账号。点击时重新检查按钮，避免两次浏览器调用之间进入等待态。
    page.wait("""(()=>{const b=document.querySelector('.wr-commit:enabled');
        if(!b)return false; b.click();return true;})()""")
    page.click(".confirm-ok-normal")
    page.wait("document.querySelector('.wr-record')?.innerText.includes('入库 19 行')")
    assert page.js("window.steps[1].proof==='demo-proof' && window.steps.every(x=>x.revision==='123456789abcdef0')")
    digital.enter(page,'.wr-filter input[type=search]', "没有此店")
    page.click(".wr-find")
    page.wait("document.querySelector('.wr-page').innerText.includes('没有符合条件')")
    page.js("window.grant='expired'")
    page.click(".wr-filter .gw-text")
    page.wait("document.querySelector('.wr-page').innerText.includes('登录过期') && document.querySelector('.wr-upload:disabled')")
    assert page.js("!!document.querySelector('.wr-record .wr-actions button:enabled')")
    page.js("window.grant='review'")
    page.click(".gw-reload")
    page.wait("document.querySelector('.wr-page')?.innerText.includes('权限待核对') && document.querySelector('.wr-upload:disabled')")
    assert page.js("""document.querySelector('.wr-record')?.innerText.includes('入库 19 行') &&
        !document.querySelector('.wr-actions button:enabled,.wr-result,.wr-page input[type=file]') &&
        window.steps.length===2""")
    page.js("window.grant='denied'")
    page.click(".gw-reload")
    page.wait("document.querySelector('.wr-page').innerText.includes('权限未通过核验')")
    assert page.js("!document.querySelector('.wr-record,.wr-result')")
    assert not page.errors, page.errors


def test_reports_upload_preview_only(page):
    page.call("Page.addScriptToEvaluateOnNewDocument", source=MOCK)
    page.goto("/warehouse", 390)
    page.click(".gw-tab-reports")
    page.click(".wr-upload:enabled")
    assert page.js("""document.querySelector('.wr-page a[href="/bi?source=web"]')?.innerText
        === '经营分析与每日刷新'""")
    page.wait("document.querySelector('.wr-page input[type=file]')")
    page.js("""(()=>{const input=document.querySelector('.wr-page input[type=file]'), d=new DataTransfer();
        d.items.add(new File(['synthetic'],'example.csv',{type:'text/csv'}));
        input.files=d.files; input.dispatchEvent(new Event('change',{bubbles:true})); })()""")
    page.click(".wr-preview:enabled")
    page.wait("document.querySelector('.wr-commit:enabled')")
    # 预览后列表会复核账号。点击时重新检查按钮，避免两次浏览器调用之间进入等待态。
    page.wait("""(()=>{const b=document.querySelector('.wr-commit:enabled');
        if(!b)return false; b.click();return true;})()""")
    page.wait("document.querySelector('.confirm-title')?.innerText==='确认导入这份报表？'")
    page.click(".confirm-foot .tbtn:first-child")
    page.wait("!document.querySelector('.confirm-card')")
    assert page.js("window.steps") == [{"action":"upload","revision":"123456789abcdef0","filename":"example.csv"}]
    assert not page.errors, page.errors
