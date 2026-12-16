/**
 * 市场调研 / 打法推荐 / 关键词策略的历史记录（2026-12-15 维护者：找不到收起返回的按钮；历史按钮和侧边栏也优化一下）：
 *   1. 点开一份历史报告后有「收起报告」，点了回到表单 + 历史列表
 *   2. 点开旧格式（流式）的历史报告不会再多存一份（以前每点开一次多一条重复记录）
 *   3. 看报告时页头「历史」按钮打开抽屉：正在看的那份高亮且只有一份，按钮是按下的；Esc 关
 *   4. 「清空」要点两下：第一下只变成「确认清空 N 份」
 *   5. 搜索：搜不到给一句话，清掉恢复
 *   6. 分析工具（ASIN 深度审计、广告搜索词诊断）的历史也是同一套条目：点整行查看，删除在条目里，没有挤在一起的「查看 / 删除」按钮
 *   7. 选品分析的评估记录是卡片：勾两份出「对比 2 份」，点勾选框不会打开报告；专项分析的最近报告也是卡片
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
      const before = await evaluate(p.send, `${rows}.length`);
      await evaluate(p.send, `(() => { const rs = ${rows}; const r = rs[${k} < 0 ? rs.length + ${k} : ${k}]; (r.matches("button") ? r : (r.querySelector(".rh-row") || r)).click(); return 1; })()`);
      await waitFor(p.send, `!!document.querySelector(".sel-back")`, `${route} 打开报告后有收起按钮`, 20_000);
      assert.equal(await evaluate(p.send, `${rows}.length`), 0, `${route} 打开报告时历史收进抽屉`);
      await evaluate(p.send, `(() => { document.querySelector(".sel-back").click(); return 1; })()`);
      await waitFor(p.send, `${rows}.length > 0 && !document.querySelector(".sel-back")`, `${route} 收起后回到历史列表`, 10_000);
      assert.equal(await evaluate(p.send, `${rows}.length`), before, `${route} 打开再收起，历史条数不该变（旧格式报告被重复保存）`);

      // 抽屉：重新打开同一份 → 历史按钮 → 抽屉里高亮的就是它
      await evaluate(p.send, `(() => { const rs = ${rows}; rs[${k} < 0 ? rs.length + ${k} : ${k}].click(); return 1; })()`);
      await waitFor(p.send, `!!document.querySelector(".sel-back")`, `${route} 再打开`, 20_000);
      await evaluate(p.send, `(() => { document.querySelector(".rh-btn").click(); return 1; })()`);
      await waitFor(p.send, `document.querySelector(".rh-drawer.open") && document.querySelector(".rh-btn").getAttribute("aria-pressed") === "true"`, `${route} 抽屉打开`, 5_000);
      assert.equal(await evaluate(p.send, `document.querySelectorAll(".rh-drawer .rh-row.is-on").length`), 1, `${route} 抽屉里正在看的那份高亮且只有一份`);
      if (await evaluate(p.send, `!!document.querySelector(".rh-drawer .rh-clear")`)) {
        await evaluate(p.send, `(() => { document.querySelector(".rh-drawer .rh-clear").click(); return 1; })()`);
        assert.match(await evaluate(p.send, `document.querySelector(".rh-drawer .rh-clear").textContent`), /^确认清空 \d+ 份$/, `${route} 清空要确认`);
        assert.equal(await evaluate(p.send, `document.querySelectorAll(".rh-drawer .rh-row").length`), before, `${route} 点一下清空不该删`);
      }
      await p.send("Input.dispatchKeyEvent", { type: "keyDown", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27 });
      await waitFor(p.send, `!document.querySelector(".rh-drawer.open")`, `${route} Esc 关抽屉`, 5_000);
      await p.close();
      console.log("ok", route, k);
    }
    // 5：搜索（市场调研的演示数据有 9 条，够出搜索框）
    const p = await page(cdp, "/market");
    await waitFor(p.send, `!!document.querySelector(".rh-inline .rh-search input")`, "搜索框", 30_000);
    const type = (v) => evaluate(p.send, `(() => { const i = document.querySelector(".rh-inline .rh-search input");
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(i, ${JSON.stringify(v)}); i.dispatchEvent(new Event("input", { bubbles: true })); return 1; })()`);
    const all = await evaluate(p.send, `document.querySelectorAll(".rh-inline .rh-row").length`);
    await type("yoga");
    await waitFor(p.send, `[...document.querySelectorAll(".rh-inline .rh-row b")].every((b) => /yoga/i.test(b.textContent)) && document.querySelectorAll(".rh-inline .rh-row").length > 0`, "搜 yoga", 5_000);
    await type("zzz-none");
    await waitFor(p.send, `!!document.querySelector(".rh-inline .rh-empty")`, "搜不到", 5_000);
    await type("");
    await waitFor(p.send, `document.querySelectorAll(".rh-inline .rh-row").length === ${all}`, "清掉恢复", 5_000);
    await p.close();

    // 6：分析工具的两处历史
    const t = await page(cdp, "/tools");
    await waitFor(t.send, `document.querySelectorAll(".rh-btn").length >= 2`, "分析工具历史按钮", 30_000);
    await evaluate(t.send, `(() => { document.querySelectorAll(".rh-btn").forEach((b) => b.click()); return 1; })()`);
    await waitFor(t.send, `document.querySelectorAll(".rh-panel").length === 3 && document.querySelectorAll(".rh-panel .rh-row").length >= 4`, "审计 + 搜索词诊断 + 选品评估三块历史面板", 15_000);
    const bad = await evaluate(t.send, `[...document.querySelectorAll(".rh-panel button")].filter((b) => /^(查看|删除|✕)$/.test(b.textContent.trim())).length`);
    assert.equal(bad, 0, "历史面板里不该再有单独的「查看 / 删除」按钮");
    assert.equal(await evaluate(t.send, `[...document.querySelectorAll(".rh-btn")].every((b) => b.getAttribute("aria-pressed") === "true")`), true, "历史按钮是按下的");

    // 7：选品评估记录
    const selRows = `[...document.querySelectorAll(".rh-panel")].find((x) => x.textContent.includes("评估记录"))`;
    await waitFor(t.send, `!!(${selRows}) && (${selRows}).querySelectorAll(".rh-pick:not(:disabled)").length >= 2`, "评估记录卡片", 15_000);
    assert.equal(await evaluate(t.send, `!!document.querySelector(".sel-hist")`), false, "评估记录不该还是表格");
    await evaluate(t.send, `(() => { const p = ${selRows}; const c = p.querySelectorAll(".rh-pick:not(:disabled)"); c[0].click(); c[1].click(); return 1; })()`);
    await waitFor(t.send, `[...(${selRows}).querySelectorAll("button")].some((b) => b.textContent.includes("对比 2 份"))`, "勾两份出对比", 5_000);
    assert.equal(await evaluate(t.send, `!!(${selRows})`), true, "点勾选框不该打开报告（面板还在）");
    assert.ok(await evaluate(t.send, `document.querySelectorAll(".rh-list .rh-row").length`) >= 3, "专项分析的最近报告是卡片");
    await t.close();
    console.log("report-back OK");
  } finally {
    chrome.kill("SIGKILL");
    harness.kill("SIGTERM");
    await delay(300);
    await rm(profile, { recursive: true, force: true });
  }
}

run().catch((e) => { console.error(e); process.exit(1); });
