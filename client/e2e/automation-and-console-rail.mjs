/**
 * 2026-12-15 第五批：在真实 <App/> 里跑（验证台）。
 *
 * 钉住的事：
 *   1. 自动化一进来右边是「总览」（要处理 / 接下来一周 / 跑得稳不稳 / 还没开的），左清单是一张卡片
 *   2. 有运行记录的环节有四页：结论 / 走势 / 问题追踪 / 运行记录；问题追踪里点一条会切回「结论」
 *   3. 任务台右侧栏：「概览」读整条会话的统计（不再是 0 in / 0 out），「报告」按问归拢（不是每段话一份）
 *   4. 经营分析页头的状态小字（金额 CNY ⓘ）在 1536 / 1280 宽都不被截
 *   5. 服务器监控的智能体排行：名字不压到数据条上
 *
 * 跑：HARNESS_PORT=5298 node e2e/automation-and-console-rail.mjs
 */
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import os from "node:os";
import path from "node:path";

import { WsCDP, chromeArgs, delay, evaluate, waitFor } from "./cdp.mjs";
import { ORIGIN, startHarness } from "./harnessServer.mjs";

async function page(cdp, w, h, theme, route, ready) {
  const { targetId } = await cdp.send("Target.createTarget", { url: "about:blank" });
  const { sessionId } = await cdp.send("Target.attachToTarget", { targetId, flatten: true });
  const send = (method, params = {}) => cdp.send(method, params, sessionId);
  await Promise.all([send("Page.enable"), send("Runtime.enable")]);
  await send("Emulation.setDeviceMetricsOverride", { width: w, height: h, deviceScaleFactor: 1, mobile: false });
  await send("Page.navigate", { url: `${ORIGIN}/?t=${theme}&r=${encodeURIComponent(route)}` });
  await waitFor(send, ready, route, 120_000);
  await delay(1200);
  return { send, close: () => cdp.send("Target.closeTarget", { targetId }) };
}

const click = (sel, text) => `(() => { const el = [...document.querySelectorAll(${JSON.stringify(sel)})]
  .find((x) => !${JSON.stringify(text || "")} || x.textContent.includes(${JSON.stringify(text || "")})); el && el.click(); return !!el; })()`;

async function run() {
  const harness = await startHarness();
  const profile = await mkdtemp(path.join(os.tmpdir(), "ivyea-auto-rail-"));
  const { cdp, chrome } = await WsCDP.launch(chromeArgs(profile));
  try {
    // 1：总览 + 左清单是一张卡
    let p = await page(cdp, 1440, 1000, "zhumo-light", "/automation", `!!document.querySelector(".auto-list")`);
    await waitFor(p.send, `!!document.querySelector(".ao .ao-todo li")`, "总览里有要处理的", 30_000);
    const ov = JSON.parse(await evaluate(p.send, `JSON.stringify({
      secs: [...document.querySelectorAll(".ao-sec h3")].map((h) => h.childNodes[0].textContent),
      home: document.querySelector(".auto-home").classList.contains("on"),
      listBg: getComputedStyle(document.querySelector(".auto-list")).backgroundColor,
      listRadius: parseFloat(getComputedStyle(document.querySelector(".auto-list")).borderTopLeftRadius),
      bars: document.querySelectorAll(".auto-list .rb").length })`));
    assert.deepEqual(ov.secs, ["待处理提醒", "接下来一周", "跑得稳不稳", "还没开的"], JSON.stringify(ov));
    assert.ok(ov.home, "默认选中的是总览");
    assert.equal(ov.listBg, "rgb(255, 255, 255)", "左清单是一张白卡");
    assert.ok(ov.listRadius >= 12, `左清单有卡片圆角：${ov.listRadius}`);
    assert.ok(ov.bars >= 2, "清单行上有最近几次的小走势");

    // 2：环节四页
    await evaluate(p.send, click(".ao-todo button", "camping chair"));
    await waitFor(p.send, `document.querySelectorAll(".auto-views button").length === 4`, "四页标签", 20_000);
    await evaluate(p.send, click(".auto-views button", "走势"));
    await waitFor(p.send, `!!document.querySelector(".ai-kpis")`, "走势", 20_000);
    assert.ok(await evaluate(p.send, `document.querySelectorAll(".ai-chart .rb > i").length >= 10`), "走势图一次一根柱");
    await evaluate(p.send, click(".auto-views button", "问题追踪"));
    await waitFor(p.send, `!!document.querySelector(".ai-led li")`, "问题追踪", 20_000);
    assert.ok(await evaluate(p.send, `!!document.querySelector(".ai-led .ai-old")`), "连着 ≥3 次的标「老问题」");
    await evaluate(p.send, click(".ai-led button"));
    await waitFor(p.send, `document.querySelector(".auto-views button.on").textContent.startsWith("结论")`, "点一条切回结论", 10_000);
    await evaluate(p.send, click(".auto-views button", "运行记录"));
    await waitFor(p.send, `document.querySelectorAll(".ai-runs tbody tr").length >= 10`, "运行记录", 10_000);
    await p.close();

    // 3：任务台右侧栏
    p = await page(cdp, 1440, 860, "zhumo-light", "/console?session=s3", `!!document.querySelector(".cc-rail-tab")`);
    await evaluate(p.send, `(() => { const b = [...document.querySelectorAll("button")].find((x) => x.textContent.trim() === "跳过"); b && b.click(); return 1; })()`);
    const tabs = JSON.parse(await evaluate(p.send, `JSON.stringify([...document.querySelectorAll(".cc-rail-tab")].map((t) => [t.getAttribute("aria-label"), t.querySelector("em")?.textContent || ""]))`));
    const users = await evaluate(p.send, `document.querySelectorAll(".cc-user").length`);
    assert.equal(tabs[0][0], "概览");
    assert.equal(Number(tabs.find((t) => t[0] === "报告")?.[1] || 0), users, `报告按问数：${JSON.stringify(tabs)} vs ${users} 问`);
    await evaluate(p.send, `(() => { document.querySelector(".cc-rail-tab").click(); return 1; })()`);
    await waitFor(p.send, `!!document.querySelector(".cr-ov-grid")`, "概览", 10_000);
    const tok = await evaluate(p.send, `document.querySelector(".cr-ov-tok")?.textContent || ""`);
    assert.ok(/输入\s*[1-9]/.test(tok), `概览里的 token 不是 0：${tok}`);
    assert.equal(await evaluate(p.send, `document.querySelectorAll(".cr-tl li").length`), users, "时间线一问一行");
    const panel = JSON.parse(await evaluate(p.send, `JSON.stringify((() => { const cs = getComputedStyle(document.querySelector(".cc-rail-panel"));
      return { bg: cs.backgroundColor, r: parseFloat(cs.borderTopLeftRadius) }; })())`));
    assert.ok(panel.r >= 12 && panel.bg === "rgb(255, 255, 255)", `面板是卡片：${JSON.stringify(panel)}`);

    // 报告里的四列表格（2026-12-16「表格在右侧栏展开的显示效果不好」）：窄栏里一行最多折成两行
    // （以前三四行、一格一两个字），小节标题是侧栏尺度；点「加宽」后整行放得下、记在本机
    await evaluate(p.send, `(() => { [...document.querySelectorAll(".cc-rail-navtab")].find((t) => t.textContent.startsWith("报告")).click(); return 1; })()`);
    await waitFor(p.send, `[...document.querySelectorAll(".cc-rail-report .md-table-wrap")].some((w) => w.textContent.includes("建议"))`, "报告里的表格", 10_000);
    await evaluate(p.send, `(() => { document.querySelectorAll(".cr-more").forEach((b) => b.textContent.includes("展开") && b.click()); return 1; })()`);
    await delay(300);
    const tableIn = `[...document.querySelectorAll(".cc-rail-report .md-table-wrap")].find((w) => w.textContent.includes("建议"))`;
    const narrow = JSON.parse(await evaluate(p.send, `JSON.stringify((() => { const w = ${tableIn};
      const line = parseFloat(getComputedStyle(w.querySelector("td")).lineHeight);
      return { rows: [...w.querySelectorAll("tbody tr")].map((r) => Math.round((r.getBoundingClientRect().height - 12) / line)),
        h: parseFloat(getComputedStyle(document.querySelector(".cc-rail-report :is(.md-h2,.md-h3)")).fontSize) }; })())`));
    assert.ok(narrow.rows.every((n) => n <= 2), `窄栏表格一行折太多：${JSON.stringify(narrow)}`);
    assert.ok(narrow.h <= 14, `侧栏小节标题太大：${JSON.stringify(narrow)}`);
    await evaluate(p.send, `(() => { document.querySelector(".cc-rail-widen").click(); return 1; })()`);
    await delay(300);
    const wide = JSON.parse(await evaluate(p.send, `JSON.stringify((() => { const w = ${tableIn};
      return { panel: document.querySelector(".cc-rail-panel").offsetWidth, over: w.scrollWidth - w.clientWidth,
        saved: localStorage.getItem("ivyea-ops:console-rail-wide") }; })())`));
    assert.ok(wide.panel >= 560 && wide.over <= 1 && wide.saved === "1", `加宽后整表放得下：${JSON.stringify(wide)}`);
    await evaluate(p.send, `(() => { document.querySelector(".cc-rail-widen").click(); localStorage.removeItem("ivyea-ops:console-rail-wide"); return 1; })()`);
    await p.close();

    // 4：经营分析状态小字不截
    for (const w of [1536, 1280]) {
      p = await page(cdp, w, 700, "zhumo-light", "/bi", `!!document.querySelector(".bi-page .bi-scroll > .bi-evidence .dsx-infotip")`);
      const status = JSON.parse(await evaluate(p.send, `JSON.stringify((() => {
        const row = document.querySelector(".bi-page .bi-evidence");
        const head = document.querySelector(".bi-page .dsx-head").getBoundingClientRect();
        const parts = [row, ...row.children].map(el => {
          const r = el.getBoundingClientRect();
          return { text: el.textContent, overflow: el.scrollWidth - el.clientWidth,
            visible: r.width > 0 && r.height > 0 && r.left >= -1 && r.right <= innerWidth + 1 &&
              r.top >= head.bottom - 1 && r.bottom <= innerHeight + 1 };
        });
        return {parts, currency: row.textContent.includes("原报表 CNY")};
      })())`));
      assert.ok(status.currency && status.parts.every(item => item.visible && item.overflow <= 1),
        `${w} 宽经营状态、币种或提示图标被截：${JSON.stringify(status)}`);
      await p.close();
    }

    // 5：服务器监控智能体排行名字不压条
    p = await page(cdp, 1440, 900, "zhumo-light", "/servmon", `!!document.querySelector(".gauge-row")`);
    await delay(1500);
    const overlap = JSON.parse(await evaluate(p.send, `JSON.stringify([...document.querySelectorAll(".gauge-row")].map((r) => {
      const l = r.querySelector(".gauge-label"), b = r.querySelector(".gauge-bar"); if (!l || !b) return 0;
      return Math.round(l.getBoundingClientRect().left + Math.min(l.scrollWidth, l.clientWidth) - b.getBoundingClientRect().left); }))`));
    assert.ok(overlap.every((x) => x <= 0), `名字压到了数据条上：${overlap}`);
    await p.close();
    console.log("automation-and-console-rail OK");
  } finally {
    chrome.kill("SIGKILL");
    harness.kill("SIGTERM");
    await delay(300);
    await rm(profile, { recursive: true, force: true });
  }
}

run().catch((e) => { console.error(e); process.exit(1); });
