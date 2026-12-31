"""Run against vite.harness.config.ts with the regular account menu and dialog."""

import pytest
import test_digital_employee as d

page = d.page
capture_dir = d.capture_dir


@pytest.mark.parametrize("width", [1440, 390, 320])
def test_limited_then_offline(page, width):
    page.goto("/console", width, "&ga=codex&longVersion=1", theme="zhumo-light", height=810)
    page.wait("document.querySelector('.sb-acct-sub')?.textContent.includes('37c3f689')")
    page.js("""window.checks=0;window.lastImport=null;window.finish=false;
      window.__metricSnapshot=async (url,params,cfg)=>{
        if(url==="/setup/update-info"){
          window.checks++;await new Promise(done=>setTimeout(done,400));
          return {current:"v1.14.4",latest:"",detail:"官网更新源暂不可用，GitHub 已限制当前网络的查询次数。",
           update_available:false,source:"",offline_import:true,platform_update_supported:true,
           retry_at:Math.ceil(Date.now()/1000)+1000};
        }
        if(url==="/setup/update/import"){
          window.lastImport=[cfg.data.name,cfg.headers.get("X-Ivyea-Manifest")];
          return {target:"v1.14.5"};
        }
        if(url==="/setup/update/progress") return {phase:window.finish?"downloaded":"downloading",
          verifying:true,source:"local",percent:99,target:"v1.14.5",downloaded:500,total:500};
        if(url==="/setup/update/install"){window.installed=params.target;return {ok:true};}
        if(url==="/health")return {version:window.ready?"v1.14.5":"v1.14.4"};
      }""")
    if width < 900:
        page.click('[aria-label="打开侧边栏"]')
        page.wait("document.querySelector('.sb').getBoundingClientRect().left >= -0.1")
    page.click(".sb-acct")
    page.wait("document.querySelector('.sb-menu-import')")
    if width > 900:
        assert page.js("""(()=>{const sb=document.querySelector('.sb'), r=sb.querySelector('.sb-resizer');
            return r.getBoundingClientRect().right<=sb.getBoundingClientRect().right && r.clientWidth===5;})()""")
    page.click(".sb-menu-version")
    page.wait("document.querySelector('.ops-update-error')?.innerText.includes('本机时间')")
    page.capture("limit-" + str(width), ".app-dialog")
    page.click(".ops-update-buttons button:not(.ops-update-main)")
    page.capture("import-" + str(width), ".app-dialog")
    assert page.js("document.querySelector('.ops-update-main').disabled")
    page.js("""(()=>{const dt=new DataTransfer(), field=document.querySelector('.ops-update input');
      dt.items.add(new File(['zip'],'IvyeaOps-Windows-x64-v1.14.5.zip'));
      dt.items.add(new File(['{"tag":"v1.14.5"}'],'IvyeaOps-v1.14.5.json'));
      field.files=dt.files;field.dispatchEvent(new Event("change",{bubbles:true}))})()""")
    page.capture("chosen-" + str(width), ".app-dialog")
    page.click(".ops-update-main")
    page.wait("document.querySelector('.ops-update')?.innerText.includes('校验并解压')")
    assert page.js("window.lastImport") == ["IvyeaOps-Windows-x64-v1.14.5.zip", '{"tag":"v1.14.5"}']
    assert page.js("window.checks") == 1
    page.js("window.finish=true")
    page.wait("window.installed==='v1.14.5'")
    page.js("window.ready=true")
    page.wait("document.querySelector('.ops-update')?.innerText.includes('已更新到')")
    assert not page.errors


def test_portal_download_and_fallback(page):
    page.goto("/console", 1440, "&ga=codex&longVersion=1", height=810)
    page.wait("document.querySelector('.sb-acct-sub')?.textContent.includes('37c3f689')")
    page.js("""window.requests=[];window.__metricSnapshot=(url,params)=>{
      if(url.startsWith('/setup/update')) window.requests.push(url);
      if(url==='/setup/update-info')return {current:'v1.14.4',latest:'v1.14.5',source:'ivyea',
        update_available:true,platform_update_supported:true,offline_import:true};
      if(url==='/setup/update/download')return {target:params.target};
      if(url==='/setup/update/progress')return {phase:'downloading',source:'github',percent:40,
        downloaded:40000000,total:100000000,target:'v1.14.5'};
    }""")
    page.click(".sb-acct")
    page.click(".sb-menu-version")
    page.wait("document.querySelector('.ops-update')?.innerText.includes('40%')")
    page.capture("fallback", ".app-dialog")
    assert page.js("document.querySelector('.ops-update').innerText.includes('GitHub')")
    assert page.js("window.requests.slice(0,3)") == [
        "/setup/update-info",
        "/setup/update/download",
        "/setup/update/progress",
    ]
    assert not page.errors
