/**
 * 关键词策略：数据源 / AI 分析 / 补充词源 / 产品规格 四个选项，在真实 <App/> 里点一遍。
 *
 * 钉住的事（2026-12-09 用户：「这个功能也没有选择数据源和 agent 的选项」）：
 *   1. 顶栏有「数据源」「AI 分析」两个选择器；AI 分析默认「跟随全局」并写出当前全局智能体
 *   2. 没就绪的智能体列出来、灰掉、写明原因，点了不生效
 *   3. 种子词模式没填产品规格时有提示；展开后能填产品规格，能看到没配好的补充词源和原因
 *   4. 提交的请求体带上 source / agent / cross_sources / product_text
 *   5. 手机宽度不横向溢出
 *
 * 跑：HARNESS_PORT=5299 node e2e/keyword-strategy-form.mjs
 */
import assert from "node:assert/strict";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";

import { WsCDP, chromeArgs, click, delay, evaluate, waitFor } from "./cdp.mjs";
import { ORIGIN, startHarness } from "./harnessServer.mjs";

const pickers = `[...document.querySelectorAll(".kws-page .mkx-src .dsx-picker")]`;
const menuItems = `[...document.querySelectorAll(".dsx-menu .dsx-menu-item")]`;

async function setInput(send, sel, value) {
  await evaluate(send, `(() => {
    const el = document.querySelector(${JSON.stringify(sel)});
    const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto, "value").set.call(el, ${JSON.stringify(value)});
    el.dispatchEvent(new Event("input", { bubbles: true }));
  })()`);
}

async function run() {
  const harness = await startHarness();
  const profile = await mkdtemp(path.join(os.tmpdir(), "ivyea-kws-form-profile-"));
  const { cdp, chrome } = await WsCDP.launch(chromeArgs(profile));
  const shots = process.env.SHOT_DIR || os.tmpdir();
  try {
    const { targetId } = await cdp.send("Target.createTarget", { url: "about:blank" });
    const { sessionId } = await cdp.send("Target.attachToTarget", { targetId, flatten: true });
    const send = (method, params = {}) => cdp.send(method, params, sessionId);
    const errors = [];
    cdp.on("Runtime.exceptionThrown", (params, s) => {
      if (s === sessionId) errors.push(params.exceptionDetails?.exception?.description || params.exceptionDetails?.text);
    });
    await Promise.all([send("Page.enable"), send("Runtime.enable")]);
    await send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
    await send("Page.navigate", { url: ORIGIN + "/?r=/keywords" });
    await waitFor(send, `${pickers}.length === 3 && ${pickers}[1].innerText.includes("Ivyea Agent")`, "三个选择器且读到选项", 60_000);

    // 1
    const labels = await evaluate(send, `${pickers}.map((b) => b.innerText.replace(/\\s+/g, " "))`);
    assert.ok(labels[0].includes("数据源") && labels[0].includes("Sorftime"), labels[0]);
    assert.ok(labels[1].includes("AI 分析") && labels[1].includes("跟随全局（Ivyea Agent）"), labels[1]);

    // 2
    await evaluate(send, `${pickers}[1].click()`);
    await waitFor(send, `${menuItems}.length === 4`, "智能体菜单四项");
    const codex = await evaluate(send, `(() => { const b = ${menuItems}.find((x) => x.innerText.includes("Codex")); return { dis: b.disabled, t: b.innerText }; })()`);
    assert.ok(codex.dis && codex.t.includes("本机没装 codex"), JSON.stringify(codex));
    await evaluate(send, `${menuItems}.find((x) => x.innerText.includes("Codex")).click()`);
    await delay(150);
    assert.ok(await evaluate(send, `!!document.querySelector(".dsx-menu")`), "点灰掉的项菜单不该关");
    await evaluate(send, `${menuItems}.find((x) => x.innerText.includes("Claude Code")).click()`);
    await waitFor(send, `${pickers}[1].innerText.includes("Claude Code")`, "选中 Claude Code");

    // 3
    await evaluate(send, `[...document.querySelectorAll(".kws-page .dsx-seg button, .kws-page [role=tab], .kws-page button")].find((b) => b.innerText.trim() === "种子词").click()`);
    await waitFor(send, `document.querySelector(".kws-page").innerText.includes("种子词模式没有 Listing 可读")`, "种子词缺规格提示");
    await click(send, ".kws-more-btn");
    await waitFor(send, `!!document.querySelector(".kws-textarea")`, "产品规格输入框");
    const body = await evaluate(send, `document.querySelector(".kws-more-body").innerText`);
    assert.ok(body.includes("卖家精灵：没配 API Key"), body);
    await setInput(send, ".kws-textarea", "36MP trail camera. No Wi-Fi, no cellular. 8x AA.");
    await waitFor(send, `!document.querySelector(".kws-page").innerText.includes("种子词模式没有 Listing 可读")`, "填了规格提示消失");
    await setInput(send, ".mkx-q input", "trail camera");
    await delay(300);
    await writeFile(path.join(shots, "keyword-strategy-form.png"),
      Buffer.from((await send("Page.captureScreenshot", { format: "png" })).data, "base64"));

    // 4
    await evaluate(send, `[...document.querySelectorAll(".kws-page button")].find((b) => b.innerText.trim() === "生成策略").click()`);
    await waitFor(send, `!!window.__lastInsightStart`, "提交请求");
    const sent = await evaluate(send, `window.__lastInsightStart`);
    assert.equal(sent.kind, "keyword_strategy");
    assert.equal(sent.params.source, "sorftime");
    assert.equal(sent.params.agent, "claude");
    assert.deepEqual(sent.params.cross_sources, []);
    assert.equal(sent.params.mode, "keyword");
    assert.ok(sent.params.product_text.includes("No Wi-Fi"), sent.params.product_text);

    // 5
    await send("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
    await send("Page.navigate", { url: ORIGIN + "/?r=/keywords" });
    await waitFor(send, `${pickers}.length === 3`, "手机宽度三个选择器", 20_000);
    await delay(300);
    const overflow = await evaluate(send, `document.documentElement.scrollWidth - document.documentElement.clientWidth`);
    assert.ok(overflow <= 1, `手机宽度横向溢出 ${overflow}px`);
    // 卡片 overflow:hidden 会把溢出藏起来，scrollWidth 量不到 —— 逐个量选择器有没有被卡片裁掉
    const clipped = await evaluate(send, `(() => {
      const card = document.querySelector(".kws-page .mkx-hero").getBoundingClientRect();
      return ${pickers}.filter((b) => b.getBoundingClientRect().right > card.right + 0.5).map((b) => b.innerText);
    })()`);
    assert.deepEqual(clipped, [], "手机宽度选择器被裁掉：" + clipped.join(" | "));
    await writeFile(path.join(shots, "keyword-strategy-form-mobile.png"),
      Buffer.from((await send("Page.captureScreenshot", { format: "png" })).data, "base64"));

    assert.deepEqual(errors, []);
    console.log("keyword-strategy-form: ok");
  } finally {
    chrome.kill("SIGKILL");
    harness.kill("SIGTERM");
    await rm(profile, { recursive: true, force: true }).catch(() => undefined);
  }
}

run().catch((e) => { console.error(e); process.exit(1); });
