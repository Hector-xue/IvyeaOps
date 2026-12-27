/**
 * 分析工具 → 专项分析 + 朱墨页头卡片：在真实 <App/> 里跑（验证台）。
 *
 * 钉住的事（2026-12-15 维护者）：
 *   1. 专项分析的五个工具 + 分析历史两列摆开，每张卡片里直接有表单和最近的报告（不用点开、点返回）
 *   2. 点开一份报告那张卡片撑满整行，点返回回到半宽
 *   3. 朱墨页头整行是一张半透明磨砂白卡（吸顶条只有卡片上方 10px 是灰底），标签透明（背景 = 卡片的白），选中的标签底下一笔朱砂；
 *      浏览器式标签的两只「脚」不画（以前悬停 / 手机点过后左下角变成直线就是脚的问题）
 *   4. 其它主题（常春藤）的浏览器式标签：悬停选中的标签时左脚还在（:not(.on) 修过的那条）
 *   5. 手机宽度不横向溢出
 *
 * 跑：HARNESS_PORT=5298 node e2e/deep-tools-and-head.mjs
 */
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import os from "node:os";
import path from "node:path";

import { WsCDP, chromeArgs, delay, evaluate, waitFor } from "./cdp.mjs";
import { ORIGIN, startHarness } from "./harnessServer.mjs";

async function page(cdp, w, h, theme, route, mobile = false) {
  const { targetId } = await cdp.send("Target.createTarget", { url: "about:blank" });
  const { sessionId } = await cdp.send("Target.attachToTarget", { targetId, flatten: true });
  const send = (method, params = {}) => cdp.send(method, params, sessionId);
  await Promise.all([send("Page.enable"), send("Runtime.enable")]);
  await send("Emulation.setDeviceMetricsOverride", { width: w, height: h, deviceScaleFactor: 1, mobile });
  if (mobile) await send("Emulation.setTouchEmulationEnabled", { enabled: true });
  await send("Page.navigate", { url: `${ORIGIN}/?t=${theme}&r=${encodeURIComponent(route)}` });
  await waitFor(send, `!!document.querySelector(".dsx-head")`, "页头", 120_000);
  await delay(1500);
  return { send, close: () => cdp.send("Target.closeTarget", { targetId }) };
}

async function run() {
  const harness = await startHarness();
  const profile = await mkdtemp(path.join(os.tmpdir(), "ivyea-deep-tools-"));
  const { cdp, chrome } = await WsCDP.launch(chromeArgs(profile));
  try {
    // 1 + 2：专项分析两列、内嵌、撑满整行
    let p = await page(cdp, 1440, 900, "zhumo-light", "/tools");
    await waitFor(p.send, `document.querySelectorAll(".tlx-mini").length === 7`, "七张卡片", 60_000);
    const grid = JSON.parse(await evaluate(p.send, `JSON.stringify([...document.querySelectorAll(".tlx-mini")].map((c) => {
      const r = c.getBoundingClientRect();
      return { tool: c.dataset.tool, x: Math.round(r.left), w: Math.round(r.width), form: !!c.querySelector(".ins-form, .ins-recent") };
    }))`));
    const xs = [...new Set(grid.map((g) => g.x))];
    assert.equal(xs.length, 2, `应是两列：${JSON.stringify(grid)}`);
    assert.ok(grid.every((g) => g.form), "每张卡片里直接有表单 / 报告列表");
    assert.equal(await evaluate(p.send, `!!document.querySelector(".tlx-deep .dsx-btn") && [...document.querySelectorAll(".tlx-deep .dsx-btn")].some((b) => b.textContent.includes("返回工具列表"))`), false,
      "不再有「返回工具列表」");
    await evaluate(p.send, `(() => { document.querySelector("[data-tool=competitor] .rh-row").click(); return true; })()`);
    await waitFor(p.send, `document.querySelector("[data-tool=competitor]").classList.contains("is-wide")`, "打开报告撑满整行", 20_000);
    const wide = await evaluate(p.send, `Math.round(document.querySelector("[data-tool=competitor]").getBoundingClientRect().width)`);
    const collapsed = grid.find((g) => g.tool === "competitor").w;
    assert.ok(grid.find((g) => g.tool === "spec").w > collapsed * 1.8, "产品定义默认整行");
    assert.ok(wide > collapsed * 1.8, `撑满整行：${wide} vs ${collapsed}`);
    await evaluate(p.send, `(() => { document.querySelector("[data-tool=competitor] .sel-back").click(); return true; })()`);
    await waitFor(p.send, `!document.querySelector("[data-tool=competitor]").classList.contains("is-wide")`, "返回半宽", 10_000);

    // 3：朱墨页头卡片
    await p.close();
    p = await page(cdp, 1440, 900, "zhumo-light", "/store");
    const head = JSON.parse(await evaluate(p.send, `JSON.stringify((() => {
      const row = document.querySelector(".content .dsx-head-row");
      const tabs = [...document.querySelectorAll(".content .dsx-head .dsx-tab")];
      const on = document.querySelector(".content .dsx-head .dsx-tab.on");
      const cs = getComputedStyle(row);
      return { bg: cs.backgroundColor, blur: cs.backdropFilter, radius: cs.borderTopLeftRadius,
               band: getComputedStyle(document.querySelector(".content .dsx-head")).backgroundImage,
               tabBg: tabs.filter((t) => !t.classList.contains("on")).map((t) => getComputedStyle(t).backgroundColor),
               onBg: getComputedStyle(on).backgroundColor,
               onBefore: getComputedStyle(on, "::before").display,
               onAfterBg: getComputedStyle(on, "::after").backgroundColor,
               onAfterW: getComputedStyle(on, "::after").width };
    })())`));
    assert.equal(head.bg, "rgba(255, 255, 255, 0.72)", "页头是半透明白卡");
    assert.ok(head.blur.includes("blur"), `卡片磨砂：${head.blur}`);
    assert.ok(head.band.includes("linear-gradient") && head.band.includes("rgba(0, 0, 0, 0)"), `吸顶条只有上沿是灰底：${head.band}`);
    assert.ok(parseFloat(head.radius) >= 16, `页头圆角：${head.radius}`);
    assert.ok(head.tabBg.every((c) => c === "rgba(0, 0, 0, 0)"), `标签透明：${head.tabBg}`);
    assert.equal(head.onBg, "rgba(0, 0, 0, 0)", "选中的标签也不另起底色");
    assert.equal(head.onBefore, "none", "选中的标签没有左脚");
    assert.equal(head.onAfterW, "18px", "选中的标签底下一笔短线");
    assert.equal(head.onAfterBg, "rgb(255, 69, 34)", "那一笔是朱砂");
    await p.close();

    // 4：常春藤（浏览器式标签）悬停选中的那张，左脚还在
    p = await page(cdp, 1440, 900, "ivy-light", "/store");
    const box = JSON.parse(await evaluate(p.send, `JSON.stringify((() => { const r = document.querySelector(".content .dsx-tab.on").getBoundingClientRect(); return { x: r.left + r.width / 2, y: r.top + r.height / 2 }; })())`));
    await p.send("Input.dispatchMouseEvent", { type: "mouseMoved", x: box.x, y: box.y });
    await delay(300);
    const foot = await evaluate(p.send, `getComputedStyle(document.querySelector(".content .dsx-tab.on"), "::before").opacity`);
    assert.equal(foot, "1", "悬停选中的标签时左脚不消失");
    await p.close();

    // 5：手机
    p = await page(cdp, 390, 844, "zhumo-light", "/tools", true);
    await waitFor(p.send, `document.querySelectorAll(".tlx-mini").length === 7`, "七张卡片（手机）", 60_000);
    const over = await evaluate(p.send, `document.documentElement.scrollWidth - innerWidth`);
    assert.ok(over <= 0, `手机横向溢出 ${over}px`);
    await p.close();
    console.log("deep-tools-and-head OK");
  } finally {
    chrome.kill("SIGKILL");
    harness.kill("SIGTERM");
    await delay(300);
    await rm(profile, { recursive: true, force: true });
  }
}

run().catch((e) => { console.error(e); process.exit(1); });
