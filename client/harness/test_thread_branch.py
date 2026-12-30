"""总管对话。只向本页面注入合成的多轮工作单，真实组件负责检索、引用和路由。"""
import pytest

import test_digital_employee as d

capture_dir = d.capture_dir
page = d.page

MISSION = "/bots/mthread0001"
SNAPSHOT = r"""
(() => {
  const id = 'mthread0001', path = '/bots/missions/' + id;
  const manager = {
    leader:'codex', leader_source:'manual', business:true, executor:'codex',
    public_query:'不应复制检索授权', revision:3, confirmed:0, proposal:null, busy:'',
    rounds:[], messages:[
      ['user','一号范围'],
      ['manager','先查阅历史口径和明细。\n\n'.repeat(180) + '指标**证据**12。\n\n' +
        '此处是明细与汇总之间的核对结果。\n\n'.repeat(120)],
      ['user','二号待编辑'],
      ['research','只读凭据，原始调研勿带入。','核对依据'],
      ['manager','二号结论，销售额与花费均已汇总。[看表](https://example.org/private/data)'],
      ['user','后续问题不转交'],
      ['decision','原执行决策不转交'],
      ['manager','末尾答复不转交']
    ].map(([role,text,by],i) => ({role,text,by,at:1700000000+i}))
  };
  const mission = {
    id, manager, title:'核对资料', goal:'一号范围', owner:'admin', status:'draft',
    cards:[], queued:{}, progress:{done:0,total:0}, live:{}, seq:0, error:'',
    workspace:'/private/original', attachments:[{kind:'doc', name:'原附件', text:'原文不转交'}],
    budget:{runs:0,max_runs:10}, report:null, followups:[], needs:null,
    created_at:1700000000, updated_at:1700000010
  };
  if (window.__interrupted) {
    delete manager.leader_source;
    mission.error = '合成的讨论中断';
  }
  if (window.__queued) Object.assign(manager,{busy:'处理中',queue:'上一条排队消息'});
  window.__writes = [];
  window.__threadSnapshot = async (url, _, c) => {
    if (url === path) return structuredClone(mission);
    if (url === path + '/events') return {events:[],seq:0,live:{}};
    if (url.startsWith('/bots/') && c.method === 'post') {
      window.__writes.push(url);
      if (url === path + '/manager') {
        if (JSON.parse(c.data).action === 'dequeue') {
          manager.busy = '';
          manager.queue = '';
        } else await new Promise(resolve => { window.__ack = resolve; });
        return structuredClone(mission);
      }
    }
  };
})();
"""


@pytest.mark.parametrize("width,cut", [(373, 2), (1440, 4)])
def test_find_quote_and_branch(page, width, cut):
    page.call("Page.addScriptToEvaluateOnNewDocument", source=SNAPSHOT)
    page.goto(MISSION, width, theme="zhumo-light")
    d.enter(page, ".bmg-chatbox textarea", "保留本单原稿")
    page.click(".bmg-prompts summary")
    d.enter(page, ".bmg-find-controls input", "证据12")
    page.wait("document.querySelector('.bmg-find-results mark')?.textContent === '证据12'")
    page.capture("thread-find-" + str(width), ".bmg-find")
    # 滚动到检索面板后，吸顶的工作单标题不能挡住检索框。
    assert page.js("""(() => {
      const input = document.querySelector('.bmg-find-controls input');
      const box = input.getBoundingClientRect();
      return document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2) === input;
    })()""")
    page.click('.bmg-find-results button[data-match="1"]')
    page.wait("document.querySelector('.bmg-message.manager[aria-current=true]')")
    page.wait("""(() => {
      const thread = document.querySelector('.bmg-thread').getBoundingClientRect();
      const hit = [...document.querySelectorAll('.bmg-message.manager .md-p')].find(n => n.textContent.includes('证据12'));
      if (!hit) return false;
      const rect = hit.getBoundingClientRect();
      return rect.top >= thread.top && rect.bottom <= thread.bottom;
    })()""")
    page.js("""(() => {
      const node = [...document.querySelectorAll('.bmg-message.manager .md-p')].find(n => n.textContent.includes('证据12'));
      const range = document.createRange();
      range.selectNodeContents(node);
      const selected = getSelection();
      selected.removeAllRanges();
      selected.addRange(range);
    })()""")
    page.click(".bmg-quote-add")
    draft = "document.querySelector('.bmg-chatbox textarea')?.value"
    page.wait(draft + ".includes('> 指标证据12。')")
    original = page.js(draft)
    assert original.startswith("保留本单原稿") and "历史口径" not in original
    page.click(".bmg-prompts summary")
    d.enter(page, ".bmg-find-controls select", "research")
    d.enter(page, ".bmg-find-controls input", "只读凭据")
    page.click('.bmg-find-results button[data-match="3"]')
    page.wait("document.querySelector('.research[aria-current=true] .bmg-source[open]')")
    page.click(f'.bmg-message[data-entry="{cut}"] .bmg-branch')
    page.wait("location.pathname === '/bots' && document.querySelector('.bx-composer .bw-goal textarea')?.value === '二号待编辑'")
    page.click(".bmc-source summary")
    text = page.js("document.querySelector('.bmc-source pre').textContent")
    assert "二号待编辑" in text and ("二号结论" in text) == (cut == 4)
    assert "截断" in text and len(text) <= 3200
    assert not any(s in text for s in ("只读凭据", "不转交", "原附件", "/private/", "保留本单原稿"))
    assert page.js("document.querySelector('.bmc-source a').getAttribute('href')") == f"{MISSION}?turn={cut}"
    assert "二号待编辑" not in page.js("decodeURIComponent(location.href)")
    d.enter(page, ".bx-composer .bw-goal textarea", "在新目标里改写")
    page.js("history.back()")
    page.wait("document.querySelector('.bmg-chatbox textarea')")
    assert page.js(draft) == original
    assert page.js("document.querySelector('.bmg-message[data-entry=\"2\"] p').textContent") == "二号待编辑"
    assert page.js("window.__writes") == []
    assert not page.errors, page.errors


def test_older_interrupted_thread_with_deep_link(page):
    page.call("Page.addScriptToEvaluateOnNewDocument", source="window.__interrupted=true;" + SNAPSHOT)
    page.goto(MISSION, 375, "&turn=3")
    page.wait("document.querySelector('.bmg-retry')")
    page.wait("document.querySelector('.research[aria-current=true] .bmg-source[open]')")
    assert page.js("document.querySelectorAll('.bmg-message[aria-current=true]').length") == 1
    assert page.js("window.__writes") == []
    assert not page.errors, page.errors


def test_draft_survives_dequeue_and_slow_reply(page):
    page.call("Page.addScriptToEvaluateOnNewDocument", source="window.__queued=true;" + SNAPSHOT)
    page.goto(MISSION, 390)
    d.enter(page, ".bmg-chatbox textarea", "已写草稿")
    page.click(".bmg-queue button")
    page.wait("!document.querySelector('.bmg-queue')")
    draft = "document.querySelector('.bmg-chatbox textarea').value"
    assert page.js(draft) == "已写草稿\n\n上一条排队消息"
    page.click(".bmg-send")
    page.wait("window.__ack")
    d.enter(page, ".bmg-chatbox textarea", "未收到回执时编辑的新草稿")
    page.js("window.__ack()")
    page.wait("!document.querySelector('.bmg-send').disabled")
    assert page.js(draft) == "未收到回执时编辑的新草稿"
    assert not page.errors, page.errors
