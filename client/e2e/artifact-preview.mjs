/**
 * 产物预览（2026-12-16）：在真实 <App/> 里跑（验证台）。
 *
 * 钉住的事：
 *   1. 回答里的表格 / HTML / 流程图出「预览」按钮；流程图真的画出来（mermaid → <img> 里的 svg）
 *   2. HTML 静态档脚本不跑；切到「运行」脚本跑了，但读不到 ops 的 cookie（不透明来源）
 *   3. 右侧栏「文件」列出「对话里的」三样 + Agent 写出的文件；Excel 多工作表能切、截断有说明；PPT 逐页
 *   4. 全屏铺满视口；手机宽不横向溢出
 *
 * 跑：HARNESS_PORT=5298 node e2e/artifact-preview.mjs
 *
 * 路由写成 `/console?session=s3&`：验证台会在后面再拼一个 `?t=主题`，不加 & 的话会话 id 会被读成
 * `s3?t=…`，会话详情有兜底能打开，但文件列表请求对不上假接口、永远是空的。
 */
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import os from "node:os";
import path from "node:path";

import { WsCDP, chromeArgs, delay, evaluate, waitFor } from "./cdp.mjs";
import { ORIGIN, startHarness } from "./harnessServer.mjs";

async function page(cdp, w, h, theme, route, ready, mobile = false) {
  const { targetId } = await cdp.send("Target.createTarget", { url: "about:blank" });
  const { sessionId } = await cdp.send("Target.attachToTarget", { targetId, flatten: true });
  const send = (method, params = {}) => cdp.send(method, params, sessionId);
  await Promise.all([send("Page.enable"), send("Runtime.enable")]);
  await send("Emulation.setDeviceMetricsOverride", { width: w, height: h, deviceScaleFactor: 1, mobile });
  await send("Page.navigate", { url: `${ORIGIN}/?t=${theme}&r=${encodeURIComponent(route)}` });
  await waitFor(send, ready, route, 120_000);
  await delay(1200);
  return { send, close: () => cdp.send("Target.closeTarget", { targetId }) };
}

const click = (sel, text) => `(() => { const el = [...document.querySelectorAll(${JSON.stringify(sel)})]
  .find((x) => !${JSON.stringify(text || "")} || x.textContent.includes(${JSON.stringify(text || "")})); el && el.click(); return !!el; })()`;

async function run() {
  const harness = await startHarness();
  const profile = await mkdtemp(path.join(os.tmpdir(), "ivyea-apv-"));
  const { cdp, chrome } = await WsCDP.launch(chromeArgs(profile));
  try {
    let p = await page(cdp, 1440, 900, "ivy-light", "/console?session=s3&", `!!document.querySelector(".md-pv-btn")`);
    await evaluate(p.send, `(() => { const b = [...document.querySelectorAll("button")].find((x) => x.textContent.trim() === "跳过"); b && b.click(); return 1; })()`);
    const btns = JSON.parse(await evaluate(p.send, `JSON.stringify([...document.querySelectorAll(".cc-answer .md-pv-btn")].map((b) => b.textContent))`));
    assert.ok(btns.includes("放大看 · 下载 Excel") && btns.includes("预览网页") && btns.includes("预览流程图"), JSON.stringify(btns));

    // 1. 流程图
    await evaluate(p.send, click(".md-pv-btn", "预览流程图"));
    await waitFor(p.send, `!!document.querySelector(".apv-drawer .apv-img")`, "流程图画出来", 60_000);
    const mmd = await evaluate(p.send, `document.querySelector(".apv-drawer .apv-img").naturalWidth`);
    assert.ok(mmd > 50, `流程图有尺寸：${mmd}`);
    assert.equal(await evaluate(p.send, `document.querySelector(".apv-drawer .m-title").textContent`), "流程");
    await evaluate(p.send, click(".apv-drawer .cc-rail-close[aria-label='关闭']"));

    // 2. HTML 两档
    await evaluate(p.send, click(".md-pv-btn", "预览网页"));
    await waitFor(p.send, `!!document.querySelector(".apv-drawer iframe.apv-html")`, "HTML 预览", 20_000);
    await delay(600);
    const f1 = await evaluate(p.send, `JSON.stringify({ sb: document.querySelector(".apv-html").getAttribute("sandbox"), t: document.querySelector(".apv-html").contentDocument?.body?.innerText })`);
    const st = JSON.parse(f1);
    assert.equal(st.sb, "allow-same-origin");
    assert.equal(st.t, "静态", `静态档脚本不该跑：${st.t}`);
    // 运行档的文档对父页面是不透明来源，读不了它的 DOM：让页面里的脚本自己把结果 postMessage 出来
    await evaluate(p.send, `(() => { window.__apv = []; addEventListener("message", (e) => window.__apv.push(String(e.data))); return 1; })()`);
    await evaluate(p.send, click(".apv-seg button", "运行"));
    await delay(1200);
    const sb2 = await evaluate(p.send, `document.querySelector(".apv-html").getAttribute("sandbox")`);
    assert.equal(sb2, "allow-scripts");
    assert.equal(await evaluate(p.send, `document.querySelector(".apv-html").contentDocument === null`), true, "运行档对父页面是不透明来源");
    const ran = await evaluate(p.send, `window.__apv.join("|")`);
    assert.ok(/脚本跑了/.test(ran) && !/有cookie/.test(ran) && /碰不到父页面/.test(ran), `运行档：脚本跑了、拿不到 cookie、碰不到父页面：${ran}`);
    assert.ok(await evaluate(p.send, `!!document.querySelector(".apv-runnote")`), "运行档有说明");
    // 全屏
    await evaluate(p.send, click(".apv-drawer .cc-rail-close[aria-label='全屏']"));
    await delay(300);
    const fw = await evaluate(p.send, `document.querySelector(".apv-drawer").getBoundingClientRect().width`);
    assert.ok(fw >= 1430, `全屏铺满：${fw}`);
    await evaluate(p.send, `document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }))`);
    await delay(200);
    assert.ok(await evaluate(p.send, `!document.querySelector(".apv-drawer.full") && !!document.querySelector(".apv-drawer")`), "Esc 先退全屏");
    await evaluate(p.send, `document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }))`);
    await delay(200);
    assert.ok(await evaluate(p.send, `!document.querySelector(".apv-drawer")`), "再按 Esc 关掉");

    // 表格
    await evaluate(p.send, click(".md-pv-btn", "放大看"));
    await waitFor(p.send, `!!document.querySelector(".apv-drawer .apv-grid")`, "表格", 10_000);
    const grid = JSON.parse(await evaluate(p.send, `JSON.stringify([...document.querySelectorAll(".apv-drawer .apv-grid tr")].map((r) => [...r.children].map((c) => c.textContent)))`));
    assert.deepEqual(grid[0], ["词根", "花费", "订单"]);
    assert.equal(grid.length, 3);
    assert.ok(await evaluate(p.send, `[...document.querySelectorAll(".apv-drawer button")].some((b) => b.textContent === "下载 Excel")`));
    await evaluate(p.send, click(".apv-drawer .cc-rail-close[aria-label='关闭']"));

    // 3. 右侧栏「文件」
    await evaluate(p.send, `(() => { const t = [...document.querySelectorAll(".cc-rail-tab")].find((x) => x.getAttribute("aria-label") === "文件"); t && t.click(); return !!t; })()`);
    await waitFor(p.send, `!!document.querySelector(".cr-inline-arts")`, "对话里的", 10_000);
    const inl = JSON.parse(await evaluate(p.send, `JSON.stringify([...document.querySelectorAll(".cr-inline-arts li")].map((l) => [l.querySelector(".cr-file-act").textContent, l.querySelector(".cr-file-label").textContent]))`));
    assert.deepEqual(inl.slice(0, 3), [["表格", "词根花费"], ["网页", "看板"], ["流程图", "流程"]], JSON.stringify(inl));
    // Excel（文件列表是另一个请求，等它到）
    await waitFor(p.send, `[...document.querySelectorAll(".cr-files li")].some((l) => l.textContent.includes("明细.xlsx"))`, "文件列表", 20_000);
    await evaluate(p.send, `(() => { const li = [...document.querySelectorAll(".cr-files:not(.cr-inline-arts) li")].find((l) => l.textContent.includes("明细.xlsx")); li.querySelector("button.cr-file-btn").click(); return 1; })()`);
    await waitFor(p.send, `!!document.querySelector(".apv-drawer .apv-tabs")`, "Excel 工作表", 10_000);
    const sh = JSON.parse(await evaluate(p.send, `JSON.stringify({ tabs: [...document.querySelectorAll(".apv-tab")].map((t) => t.textContent),
      trunc: document.querySelector(".apv-trunc")?.textContent, num: getComputedStyle(document.querySelector(".apv-grid td.num")).textAlign })`));
    assert.deepEqual(sh.tabs, ["销量", "汇总"]);
    assert.ok(/共 1200 行/.test(sh.trunc || ""), sh.trunc);
    assert.equal(sh.num, "right");
    await evaluate(p.send, click(".apv-tab", "汇总"));
    await delay(200);
    assert.ok(await evaluate(p.send, `document.querySelector(".apv-grid").textContent.includes("1332.5")`), "切到汇总");
    await evaluate(p.send, click(".apv-drawer .cc-rail-close[aria-label='关闭']"));
    // PPT
    await evaluate(p.send, `(() => { const li = [...document.querySelectorAll(".cr-files:not(.cr-inline-arts) li")].find((l) => l.textContent.includes("汇报.pptx")); li.querySelector("button.cr-file-btn").click(); return 1; })()`);
    await waitFor(p.send, `document.querySelectorAll(".apv-slide").length === 2`, "PPT 两页", 10_000);
    assert.ok(await evaluate(p.send, `document.querySelector(".apv-slide-notes").textContent.includes("讲 2 分钟")`));
    assert.ok(await evaluate(p.send, `document.querySelectorAll(".apv-slide")[1].textContent.includes("只有图片")`));
    await evaluate(p.send, click(".apv-drawer .cc-rail-close[aria-label='关闭']"));
    // 压缩包仍然只能下载
    assert.ok(await evaluate(p.send, `(() => { const li = [...document.querySelectorAll(".cr-files li")].find((l) => l.textContent.includes("压缩包.zip")); return li.querySelector("button.cr-file-btn").disabled; })()`));
    await p.close();

    // 4. 手机宽
    p = await page(cdp, 390, 844, "zhumo-light", "/console?session=s3&", `!!document.querySelector(".md-pv-btn")`, true);
    await evaluate(p.send, `(() => { const b = [...document.querySelectorAll("button")].find((x) => x.textContent.trim() === "跳过"); b && b.click(); return 1; })()`);
    await evaluate(p.send, click(".md-pv-btn", "预览网页"));
    await waitFor(p.send, `!!document.querySelector(".apv-drawer")`, "手机预览", 10_000);
    const m = JSON.parse(await evaluate(p.send, `JSON.stringify({ w: document.querySelector(".apv-drawer").getBoundingClientRect().width,
      head: document.querySelector(".apv-drawer .m-head").scrollWidth - document.querySelector(".apv-drawer .m-head").clientWidth })`));
    assert.ok(m.w <= 390 && m.head <= 1, `手机不溢出：${JSON.stringify(m)}`);
    await p.close();
    console.log("artifact-preview OK");
  } finally {
    chrome.kill("SIGKILL");
    harness.kill("SIGTERM");
    await delay(300);
    await rm(profile, { recursive: true, force: true });
  }
}

run().catch((e) => { console.error(e); process.exit(1); });
