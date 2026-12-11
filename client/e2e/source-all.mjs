/**
 * 「全部已接的」（数据源下拉第一项，ADR-0072）在四个报告页上点一遍真实 <App/>。
 *
 * 钉住的事（2026-12-10 维护者：「选品分析的数据源没有全部已接的选项啊，市场调研，打法推荐，关键词策略也是，
 * 这样岂不是没法做交叉验证？」）：
 *   1. 市场调研 / 打法推荐：下拉第一项是「全部已接的」，小字写谁出报告、几家核对；选它后按钮上写「全部已接的」，
 *      生成时请求带上其余已接的那几家（cross_sources），选回某一家就不带
 *   2. 旧的「交叉验证」小窗和按钮旁的小标签没有了（两个入口说同一件事）
 *   3. 关键词策略：下拉有「全部已接的」，选它提交 source = "all"
 *   4. 选品：没手动选过时默认就是「全部已接的」（= 加这一项之前「默认那家 + 自动交叉验证」）
 *
 * 跑：HARNESS_PORT=5299 node e2e/source-all.mjs
 */
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import os from "node:os";
import path from "node:path";

import { WsCDP, chromeArgs, delay, evaluate, waitFor } from "./cdp.mjs";
import { ORIGIN, startHarness } from "./harnessServer.mjs";

const menuItems = `[...document.querySelectorAll(".dsx-menu .dsx-menu-item")]`;

// 把页面发出去的请求体记下来（mockApi 已经接管了 fetch，这里再套一层只记录、照样转发）
const RECORD = `(() => {
  if (window.__bodies) return;
  window.__bodies = [];
  const orig = window.fetch;
  window.fetch = (u, init) => {
    try { if (init && init.body) window.__bodies.push({ url: String(u), body: JSON.parse(String(init.body)) }); } catch {}
    return orig(u, init);
  };
})()`;

// 最近一次带 cross_sources 的提交：统一报告走 axios（mockApi 记在 __lastInsightStart），老流程走 fetch（上面记的）
const LAST = `(() => {
  const ins = window.__lastInsightStart && window.__lastInsightStart.params;
  const f = (window.__bodies || []).filter((x) => "cross_sources" in (x.body.params || x.body)).pop();
  const fb = f && (f.body.params || f.body);
  return (ins && "cross_sources" in ins) ? ins : (fb || null);   // 每次导航整页重载，两处记录都是这一页的
})()`;

async function setInput(send, sel, value) {
  await evaluate(send, `(() => {
    const el = document.querySelector(${JSON.stringify(sel)});
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(el, ${JSON.stringify(value)});
    el.dispatchEvent(new Event("input", { bubbles: true }));
  })()`);
}

async function reportPage(send, route, input, button) {
  await send("Page.navigate", { url: ORIGIN + `/?r=${route}` });
  const picker = `document.querySelector(".mkx-src .dsx-picker")`;
  await waitFor(send, `!!${picker}`, `${route} 数据源下拉`, 60_000);
  await evaluate(send, RECORD);
  // 2
  assert.equal(await evaluate(send, `document.querySelectorAll(".xc-chip, .xc-card").length`), 0, `${route} 旧交叉验证入口还在`);
  // 1：第一项 + 小字
  await evaluate(send, `${picker}.click()`);
  await waitFor(send, `${menuItems}.length >= 2`, `${route} 菜单`);
  const first = await evaluate(send, `(() => { const b = ${menuItems}[0]; return { t: b.innerText.replace(/\\s+/g, " "), dis: b.disabled }; })()`);
  assert.ok(first.t.startsWith("全部已接的") && first.t.includes("出报告") && first.t.includes("2 家交叉验证"), JSON.stringify(first));
  assert.equal(first.dis, false);
  await evaluate(send, `${menuItems}[0].click()`);
  await waitFor(send, `${picker}.innerText.includes("全部已接的")`, `${route} 选中全部已接的`);
  await setInput(send, ".mkx-q input", input);
  await delay(200);
  await evaluate(send, `[...document.querySelectorAll(".mkx-row button")].find((b) => b.innerText.trim() === ${JSON.stringify(button)}).click()`);
  await waitFor(send, `!!${LAST}`, `${route} 提交`);
  const sent = await evaluate(send, LAST);
  assert.deepEqual(sent.cross_sources, ["sellersprite"], `${route} 应带上其余已接的：${JSON.stringify(sent)}`);
  return picker;
}

async function run() {
  const harness = await startHarness();
  const profile = await mkdtemp(path.join(os.tmpdir(), "ivyea-src-all-profile-"));
  const { cdp, chrome } = await WsCDP.launch(chromeArgs(profile));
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

    // 1 + 2：市场调研
    const picker = await reportPage(send, "/market", "yoga mat", "生成报告");
    // 选回某一家：不再带交叉验证
    await send("Page.navigate", { url: ORIGIN + "/?r=/market" });
    await waitFor(send, `!!${picker} && ${picker}.innerText.includes("全部已接的")`, "刷新后仍记得全部已接的", 30_000);
    await evaluate(send, RECORD);
    await evaluate(send, `${picker}.click()`);
    await waitFor(send, `${menuItems}.length >= 2`, "菜单");
    await evaluate(send, `${menuItems}.find((b) => b.innerText.trim().startsWith("Sorftime")).click()`);
    await waitFor(send, `${picker}.innerText.includes("Sorftime")`, "选回 Sorftime");
    await setInput(send, ".mkx-q input", "yoga mat");
    await delay(200);
    await evaluate(send, `[...document.querySelectorAll(".mkx-row button")].find((b) => b.innerText.trim() === "生成报告").click()`);
    await waitFor(send, `!!${LAST}`, "单源提交");
    const single = await evaluate(send, LAST);
    assert.deepEqual(single.cross_sources, [], "选了某一家就不该交叉验证");

    // 1：打法推荐（新流程以前不做交叉验证，现在同样带上）
    await reportPage(send, "/playbook", "yoga mat", "生成打法");

    // 3：关键词策略
    await send("Page.navigate", { url: ORIGIN + "/?r=/keywords" });
    const kp = `document.querySelector(".kws-page .mkx-src .dsx-picker")`;
    await waitFor(send, `!!${kp} && !!document.querySelector(".kws-page .mkx-src .dsx-picker + .dsx-picker, .kws-page .mkx-src .dsx-pop-wrap")`, "关键词策略下拉", 60_000);
    await evaluate(send, `${kp}.click()`);
    await waitFor(send, `${menuItems}.length >= 4`, "关键词策略数据源菜单");
    const kFirst = await evaluate(send, `${menuItems}[0].innerText.replace(/\\s+/g, " ")`);
    assert.ok(kFirst.startsWith("全部已接的") && kFirst.includes("Sorftime 出报告") && kFirst.includes("3 家交叉验证"), kFirst);
    await evaluate(send, `${menuItems}[0].click()`);
    await waitFor(send, `${kp}.innerText.includes("全部已接的")`, "关键词策略选中全部已接的");
    await setInput(send, ".mkx-q input", "B0TESTASIN");
    await delay(200);
    await evaluate(send, `[...document.querySelectorAll(".kws-page button")].find((b) => b.innerText.trim() === "生成策略").click()`);
    await waitFor(send, `!!window.__lastInsightStart && window.__lastInsightStart.kind === "keyword_strategy"`, "关键词策略提交");
    assert.equal(await evaluate(send, `window.__lastInsightStart.params.source`), "all");

    // 4：选品默认「全部已接的」
    await send("Page.navigate", { url: ORIGIN + "/?r=/tools" });
    const sp = `document.querySelector(".sel .sel-find-row .dsx-picker")`;
    await waitFor(send, `!!${sp} && ${sp}.innerText.includes("全部已接的")`, "选品默认全部已接的", 60_000);

    assert.deepEqual(errors, []);
    console.log("source-all: ok");
  } finally {
    chrome.kill("SIGKILL");
    harness.kill("SIGTERM");
    await rm(profile, { recursive: true, force: true }).catch(() => undefined);
  }
}

run().catch((e) => { console.error(e); process.exit(1); });
