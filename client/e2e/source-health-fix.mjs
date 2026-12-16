/**
 * 数据源接口健康：每条问题上的「让智能体修」「重新检查」（2026-12-16）。
 *
 * 钉住的是：
 *   1. 问题行里有两个按钮；名字是「每周实测」不是「金丝雀」；
 *   2. 点「让智能体修」→ 修复弹窗接管（排查中 → 出 diff 待审核），不受「报错自动弹修复」开关管（验证台里那个开关是关的）；
 *      这种任务的失败页不给「重试」（重试要回连接中心重新取接口样本）；
 *   3. 放弃后点「重新检查」→ 这条消失，状态变「没发现变化」。
 */
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import os from "node:os";
import path from "node:path";

import { WsCDP, chromeArgs, delay, evaluate, waitFor } from "./cdp.mjs";
import { ORIGIN, startHarness } from "./harnessServer.mjs";

async function run() {
  const harness = await startHarness();
  const profile = await mkdtemp(path.join(os.tmpdir(), "ivyea-source-fix-"));
  const { cdp, chrome } = await WsCDP.launch(chromeArgs(profile));
  try {
    const { targetId } = await cdp.send("Target.createTarget", { url: "about:blank" });
    const { sessionId } = await cdp.send("Target.attachToTarget", { targetId, flatten: true });
    const send = (method, params = {}) => cdp.send(method, params, sessionId);
    await Promise.all([send("Page.enable"), send("Runtime.enable")]);
    await send("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
    await send("Page.navigate", { url: `${ORIGIN}/?t=zhumo-light&sorftime=1&r=${encodeURIComponent("/hub-settings")}` });
    await waitFor(send, `!!document.querySelector(".content")`, "页面", 120_000);
    // 市场数据那张卡可能是收着的：点开
    await waitFor(send, `!!document.querySelector(".cnx-health") || [...document.querySelectorAll("button, summary")].some((b) => /市场数据/.test(b.textContent))`, "市场数据卡", 30_000);
    await evaluate(send, `(() => { if (!document.querySelector(".cnx-health")) [...document.querySelectorAll("button, summary")].find((b) => /市场数据/.test(b.textContent)).click(); return 1; })()`);
    await waitFor(send, `document.querySelectorAll(".cnx-health-acts button").length === 2`, "问题行的两个按钮", 20_000);

    const block = `document.querySelector(".cnx-health")`;
    const text = await evaluate(send, `${block}.innerText`);
    assert.ok(!text.includes("金丝雀"), "不该再出现「金丝雀」");
    assert.match(text, /每周实测/);

    // 2. 让智能体修 → 弹窗接管
    await evaluate(send, `(() => { [...document.querySelectorAll(".cnx-health-acts button")].find((b) => b.textContent.includes("让智能体修")).click(); return 1; })()`);
    await waitFor(send, `document.body.innerText.includes("AI 正在排查")`, "排查中弹窗", 10_000);
    await waitFor(send, `[...document.querySelectorAll("button")].some((b) => b.textContent.includes("应用并重启"))`, "出 diff 待审核", 15_000);
    assert.match(await evaluate(send, `document.body.innerText`), /parse\.py/, "弹窗里有改动的文件 / diff");
    await evaluate(send, `(() => { [...document.querySelectorAll("button")].find((b) => b.textContent.trim() === "放弃").click(); return 1; })()`);
    await waitFor(send, `!document.body.innerText.includes("应用并重启")`, "放弃后弹窗关掉", 5_000);

    // 3. 重新检查 → 消失
    await evaluate(send, `(() => { [...document.querySelectorAll(".cnx-health-acts button")].find((b) => b.textContent.includes("重新检查")).click(); return 1; })()`);
    await waitFor(send, `!document.querySelector(".cnx-health-list") && ${block}.innerText.includes("没发现变化")`, "重新检查后问题消失", 10_000);
    console.log("source-health-fix OK");
  } finally {
    chrome.kill("SIGKILL");
    harness.kill("SIGTERM");
    await delay(300);
    await rm(profile, { recursive: true, force: true });
  }
}

run().catch((e) => { console.error(e); process.exit(1); });
