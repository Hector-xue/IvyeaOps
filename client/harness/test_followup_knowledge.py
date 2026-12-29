"""Offline browser tests for knowledge governance, using the real route and synthetic receipts."""
import json
import os
from pathlib import Path
from urllib.parse import urlencode

import pytest
from playwright.sync_api import expect, sync_playwright

SETUP = r"""
window.calls=[];
window.interactions=[];
for(const name of ["click","change","input","touchend"]){
  document.addEventListener(name, e=>{
    const target=e.target.closest(".kg-root button,.kg-root summary,.kg-root select,.kg-root input,.kg-root textarea,.confirm-card button");
    if(!target)return;
    const r=target.getBoundingClientRect();
    interactions.push([name,e.isTrusted,target.tagName,target.dataset.testid||(target.innerText||"").slice(0,28),
      target.value||"",r.left,r.top,r.width,r.height]);
  },true);
}
window.items=["pending","approved"].map((review_status,i)=>({
  review_status,event_id:"e"+i,id:"src"+i,title:"合成事件"+i,diff:"-1\n+2",
  marketplaces:["DE"],locales:["de"],content_hash:"a".repeat(64)
}));
window.__metricSnapshot=async(path,q,cfg)=>{
  if(path==="/auth/me"&&new URLSearchParams(location.search).get("as")==="reader")
    return {username:"reader",role:"user",permissions:["brain"]};
  if(!path.startsWith("/ivyea-agent/knowledge/"))return;
  const key=path.slice("/ivyea-agent/knowledge/".length);
  const data=cfg?.data?JSON.parse(cfg.data):{};
  calls.push([key,q,cfg?.method,data]);
  if(key==="governance"){
    if(window.failGovernance)throw new Error("合成治理暂不可用");
    return {ok:true,healthy:false,
      summary:{pending_reviews:items.filter(x=>x.review_status==="pending").length,
        approved_not_published:items.filter(x=>x.review_status==="approved"&&!x.published).length,
        stale_cards:1,monitor_errors:1,conflicts:1},
      coverage:{summary:{covered:1,requirements:2,coverage_rate:0.5,gaps:1},requirements:[
        {domain:"退货",marketplace:"DE",status:"gap",card_ids:[]},
        {domain:"退货",marketplace:"US",status:"strong",card_ids:["u1"]}]},
      freshness:{summary:{card_freshness:{stale:1},monitor_status:{error:1}},
        sources:[{id:"迟到来源",status:"error",cadence_hours:24,last_error:"超时"}]},
      conflicts:[{id:"conflict1",level:"fail",reason_code:"SCOPE",reason:"站点冲突"}]};
  }
  if(key==="quality"&&!window.badQuality){
    const ok=!!window.qualityDone;
    window.qualityDone=true;
    return {ok,quality:{ok,summary:{cases:1,passed:Number(ok),pass_rate:Number(ok)},results:[
      {id:"Q1",query:"退货",domain:"政策",risk:"high",matched_ranks:{policy:ok?1:0},ok}]}};
  }
  if(key==="changes/review"){
    const item=items.find(x=>x.event_id===data.event_id);
    if(!item||!data.confirm)throw new Error("审核缺少确认");
    if(window.noReceipt)return {ok:true,reviewed:false};
    if(window.failRefresh)window.failGovernance=true;
    item.review_status=data.decision;
    return {ok:true,reviewed:true,review:{...data,identity_verified:true},
      knowledge_published:false,ready_for_import_draft:data.decision==="approved"};
  }
  if(key==="changes/apply"){
    const item=items.find(x=>x.event_id===data.event_id);
    if(!item||item.review_status!=="approved"||!data.confirm)throw new Error("发布缺少确认");
    item.published=true;
    item.published_card_id=data.new_card_id;
    return {ok:true,applied:true,result:{ok:true,applied:true,card:{id:data.new_card_id},indexes:window.indexError?{retrieval_error:"private_fixture"}:{}}};
  }
  if(key==="evidence/apply"){
    if(!data.confirm||!data.authorized||!data.rights_confirmed)throw new Error("证据缺少确认");
    if(!window.allowWrite)throw new Error("写入被拒");
    const row={id:"proof1",kind:data.kind,marketplace:data.marketplace,title:data.title,
      card_id:"user.card1",diagnostic:{ready_for_diagnosis:true}};
    window.rows=[row];
    return {ok:true,evidence:row,result:{ok:true,applied:true,card:{id:row.card_id}},raw_preserved:false};
  }
  if(key==="changes")return {ok:true,summary:{changes:items.length},
    changes:items.filter(x=>!q.status||q.status===x.review_status).map(x=>({...x}))};
  if(key.endsWith("/packet")){
    if(window.rejectPacket)throw new Error("审核包被拒");
    const id=q.card_id||"base";
    return {ok:true,packet:{target:{id,title:"目标"+id,body:"正文"+id},
      candidates:["base","second"].map(id=>({id,title:"目标"+id})),
      snapshot_chars:4,snapshot_excerpt:"合成来源"}};
  }
  if(key==="changes/draft")return {ok:true,draft_ready:true,draft:{diff:"+新正文"}};
  if(key==="evidence")return {ok:true,evidence:window.rows||[]};
  if(key==="evidence/draft"){
    if(window.hold)await new Promise(r=>window.release=r);
    return {ok:true,evidence:{id:"proof1",diagnostic:{ready_for_diagnosis:!!data.sku && !!data.record_type},
      redactions:{email:1}},draft:{diff:"+已脱敏"}};
  }
  if(key==="quality"&&window.badQuality)return {detail:"评测服务拒绝"};
};
"""


@pytest.fixture(scope="module")
def chromium():
    with sync_playwright() as driver:
        with driver.chromium.launch(channel="chrome") as browser:
            yield browser


@pytest.fixture
def page(chromium, request, tmp_path):
    width, role = getattr(request, "param", (1440, "admin"))
    p = chromium.new_page(viewport={"width": width, "height": 844}, has_touch=width < 800,
                          is_mobile=width < 800, service_workers="block")
    p.set_default_timeout(5000)
    errors = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    root = "http://127.0.0.1:5217/"
    p.route("**/*", lambda r: r.continue_() if r.request.url.startswith(root) else r.abort())
    p.add_init_script(r"""
    window.p5Routes=new Set();
    window.p5Hook=(_id,_name,fn)=>fn;
    window.touches=[];
    for(const t of ["click","input","change","touchstart","submit"]) addEventListener(t, e=>{
      if(!e.isTrusted)return;
      const el=e.target.closest?.("[data-p5],[data-p5c]");
      if(!el)return;
      const box=el.getBoundingClientRect();
      touches.push([el.dataset.p5||el.dataset.p5c,t,[box.x,box.y,box.width,box.height].map(Math.round)]);
    }, true);
    """)
    p.add_init_script(SETUP + ("\nwindow.failGovernance=true;" if request.node.name == "test_retry_governance" else ""))
    name = Path(os.environ.get("QA_BROWSER_OUT", tmp_path)) / request.node.name
    try:
        p.goto(root + "?" + urlencode({"r": "/brain?tab=governance", "t": "ivy-light", "as": role}))
        if request.node.name != "test_retry_governance":
            p.locator(".kg-root").wait_for()
        yield p
        assert not errors
        assert p.evaluate("document.documentElement.scrollWidth<=innerWidth+1")
    finally:
        record = p.evaluate("({touches,calls,interactions,body:document.body.innerText,width:innerWidth,scroll:document.documentElement.scrollWidth})")
        record["errors"] = errors
        record["scope"] = "local harness, synthetic service. Require passing JUnit case."
        Path(str(name) + ".json").write_text(json.dumps(record, ensure_ascii=False, indent=1))
        p.screenshot(path=str(name) + ".png", full_page=True)
        p.close()


def button(p, text):
    return p.get_by_role("button", name=text, exact=True)


def open_draft(p):
    p.get_by_test_id("knowledge-view-changes").click()
    p.locator(".kg-change-list button").filter(has_text="合成事件1").click()
    button(p, "加载审核包并生成草案").click()
    expect(p.locator(".kg-editor")).to_have_value("正文base")
    p.locator(".kg-editor").fill("新正文")
    button(p, "生成 diff").click()
    expect(p.locator(".kg-proposed-diff")).to_contain_text("+新正文")
    expect(button(p, "二次确认发布")).to_be_enabled()


@pytest.mark.parametrize("field", ["title", "new_id", "packet"])
def test_stale_change_preview(page, field):
    p = page
    open_draft(p)
    if field == "packet":
        p.evaluate("window.rejectPacket=true")
        p.locator(".kg-draft-fields select").select_option("second")
        expect(p.get_by_text("审核包被拒", exact=False)).to_be_visible()
    else:
        p.locator(".kg-draft-fields input").nth(int(field == "title")).fill("user.changed")
    expect(p.locator(".kg-proposed-diff")).to_have_count(0, timeout=1200)
    expect(p.locator(".kg-draft-zone button:enabled").filter(has_text="二次确认发布")).to_have_count(0)


def test_stale_evidence_preview(page):
    p = page
    p.get_by_test_id("knowledge-view-evidence").click()
    p.get_by_test_id("evidence-title").fill("合成证据")
    p.get_by_test_id("evidence-message").fill("合成错误")
    p.get_by_test_id("evidence-content").fill("合成通知")
    p.get_by_test_id("evidence-authorized").check()
    p.get_by_test_id("evidence-rights").check()
    p.evaluate("window.hold=true")
    preview = p.get_by_test_id("evidence-preview-button")
    preview.click()
    p.wait_for_function("typeof window.release==='function'")
    p.get_by_test_id("evidence-rights").uncheck()
    p.evaluate("window.release()")
    p.wait_for_function("!document.querySelector('[data-testid=evidence-preview-button] .spin')")
    expect(p.get_by_test_id("evidence-apply-button")).to_be_disabled(timeout=1200)
    expect(p.get_by_test_id("evidence-preview")).to_have_count(0)
    assert not p.evaluate("calls.some(x=>x[0]==='evidence/apply')")


def test_quality_error_feedback(page):
    p = page
    p.evaluate("window.badQuality=true")
    p.get_by_test_id("knowledge-view-quality").click()
    expect(p.locator(".kg-root")).to_contain_text("评测服务拒绝", timeout=1800)
    expect(button(p, "重新运行")).to_be_enabled()


def actions(p, key):
    return p.evaluate("k=>calls.filter(x=>x[0]===k)", key)


def confirm(p, text):
    p.get_by_role("alertdialog").get_by_role("button", name=text, exact=True).click()
    expect(p.get_by_role("alertdialog")).to_have_count(0)


def test_knowledge_metrics_filters_and_quality(page):
    p = page
    for label, value, view, selector, text in [
        ("待审核", "1", "changes", ".kg-change-list", "合成事件0"),
        ("已批准未发布", "1", "changes", ".kg-change-list", "合成事件1"),
        ("关键覆盖", "1/2", "coverage", ".kg-matrix", "需补充"),
        ("过期知识", "1", "freshness", ".kg-table", "超时"),
        ("冲突风险", "1", "conflicts", ".kg-conflicts", "站点冲突"),
    ]:
        card = p.locator("button.kg-metric").filter(has_text=label)
        expect(card.locator("strong")).to_have_text(value)
        card.click()
        expect(p.get_by_test_id("knowledge-view-" + view)).to_have_attribute("aria-selected", "true")
        expect(p.locator(selector)).to_contain_text(text)
        p.get_by_test_id("knowledge-view-overview").click()
    p.locator(".kg-list button").filter(has_text="退货").click()
    expect(p.locator(".kg-matrix .kg-cell-gap")).to_contain_text("需补充")
    p.get_by_test_id("knowledge-view-changes").click()
    for state, expected in [("rejected", []), ("pending", ["合成事件0"]), ("approved", ["合成事件1"]),
                            ("superseded", []), ("", ["合成事件0", "合成事件1"])]:
        p.locator(".kg-change-list-card select").select_option(state)
        expect(p.locator(".kg-change-list button strong")).to_have_text(expected)
        assert actions(p, "changes")[-1][1] == {"status": state, "limit": 200}
    p.get_by_test_id("knowledge-view-quality").click()
    hero = p.locator(".kg-quality-hero")
    expect(hero).to_contain_text("FAIL")
    expect(hero).to_contain_text("0/1")
    expect(p.locator(".kg-table")).to_contain_text("失败")
    button(p, "重新运行").click()
    expect(hero).to_contain_text("PASS")
    expect(hero).to_contain_text("1/1")
    expect(p.locator(".kg-table")).to_contain_text("policy:1")
    assert len(actions(p, "quality")) == 2


@pytest.mark.parametrize("decision, label, accept, badge", [
    ("approved", "批准进入草案", "批准", "已批准"),
    ("rejected", "拒绝", "拒绝", "已拒绝"),
    ("superseded", "标记已替代", "标记为已替代", "已替代"),
])
def test_knowledge_review(page, decision, label, accept, badge):
    p = page
    p.get_by_test_id("knowledge-view-changes").click()
    p.locator(".kg-change-list button").filter(has_text="合成事件0").click()
    expect(p.locator(".kg-change-detail")).to_contain_text("站点：DE")
    p.locator(".kg-review-box textarea").fill("核对合成 DE 来源")
    button(p, label).click()
    confirm(p, "取消")
    assert not actions(p, "changes/review")
    button(p, label).click()
    confirm(p, accept)
    expect(p.locator(".kg-change-detail .kg-badge")).to_have_text(badge)
    assert actions(p, "changes/review") == [["changes/review", {}, "post", {
        "event_id": "e0", "decision": decision, "reviewer": "admin",
        "note": "核对合成 DE 来源", "confirm": True}]]
    assert not actions(p, "changes/apply")
    if decision != "approved":
        expect(p.locator(".kg-draft-zone")).to_have_count(0)
        return
    button(p, "加载审核包并生成草案").click()
    target = p.locator(".kg-draft-fields select")
    expect(target).to_have_value("base")
    for selection, result in [("second", "second"), ("", "base"), ("second", "second")]:
        target.select_option(selection)
        expect(p.locator(".kg-editor")).to_have_value("正文" + result)
        assert actions(p, "changes/e0/packet")[-1][1] == {"card_id": selection}
    p.locator(".kg-snapshot summary").click()
    expect(p.locator(".kg-snapshot pre")).to_have_text("合成来源")
    p.locator(".kg-draft-fields input").first.fill("user.p5")
    p.locator(".kg-draft-fields input").last.fill("合成 DE 卡")
    p.locator(".kg-editor").fill("新正文")
    publish = button(p, "二次确认发布")
    expect(publish).to_be_disabled()
    button(p, "生成 diff").click()
    expect(p.locator(".kg-proposed-diff")).to_contain_text("+新正文")
    draft = {"event_id": "e0", "card_id": "second", "new_card_id": "user.p5",
             "title": "合成 DE 卡", "body": "新正文"}
    assert actions(p, "changes/draft") == [["changes/draft", {}, "post", draft]]
    publish.click()
    confirm(p, "取消")
    assert not actions(p, "changes/apply")
    publish.click()
    confirm(p, "确认发布")
    expect(p.locator(".kg-change-detail")).to_contain_text("已发布为 user.p5")
    assert actions(p, "changes/apply") == [["changes/apply", {}, "post",
        {**draft, "confirm": True, "rebuild": True}]]
    expect(p.locator(".kg-draft-zone")).to_have_count(0)


@pytest.mark.parametrize("page", [(390, "admin")], indirect=True)
def test_knowledge_evidence_touch(page):
    p = page
    p.get_by_test_id("knowledge-view-evidence").tap()
    kind, market = p.get_by_test_id("evidence-kind"), p.get_by_test_id("evidence-marketplace")
    kind.select_option("fee_record")
    market.select_option("DE")
    p.get_by_test_id("evidence-title").fill("合成费用")
    p.get_by_test_id("evidence-message").fill("合成费用记录")
    p.get_by_test_id("evidence-content").fill("qa@example.invalid 12 EUR")
    p.locator(".kg-snapshot summary").tap()
    p.get_by_label("币种", exact=True).fill("EUR")
    p.get_by_label("SKU", exact=True).fill("P5-ITEM")
    status, record = p.locator(".kg-snapshot select").first, p.locator(".kg-snapshot select").last
    draft = p.get_by_test_id("evidence-preview-button")
    apply = p.get_by_test_id("evidence-apply-button")
    expect(draft).to_be_disabled()
    p.get_by_test_id("evidence-authorized").tap()
    expect(draft).to_be_disabled()
    p.get_by_test_id("evidence-rights").tap()
    payload = {"kind": "fee_record", "marketplace": "DE", "title": "合成费用", "exact_message": "合成费用记录",
               "content": "qa@example.invalid 12 EUR", "currency": "EUR", "sku": "P5-ITEM", "authorized": True, "rights_confirmed": True,
               "confirm": False, "rebuild": True}
    for state, mode in [("NORMAL", "estimate"), ("AT_RISK", "observed"), ("", ""), ("DEACTIVATED", "observed")]:
        status.select_option(state)
        record.select_option(mode)
        expect(apply).to_be_disabled()
        draft.tap()
        preview = p.get_by_test_id("evidence-preview")
        expect(preview).to_contain_text("+已脱敏")
        expect(preview).not_to_contain_text("qa@example.invalid")
        expected = {**payload, **({"account_status": state, "record_type": mode} if state else {})}
        assert actions(p, "evidence/draft")[-1][1:] == [{}, "post", expected]
    apply.tap()
    confirm(p, "取消")
    assert not actions(p, "evidence/apply")
    apply.tap()
    confirm(p, "确认写入")
    expect(p.locator(".kg-root")).to_contain_text("写入被拒")
    expect(p.get_by_test_id("evidence-title")).to_have_value("合成费用")
    expect(p.locator(".kg-table tbody tr")).to_have_count(0)
    p.evaluate("window.allowWrite=true")
    apply.tap()
    confirm(p, "确认写入")
    row = p.locator(".kg-table tbody tr")
    expect(row).to_have_count(1)
    for value in ("proof1", "合成费用", "DE", "fee_record", "user.card1", "就绪"):
        expect(row).to_contain_text(value)
    expect(p.get_by_test_id("evidence-title")).to_have_value("")
    expect(p.get_by_test_id("evidence-authorized")).not_to_be_checked()
    expect(p.get_by_test_id("evidence-rights")).not_to_be_checked()
    expect(apply).to_be_disabled()
    assert actions(p, "evidence/apply") == [["evidence/apply", {}, "post", {**expected, "confirm": True}]] * 2
    assert actions(p, "evidence")[-1][1] == {"limit": 100}
    assert p.evaluate("interactions.some(x=>x[0]==='touchend'&&x[1])")


@pytest.mark.parametrize("page", [(1440, "reader")], indirect=True)
def test_knowledge_reader_permissions(page):
    p = page
    expect(p.locator(".kg-root")).to_contain_text("只读用户")
    p.get_by_test_id("knowledge-view-changes").click()
    p.locator(".kg-change-list button").filter(has_text="合成事件0").click()
    expect(p.locator(".kg-readonly")).to_contain_text("只有管理员")
    expect(p.locator(".kg-review-box button")).to_have_count(0)
    p.locator(".kg-change-list button").filter(has_text="合成事件1").click()
    expect(button(p, "加载审核包并生成草案")).to_be_disabled()
    p.get_by_test_id("knowledge-view-freshness").click()
    expect(button(p, "检查到期来源")).to_have_count(0)
    p.get_by_test_id("knowledge-view-evidence").click()
    for control in ["evidence-authorized", "evidence-rights"]:
        checkbox = p.get_by_test_id(control)
        if checkbox.is_enabled():
            checkbox.check()
    expect(p.get_by_test_id("evidence-preview-button")).to_be_disabled()
    expect(p.get_by_test_id("evidence-apply-button")).to_be_disabled()
    assert p.evaluate("calls.every(x=>x[2]==='get')")


def test_retry_governance(page):
    p = page
    expect(p.get_by_text("合成治理暂不可用", exact=False)).to_be_visible()
    expect(p.get_by_role("link", name="前往系统配置")).to_have_attribute("href", "/hub-settings")
    previous = len(actions(p, "governance"))
    p.evaluate("window.failGovernance=false")
    button(p, "重试").click()
    expect(p.locator(".kg-metrics")).to_contain_text("已批准未发布")
    assert len(actions(p, "governance")) > previous


@pytest.mark.parametrize("flag,expected",[("noReceipt","未确认审核"),("failRefresh","刷新审核列表失败")])
def test_missing_receipt_or_refresh(page,flag,expected):
    p = page
    p.get_by_test_id("knowledge-view-changes").click()
    p.locator(".kg-change-list button").filter(has_text="合成事件0").click()
    p.evaluate("v=>window[v]=true",flag)
    button(p, "拒绝").click()
    confirm(p, "拒绝")
    expect(p.locator(".kg-root")).to_contain_text(expected,timeout=1800)
    if flag=="noReceipt":
        expect(p.locator(".kg-root")).not_to_contain_text("e0 已拒绝")
    else:
        expect(p.locator(".kg-root")).to_contain_text("e0 已拒绝")
    assert len(actions(p,"changes/review"))==1


def test_index_warning_after_publish(page):
    p = page
    open_draft(p)
    p.evaluate("window.indexError=true")
    button(p,"二次确认发布").click()
    confirm(p,"确认发布")
    expect(p.locator(".kg-root")).to_contain_text("已发布")
    expect(p.locator(".kg-root")).to_contain_text("检索索引重建失败",timeout=1800)
    expect(p.locator(".kg-root")).not_to_contain_text("private_fixture")
    assert len(actions(p,"changes/apply"))==1


def test_quality_recheck_error(page):
    p=page
    p.evaluate("window.qualityDone=true")
    p.get_by_test_id("knowledge-view-quality").click()
    expect(p.locator(".kg-quality-hero")).to_contain_text("PASS")
    p.evaluate("window.badQuality=true")
    button(p,"重新运行").click()
    expect(p.locator(".kg-root")).to_contain_text("评测服务拒绝")
    expect(p.locator(".kg-quality-hero")).to_have_count(0,timeout=1300)
    assert len(actions(p,"quality"))==2
