/**
 * 市场调研 / 打法推荐 / 关键词策略：点开一份历史报告后有「收起报告」，点了回到表单 + 历史列表（2026-12-15 维护者：找不到收起返回的按钮）。
 *
 * 跑：HARNESS_PORT=5298 node e2e/report-back.mjs
 */
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import os from "node:os";
import path from "node:path";

import { WsCDP, chromeArgs, delay, evaluate, waitFor } from "./cdp.mjs";
import { ORIGIN, startHarness } from "./harnessServer.mjs";

async function page(cdp, route) {
  const { targetId } = await cdp.send("Target.createTarget", { url: "about:blank" });
  const { sessionId } = await cdp.send("Target.attachToTarget", { targetId, flatten: true });
  const send = (method, params = {}) => cdp.send(method, params, sessionId);
  await Promise.all([send("Page.enable"), send("Runtime.enable")]);
  await send("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
  await send("Page.navigate", { url: `${ORIGIN}/?t=zhumo-light&r=${encodeURIComponent(route)}` });
  await waitFor(send, `!!document.querySelector(".dsx-head")`, route, 120_000);
  await delay(1500);
  return { send, close: () => cdp.send("Target.closeTarget", { targetId }) };
}

async function run() {
  const harness = await startHarness();
  const profile = await mkdtemp(path.join(os.tmpdir(), "ivyea-report-back-"));
  const { cdp, chrome } = await WsCDP.launch(chromeArgs(profile));
  try {
    // [路由, 点第几条]：-1 = 最后一条（市场调研 / 打法推荐的最后一条是旧格式的流式报告，走另一套视图）
    for (const [route, k] of [["/market", 0], ["/market", -1], ["/playbook", 0], ["/playbook", -1], ["/keywords", 0]]) {
      const p = await page(cdp, route);
      const rows = `document.querySelectorAll(".rh-inline .rh-grid > *")`;
      await waitFor(p.send, `${rows}.length > 0`, `${route} 历史列表`, 30_000);
      await evaluate(p.send, `(() => { const rs = ${rows}; const r = rs[${k} < 0 ? rs.length + ${k} : ${k}]; (r.matches("button") ? r : (r.querySelector(".ins-row, .rh-row") || r)).click(); return 1; })()`);
      await waitFor(p.send, `!!document.querySelector(".sel-back")`, `${route} 打开报告后有收起按钮`, 20_000);
      assert.equal(await evaluate(p.send, `${rows}.length`), 0, `${route} 打开报告时历史收进抽屉`);
      await evaluate(p.send, `(() => { document.querySelector(".sel-back").click(); return 1; })()`);
      await waitFor(p.send, `${rows}.length > 0 && !document.querySelector(".sel-back")`, `${route} 收起后回到历史列表`, 10_000);
      await p.close();
      console.log("ok", route, k);
    }
    console.log("report-back OK");
  } finally {
    chrome.kill("SIGKILL");
    harness.kill("SIGTERM");
    await delay(300);
    await rm(profile, { recursive: true, force: true });
  }
}

run().catch((e) => { console.error(e); process.exit(1); });
