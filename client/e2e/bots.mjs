/**
 * Bot 中控台（2026-12-16）：在真实 <App/> 里跑（验证台 + harness/mockBots.ts 有状态假后端）。
 *
 * 钉住的事：
 *   1. 进 /bots 侧栏整条换成 Bot 侧栏（回工作台 / 新工作单 / 工作单 / 名册），回工作台后换回来
 *   2. 白板按状态分列、「需要你」在最前；点卡片右侧出详情
 *   3. 批准写文件 → 那张卡离开「需要你」列；产出文件点开走同一个预览器（Excel 能看）
 *   4. 待确认的工作单「确认，开始」→ 进行中；汇报页签有正文和「接着做」
 *   5. 手机宽：白板竖排、不横向溢出，详情全屏
 *
 * 跑：HARNESS_PORT=5297 node e2e/bots.mjs   （截图写到 SHOTS 目录，缺省不截）
 */
import assert from "node:assert/strict";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";

import { WsCDP, chromeArgs, delay, evaluate, waitFor } from "./cdp.mjs";
import { ORIGIN, startHarness } from "./harnessServer.mjs";

const SHOTS = process.env.SHOTS || "";

async function page(cdp, w, h, theme, route, ready, mobile = false) {
  const { targetId } = await cdp.send("Target.createTarget", { url: "about:blank" });
  const { sessionId } = await cdp.send("Target.attachToTarget", { targetId, flatten: true });
  const send = (method, params = {}) => cdp.send(method, params, sessionId);
  await Promise.all([send("Page.enable"), send("Runtime.enable")]);
  await send("Emulation.setDeviceMetricsOverride", { width: w, height: h, deviceScaleFactor: 1, mobile });
  await send("Page.navigate", { url: `${ORIGIN}/?t=${theme}&r=${encodeURIComponent(route)}` });
  await waitFor(send, ready, route, 120_000);
  await delay(900);
  const shot = async (name) => {
    if (!SHOTS) return;
    await writeFile(path.join(SHOTS, name), Buffer.from((await send("Page.captureScreenshot", { format: "png" })).data, "base64"));
  };
  return { send, shot, close: () => cdp.send("Target.closeTarget", { targetId }) };
}

const click = (sel, text) => `(() => { const el = [...document.querySelectorAll(${JSON.stringify(sel)})]
  .find((x) => !${JSON.stringify(text || "")} || x.textContent.includes(${JSON.stringify(text || "")})); el && el.click(); return !!el; })()`;
const skipTour = `(() => { const b = [...document.querySelectorAll("button")].find((x) => x.textContent.trim() === "跳过"); b && b.click(); return 1; })()`;
const texts = (sel) => `JSON.stringify([...document.querySelectorAll(${JSON.stringify(sel)})].map((x) => x.textContent.trim()))`;

async function run() {
  const harness = await startHarness();
  const profile = await mkdtemp(path.join(os.tmpdir(), "ivyea-bots-"));
  const { cdp, chrome } = await WsCDP.launch(chromeArgs(profile));
  try {
    // 0. 主侧栏里有入口
    // 侧栏里按权限显示的项要等登录信息回来才出现：等入口本身，别只等「侧栏有东西」（改完代码第一次冷编译时会差这一拍）
    let p = await page(cdp, 1440, 900, "ivy-light", "/inbox",
      `[...document.querySelectorAll(".sb .ni-label")].some((x) => x.textContent === "Bot 中控台")`);
    await evaluate(p.send, skipTour);
    await evaluate(p.send, click(".sb .ni", "Bot 中控台"));

    // 1. 侧栏换掉
    await waitFor(p.send, `!!document.querySelector(".bxs")`, "Bot 侧栏", 20_000);
    await waitFor(p.send, `document.querySelectorAll(".bxs-mission").length >= 3`, "工作单列表", 30_000);
    const side = JSON.parse(await evaluate(p.send, texts(".sb .ni-label")));
    assert.ok(side.includes("回工作台") && side.includes("新工作单") && side.includes("IvyeaAgent"), JSON.stringify(side));
    assert.ok(!side.includes("能力市场"), "主侧栏的项不再出现");
    // 等你的工作单排在最前
    assert.equal(JSON.parse(await evaluate(p.send, texts(".bxs-mission .ni-label")))[0], "露营椅市场调研");
    await waitFor(p.send, `!!document.querySelector(".bx-bot")`, "监控墙", 10_000);
    assert.ok(await evaluate(p.send, `[...document.querySelectorAll(".bx-bot-task")].some((x) => x.textContent.includes("挑 5 个竞品"))`), "监控墙显示 Claude 在做哪张");
    await p.shot("bots-home.png");

    // 2. 白板
    await evaluate(p.send, click(".bxs-mission", "露营椅市场调研"));
    await waitFor(p.send, `!!document.querySelector(".bx-board .bx-tile")`, "白板", 15_000);
    const cols = JSON.parse(await evaluate(p.send, `JSON.stringify([...document.querySelectorAll(".bx-col-hd span")].map((x) => x.textContent))`));
    assert.equal(cols[0], "需要你", JSON.stringify(cols));
    assert.ok(cols.includes("失败 / 跳过"));
    assert.equal(await evaluate(p.send, `document.querySelectorAll(".bx-col.col-needs .bx-tile").length`), 2);
    // 执行中的卡显示此刻在干什么
    assert.ok(await evaluate(p.send, `document.querySelector(".bx-tile.st-running .bx-tile-line").textContent.includes("差评")`));

    // 3. 批准写文件
    await evaluate(p.send, click(".bx-tile", "画价格带分布图"));
    await waitFor(p.send, `!!document.querySelector(".bx-drawer .bx-needs")`, "详情 + 需要你", 10_000);
    await p.shot("bots-mission.png");
    await evaluate(p.send, click(".bx-drawer .dsx-btn", "批准写文件"));
    await waitFor(p.send, `document.querySelectorAll(".bx-col.col-needs .bx-tile").length === 1`, "卡片离开「需要你」", 10_000);
    assert.ok(await evaluate(p.send, `[...document.querySelectorAll(".bx-col.col-ready .bx-tile")].some((x) => x.textContent.includes("画价格带分布图"))`));

    // 「我做完了 / 去页面上做」
    await evaluate(p.send, click(".bx-tile", "查竞品类目的退货率"));
    await waitFor(p.send, `document.querySelector(".bx-drawer-title")?.textContent === "查竞品类目的退货率"`, "第二张详情", 10_000);
    assert.ok(await evaluate(p.send, `[...document.querySelectorAll(".bx-drawer a.dsx-btn")].some((a) => a.textContent.includes("去页面上做") && a.getAttribute("href") === "/lingxing")`));

    // 产出文件 → 预览器
    await evaluate(p.send, click(".bx-tile", "拉露营椅类目 TOP 榜"));
    await waitFor(p.send, `!!document.querySelector(".bx-drawer .bx-file")`, "产出文件", 10_000);
    assert.ok(await evaluate(p.send, `!!document.querySelector(".bx-drawer .bx-review.ok")`), "验收记录");
    await evaluate(p.send, click(".bx-drawer .bx-file", "TOP20.xlsx"));
    await waitFor(p.send, `!!document.querySelector(".apv-drawer .apv-grid")`, "Excel 预览", 15_000);
    assert.ok(await evaluate(p.send, `document.querySelector(".apv-drawer .apv-grid").textContent.includes("B0CHAIR001")`));
    await evaluate(p.send, click(".apv-drawer .cc-rail-close[aria-label='关闭']"));

    // 4. 待确认 → 开始
    await evaluate(p.send, click(".bxs-mission", "广告浪费词排查"));
    await waitFor(p.send, `[...document.querySelectorAll(".dsx-btn")].some((b) => b.textContent.includes("确认，开始"))`, "待确认", 10_000);
    await evaluate(p.send, click(".dsx-btn", "确认，开始"));
    await waitFor(p.send, `document.querySelector(".dsx-head-meta")?.textContent.includes("进行中")`, "开始后进行中", 10_000);

    // 汇报页签
    await evaluate(p.send, click(".bxs-mission", "机械键盘进场评估"));
    await waitFor(p.send, `!!document.querySelector(".bx-report-body")`, "已完成自动切汇报", 10_000);
    assert.ok(await evaluate(p.send, `document.querySelector(".bx-report-body").textContent.includes("30-60 美元")`));
    assert.ok(await evaluate(p.send, `!!document.querySelector(".bx-report-body .md-pv-btn")`), "汇报里的表格能放大");
    await p.shot("bots-report.png");

    // 回工作台：侧栏换回来
    await evaluate(p.send, click(".bxs-back"));
    await waitFor(p.send, `!document.querySelector(".bxs") && !!document.querySelector(".sb .ni")`, "主侧栏回来了", 10_000);
    assert.ok(await evaluate(p.send, `location.pathname === "/inbox"`), "回到进 Bot 之前的页面");
    await p.close();

    // 6. 能力市场 → 智能体：名册在最前，模型服务商默认折叠
    p = await page(cdp, 1440, 900, "ivy-light", "/capabilities?tab=agents&", `!!document.querySelector(".bxr-table tbody tr")`);
    await evaluate(p.send, skipTour);
    const h2 = JSON.parse(await evaluate(p.send, texts(".capx-section h2")));
    assert.equal(h2[0], "Bot 名册", JSON.stringify(h2));
    assert.ok(!h2.includes("主脑与可选 provider"), "模型服务商默认折叠");
    assert.ok(await evaluate(p.send, `!!document.querySelector(".bxr-role")`), "管理员能改角色");
    await evaluate(p.send, click(".capx-fold"));
    await waitFor(p.send, `[...document.querySelectorAll(".capx-section h2")].some((h) => h.textContent.includes("主脑与可选 provider"))`, "展开模型服务商", 15_000);
    await p.shot("bots-roster.png");
    await p.close();

    // 5. 手机宽
    p = await page(cdp, 390, 844, "ivy-light", "/bots/m0000000001", `!!document.querySelector(".bx-tile")`, true);
    await evaluate(p.send, skipTour);
    const m = JSON.parse(await evaluate(p.send, `JSON.stringify({ over: document.documentElement.scrollWidth - innerWidth,
      dir: getComputedStyle(document.querySelector(".bx-board")).flexDirection })`));
    assert.ok(m.over <= 1 && m.dir === "column", `手机：${JSON.stringify(m)}`);
    await p.shot("bots-mobile.png");
    await evaluate(p.send, click(".bx-tile", "画价格带分布图"));
    await waitFor(p.send, `!!document.querySelector(".bx-drawer")`, "手机详情", 10_000);
    const d = await evaluate(p.send, `document.querySelector(".bx-drawer").getBoundingClientRect().width`);
    assert.ok(d >= 389 && d <= 391, `详情全屏：${d}`);
    await p.shot("bots-mobile-card.png");
    await p.close();
    console.log("bots OK");
  } finally {
    chrome.kill("SIGKILL");
    harness.kill("SIGTERM");
    await delay(300);
    await rm(profile, { recursive: true, force: true });
  }
}

run().catch((e) => { console.error(e); process.exit(1); });
