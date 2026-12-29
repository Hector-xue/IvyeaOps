/**
 * Bot 中控台（2026-12-16）：在真实 <App/> 里跑（验证台 + harness/mockBots.ts 有状态假后端）。
 *
 * 钉住的事：
 *   1. 进 /bots 侧栏整条换成 Bot 侧栏（回工作台 / 新工作单 / 工作单 / 名册），回工作台后换回来
 *   2. 白板按状态分列、「需要你」在最前；点卡片右侧出详情
 *   3. 批准写文件 → 那张卡离开「需要你」列；产出文件点开走同一个预览器（Excel 能看）
 *   4. 待确认的工作单「确认，开始」→ 进行中；汇报页签有正文和「接着做」
 *   5. 手机宽：白板竖排、不横向溢出，详情全屏
 *   7. ADR-0081：跑着时等你批准的一步（批准后消失）、插话（看智能体能不能接话给不同说明）、
 *      它问你的问题（点选项回答）、几家同时做（并排看、改选）、代码改动（diff 逐行意见 / 合并）、
 *      结果里网页的快照、子卡标记、自动触发面板、更多命令行智能体
 *   9. ADR-0084 借鉴清单：谁要的 / 外来内容标记、派活前先给你看（照原样发）、撞额度等重置（别等了）、PR 检查没过（日志 / 照日志修）、
 *      汇报存进知识库、巡视建议→工作单、任务来源写回重试、群聊讨论→工作单、Bot 记忆 + 对话、额度预估、任务台对话→工作单 / Bot
 *   8. ADR-0082 工作台重设计：工作单默认「流程」（委派图 + 每张卡的步骤清单、换号卡片、两张以上在跑能切并排），
 *      右栏改动 / 产出 / 等你；目标框 @ 点名弹列表；建分身；插话开头 @ 另一个 Bot = 转给它；
 *      侧栏按「需要你 / 在跑 / 待确认 / 完成」分组、分身挂在引擎下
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
const typeInto = (sel, value) => `(() => { const el = document.querySelector(${JSON.stringify(sel)}); if (!el) return false;
  const set = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), "value").set; set.call(el, ${JSON.stringify(value)});
  el.dispatchEvent(new Event("input", { bubbles: true })); return true; })()`;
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
    assert.ok(side.includes("回工作台") && side.includes("新工作单") && !side.includes("IvyeaAgent"), "侧栏只管工作单，不再有名册：" + JSON.stringify(side));
    assert.ok(!side.includes("能力市场"), "主侧栏的项不再出现");
    // 等你的工作单排在最前
    assert.equal(JSON.parse(await evaluate(p.send, texts(".bxs-mission .bxs-m-title")))[0], "露营椅市场调研");
    const groups = JSON.parse(await evaluate(p.send, texts(".bxs .bxs-sec")));
    assert.ok(groups[0].startsWith("需要你") && groups.some((g) => g.startsWith("完成")), JSON.stringify(groups));
    assert.ok(await evaluate(p.send, `document.querySelector(".bxs-mission .bxs-m-now")?.textContent.includes("差评")`), "侧栏工作单带此刻那一步");
    await waitFor(p.send, `!!document.querySelector(".bw-who-row")`, "此刻", 10_000);
    assert.ok(await evaluate(p.send, `[...document.querySelectorAll(".bw-who-row.sub b")].some((x) => x.textContent === "审查员")`), "分身挂在引擎下");
    assert.ok(await evaluate(p.send, `!document.querySelector(".bw-ql") && getComputedStyle(document.querySelector(".bx-home-side")).position === "sticky"`),
      "此刻钉在页头下（额度不在页面里重复，看右下角浮标）");
    // 举例只是一行小字，开始打字就收起
    assert.equal(await evaluate(p.send, `document.querySelectorAll(".bx-examples .bx-ex").length`), 3);
    assert.ok(await evaluate(p.send, `[...document.querySelectorAll(".bw-who-now")].some((x) => x.textContent.includes("挑 5 个竞品") && x.textContent.includes("差评"))`), "此刻显示 Claude 在做哪张、哪一步");
    assert.ok(await evaluate(p.send, `!!document.querySelector(".bw-mcard .bw-mcard-now")`), "工作单卡片带此刻");
    // 目标框 @ 点名
    await evaluate(p.send, typeInto(".bw-goal textarea", "让 @cl"));
    await waitFor(p.send, `[...document.querySelectorAll(".bw-mention-opt")].some((x) => x.textContent.includes("Claude Code"))`, "点名列表", 5_000);
    await evaluate(p.send, `(() => { const o = [...document.querySelectorAll(".bw-mention-opt")].find((x) => x.textContent.includes("Claude Code"));
      o.dispatchEvent(new MouseEvent("mousedown", { bubbles: true })); return 1; })()`);
    await waitFor(p.send, `document.querySelector(".bw-goal textarea").value === "让 @ClaudeCode "`, "点名插进目标", 5_000);
    assert.equal(await evaluate(p.send, `document.querySelectorAll(".bx-examples").length`), 0, "打了字举例收起");
    assert.equal(await evaluate(p.send, `document.querySelectorAll(".bw-mention-pop").length`), 0, "插完列表收起");
    // 建分身：模板起手
    await evaluate(p.send, click(".bw-add-persona"));
    await waitFor(p.send, `document.querySelectorAll(".bw-pd-tpl").length === 6`, "分身模板", 10_000);
    await evaluate(p.send, click(".bw-pd-tpl", "测试验证员"));
    await evaluate(p.send, click(".bw-pd-acts .dsx-btn", "建好"));
    await waitFor(p.send, `[...document.querySelectorAll(".bw-who-row.sub b")].some((x) => x.textContent === "测试验证员")`, "新分身出现在此刻", 15_000);
    await p.shot("bots-home.png");

    // 2. 流程（默认页签）
    await evaluate(p.send, click(".bxs-mission", "露营椅市场调研"));
    await waitFor(p.send, `document.querySelectorAll(".bw-map .bw-node").length === 7`, "委派图", 15_000);
    assert.equal(await evaluate(p.send, `document.querySelectorAll(".bw-turn").length`), 7);
    assert.ok(await evaluate(p.send, `!!document.querySelector(".bw-hub.warn")`), "有卡等你时中控是提醒色");
    assert.ok(await evaluate(p.send, `!!document.querySelector(".bw-hub .bw-orb-ring") && getComputedStyle(document.querySelector(".bw-hub .bw-orb-ring")).animationName !== "none"`), "中控外圈在转");
    assert.ok(await evaluate(p.send, `!!document.querySelector(".bw-map .bw-tool") && getComputedStyle(document.querySelector(".bw-map .bw-tool")).color !== getComputedStyle(document.querySelector(".bw-map .bw-node b")).color`),
      "程序卡是带颜色的功能图标");
    assert.ok(await evaluate(p.send, `[...document.querySelectorAll(".bw-step.account")].some((x) => x.textContent.includes("个人账号"))`), "换号卡片");
    assert.ok(await evaluate(p.send, `[...document.querySelectorAll(".bw-turn.st-running .bw-step.st-run")].length >= 1`), "在跑的那一步");
    assert.ok(await evaluate(p.send, `[...document.querySelectorAll(".bw-rail-sec.warn li")].length === 2`), "右栏等你 2 件");
    assert.ok(await evaluate(p.send, `!document.querySelector(".bw-quota") && !document.querySelector(".bw-ql") && getComputedStyle(document.querySelector(".bw-rail")).position === "sticky"`), "右栏钉住，额度不重复放");
    assert.ok(await evaluate(p.send, `[...document.querySelectorAll(".bw-turn")].some((t) => t.textContent.includes("文案") && t.textContent.includes("分身 · IvyeaAgent"))`), "分身卡标出跑在哪家");
    await p.shot("bots-flow.png");
    // 并排
    await evaluate(p.send, click(".dsx-seg button", "并排"));
    await waitFor(p.send, `document.querySelectorAll(".bw-lane").length === 2`, "两栏并排", 5_000);
    await p.shot("bots-lanes.png");
    await evaluate(p.send, click(".dsx-seg button", "逐张"));
    // 白板
    await evaluate(p.send, click(".dsx-tab", "白板"));
    await waitFor(p.send, `!!document.querySelector(".bx-board .bx-tile")`, "白板", 15_000);
    const cols = JSON.parse(await evaluate(p.send, `JSON.stringify([...document.querySelectorAll(".bx-col-hd span")].map((x) => x.textContent))`));
    assert.equal(cols[0], "需要你", JSON.stringify(cols));
    assert.ok(cols.includes("失败 / 跳过"));
    assert.equal(await evaluate(p.send, `document.querySelectorAll(".bx-col.col-needs .bx-tile").length`), 2);
    // 执行中的卡显示此刻在干什么
    assert.ok(await evaluate(p.send, `[...document.querySelectorAll(".bx-tile.st-running .bx-tile-line")].some((x) => x.textContent.includes("差评"))`));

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
    assert.ok(await evaluate(p.send, `document.querySelectorAll(".bx-report-body .md-li.lv1").length === 2
      && ![...document.querySelectorAll(".bx-report-body .md-p")].some((x) => /^\\s*-\\s/.test(x.textContent))`), "缩进子列表渲染成列表，不露「- 」");
    assert.ok(await evaluate(p.send, `!!document.querySelector(".bw-flow.has-rail > .bx-report + .bw-rail")`), "汇报和右栏两栏");
    assert.ok(await evaluate(p.send, `document.querySelector(".bx-report-body").classList.contains("dsx-card")`), "汇报正文在卡片上");
    assert.ok(await evaluate(p.send, `(() => { const f = document.querySelector(".bx-followup"); const t = f && f.querySelector("textarea");
      return !!t && getComputedStyle(f).position === "sticky" && getComputedStyle(t).borderTopWidth === "0px" && f.getBoundingClientRect().height < 60; })()`),
      "接着做 = 钉在底部的一条矮输入条，里面不再套一层框");
    assert.ok(await evaluate(p.send, `(() => { const el = document.querySelector(".content"); const c = el.getBoundingClientRect(); const g = document.querySelector(".bx-page").getBoundingClientRect();
      /* 按肉眼量：从 .content 外框算，滚动条占的宽也算进留白（之前扣掉滚动条量，安卓上右边多 10px 没量出来） */
      return Math.abs((g.left - c.left) - (c.right - g.right)) <= 1; })()`), "内容区左右留白一样（含滚动条）");
    await p.shot("bots-report.png");
    // 动态：卡片里的时间线
    await evaluate(p.send, click(".dsx-tab", "动态"));
    await waitFor(p.send, `!!document.querySelector(".bx-evlog.dsx-card") && !!document.querySelector(".bx-evlog .bx-ev, .bx-evlog .bx-evlog-empty")`, "动态在卡片里", 10_000);
    await p.shot("bots-events.png");

    // 回工作台：侧栏换回来
    await evaluate(p.send, click(".bxs-back"));
    await waitFor(p.send, `!document.querySelector(".bxs") && !!document.querySelector(".sb .ni")`, "主侧栏回来了", 10_000);
    assert.equal(await evaluate(p.send, "location.pathname"), "/inbox", "回到进 Bot 之前的页面");
    await p.close();

    // 7. 代码类工作单（ADR-0081）
    p = await page(cdp, 1440, 900, "ivy-light", "/bots/m0000000004", `!!document.querySelector(".bw-turn")`);
    await evaluate(p.send, skipTour);
    // 流程里：同时做的卡收起成「N 步 · 改了 N 个文件」，右栏汇总改动；问题的选项就地能点
    assert.ok(await evaluate(p.send, `[...document.querySelectorAll(".bw-turn-steps-sum")].some((x) => x.textContent.includes("7 步") && x.textContent.includes("2 个文件"))`), "做完的卡步骤收起");
    assert.ok(await evaluate(p.send, `[...document.querySelectorAll(".bw-rail-sec h4")].some((h) => h.textContent.includes("改动") && h.textContent.includes("+5"))`), "右栏改动合计");
    assert.ok(await evaluate(p.send, `[...document.querySelectorAll(".bw-needs .dsx-btn")].some((b) => b.textContent === "含税价")`), "提问选项在流程里");
    await evaluate(p.send, click(".dsx-tab", "白板"));
    await waitFor(p.send, `!!document.querySelector(".bx-tile")`, "白板", 10_000);
    assert.ok(await evaluate(p.send, `[...document.querySelectorAll(".bx-tile")].some((t) => t.textContent.includes("等你批准"))`), "白板上看得到等批准");
    assert.ok(await evaluate(p.send, `[...document.querySelectorAll(".bx-tile")].some((t) => t.textContent.includes("Claude Code vs Codex"))`), "同时做的卡标出几家");
    assert.ok(await evaluate(p.send, `!!document.querySelector(".bx-tile-sub")`), "子卡有标记");
    // 7a. 跑着的卡：批准一步 + 插话
    await evaluate(p.send, click(".bx-tile", "补单测"));
    await waitFor(p.send, `!!document.querySelector(".bx-drawer .bx-ask")`, "等批准的一步", 10_000);
    assert.ok(await evaluate(p.send, `document.querySelector(".bx-ask").textContent.includes("npx vitest")`));
    assert.ok(await evaluate(p.send, `document.querySelector(".bx-steer").textContent.includes("会当场送进去")`), "Claude 能跑着接话");
    await p.shot("bots-ask.png");
    assert.equal(await evaluate(p.send, `document.querySelectorAll(".bx-drawer .bx-steer").length`), 1, "此刻只有一份");
    await evaluate(p.send, click(".bx-ask .dsx-btn", "批准"));
    await waitFor(p.send, `!document.querySelector(".bx-drawer .bx-ask")`, "批准后那一步消失", 15_000);
    await evaluate(p.send, typeInto(".bx-steer textarea", "边界值也要测 NaN"));
    await evaluate(p.send, click(".bx-steer .dsx-btn", "插话"));
    await waitFor(p.send, `document.querySelector(".bx-steer-note")?.textContent.length > 0`, "插话结果", 10_000);
    // 开头 @ 另一个 Bot = 转给它
    await evaluate(p.send, typeInto(".bx-steer textarea", "@Codex 你接着写"));
    await evaluate(p.send, click(".bx-steer .dsx-btn", "插话"));
    await waitFor(p.send, `document.querySelector(".bx-steer-note")?.textContent.includes("转过去")`, "转派结果", 10_000);
    // 结果里的网页：快照进预览器
    await evaluate(p.send, click(".bx-links .bx-link", "快照"));
    await waitFor(p.send, `!!document.querySelector(".apv-drawer img")`, "网页快照打开", 10_000);
    await evaluate(p.send, click(".apv-drawer .cc-rail-close[aria-label='关闭']"));
    // 7b. 它问你：点选项回答 → 离开「需要你」
    await evaluate(p.send, click(".bx-tile", "确认价格带口径"));
    await waitFor(p.send, `!!document.querySelector(".bx-drawer .bx-options")`, "提问的选项", 10_000);
    await p.shot("bots-question.png");
    await evaluate(p.send, click(".bx-options .dsx-btn", "不含税价"));
    await waitFor(p.send, `![...document.querySelectorAll(".bx-col.col-needs .bx-tile")].some((t) => t.textContent.includes("确认价格带口径"))`, "回答后离开需要你", 10_000);
    // 7c. 几家同时做 + 代码改动
    await evaluate(p.send, click(".bx-tile", "写价格带函数"));
    await waitFor(p.send, `document.querySelectorAll(".bx-race-tab").length === 2`, "两家的结果", 10_000);
    assert.ok(await evaluate(p.send, `document.querySelector(".bx-race-tab.on").textContent.includes("选中")`), "评委选的那份默认打开");
    await evaluate(p.send, click(".bx-git-file", "src/price.ts"));
    await waitFor(p.send, `document.querySelectorAll(".bx-dl.add").length >= 3`, "diff 行", 10_000);
    await evaluate(p.send, `(() => { const b = [...document.querySelectorAll(".bx-dl.add")][0].querySelector(".bx-dl-cm"); b.click(); return 1; })()`);
    await waitFor(p.send, `!!document.querySelector(".bx-dl-draft textarea")`, "写意见框", 5_000);
    await evaluate(p.send, typeInto(".bx-dl-draft textarea", "unknown 换成 null"));
    await evaluate(p.send, click(".bx-dl-draft .dsx-btn", "记下"));
    await waitFor(p.send, `!!document.querySelector(".bx-dl-comment")`, "意见记在行下", 5_000);
    assert.ok(await evaluate(p.send, `[...document.querySelectorAll(".bx-git-acts .dsx-btn")].some((b) => b.textContent.includes("1 条意见"))`));
    await p.shot("bots-git.png");
    await evaluate(p.send, click(".bx-git-acts .dsx-btn", "1 条意见"));
    await waitFor(p.send, `![...document.querySelectorAll(".bx-git-acts .dsx-btn")].some((b) => b.textContent.includes("条意见"))`, "意见发回去", 10_000);
    await p.close();

    // 7d. 合并（单独开：上一步把卡打回待执行了）
    p = await page(cdp, 1440, 900, "ivy-light", "/bots/m0000000004", `!!document.querySelector(".bw-turn")`);
    await evaluate(p.send, `window.__resetBots && window.__resetBots(); 1`);
    await evaluate(p.send, skipTour);
    await evaluate(p.send, click(".dsx-tab", "白板"));
    await waitFor(p.send, `!!document.querySelector(".bx-tile")`, "白板", 10_000);
    await evaluate(p.send, click(".bx-tile", "写价格带函数"));
    await waitFor(p.send, `[...document.querySelectorAll(".bx-git-acts .dsx-btn")].some((b) => b.textContent.includes("合并进工作区"))`, "合并按钮", 10_000);
    await evaluate(p.send, click(".bx-git-acts .dsx-btn", "合并进工作区"));
    await waitFor(p.send, `[...document.querySelectorAll(".confirm-foot button")].some((b) => b.textContent.trim() === "合并")`, "确认合并", 5_000);
    await evaluate(p.send, `(() => { const b = [...document.querySelectorAll(".confirm-foot button")].find((x) => x.textContent.trim() === "合并"); b.click(); return 1; })()`);
    await waitFor(p.send, `document.querySelector(".bx-drawer")?.textContent.includes("已合并进工作区")`, "合并后", 10_000);
    await p.close();

    // 7e. 自动触发 + 新工作单可附材料
    p = await page(cdp, 1440, 900, "ivy-light", "/bots", `document.querySelectorAll(".bx-trig").length >= 2`);
    await evaluate(p.send, skipTour);
    assert.ok(await evaluate(p.send, `document.querySelector(".bx-trig").textContent.includes("每天 09:00")`));
    assert.ok(await evaluate(p.send, `[...document.querySelectorAll(".bx-composer .dsx-btn")].some((b) => b.textContent.includes("附材料"))`), "附材料");
    await evaluate(p.send, click(".dsx-btn", "加一个"));
    await waitFor(p.send, `!!document.querySelector(".bx-trig-new")`, "新建触发器", 5_000);
    await evaluate(p.send, click(".bx-seg button", "Webhook"));
    await evaluate(p.send, typeInto(".bx-trig-new input", "GitHub 新 issue"));
    await evaluate(p.send, click(".bx-trig-new .dsx-btn", "建好"));
    await waitFor(p.send, `!!document.querySelector(".bx-hook-url")`, "地址只显示一次", 10_000);
    assert.ok(await evaluate(p.send, `document.querySelector(".bx-hook-url").textContent.includes("/api/bot-hooks/tok_demo_Ab12")`));
    await p.shot("bots-triggers.png");
    await p.close();

    // 9. ADR-0084 借鉴清单
    // 9a. 工作单页：谁要的、含外来内容、派活前先给我看；三种新的「需要你」
    p = await page(cdp, 1440, 900, "ivy-light", "/bots/m0000000005", `!!document.querySelector(".bw-turn")`);
    await evaluate(p.send, skipTour);
    const head = await evaluate(p.send, `document.querySelector(".dsx-head-meta").textContent`);
    for (const need of ["应 GitHub · octocat 要求", "含外来内容", "派活前先给我看"]) assert.ok(head.includes(need), `页头：${need} / ${head}`);
    assert.ok(await evaluate(p.send, `document.querySelector(".dsx-head-meta a")?.href.includes("/issues/42")`), "来源能点回 issue");
    await evaluate(p.send, click(".dsx-tab", "白板"));
    await waitFor(p.send, `document.querySelectorAll(".bx-col.col-needs .bx-tile").length === 4`, "四张等你", 10_000);
    await evaluate(p.send, click(".bx-tile", "写否词清单"));
    await waitFor(p.send, `(document.querySelector(".bxe-prompt-text")?.value || "").includes("验收标准")`, "要发的话", 10_000);
    await delay(400);  // 抽屉滑入动画走完再截
    await p.shot("bots-prompt-review.png");
    await evaluate(p.send, click(".bxe-prompt .dsx-btn", "照原样发"));
    await waitFor(p.send, `document.querySelectorAll(".bx-col.col-needs .bx-tile").length === 3`, "放行后离开「需要你」", 10_000);
    await evaluate(p.send, click(".bx-tile", "汇总竞品价格"));
    await waitFor(p.send, `(document.querySelector(".bxe-wait")?.textContent || "").includes("左右额度重置")`, "等额度重置", 10_000);
    await evaluate(p.send, click(".bxe-wait .dsx-btn", "别等了"));
    await waitFor(p.send, `!document.querySelector(".bxe-wait")`, "别等了之后不再显示", 10_000);
    await evaluate(p.send, click(".bx-tile", "修价格带边界"));
    await waitFor(p.send, `(document.querySelector(".bxe-ci")?.textContent || "").includes("检查没过")`, "PR 检查状态", 10_000);
    await evaluate(p.send, click(".bx-drawer .bx-link", "看失败日志"));
    await waitFor(p.send, `(document.querySelector(".bxe-log")?.textContent || "").includes("AssertionError")`, "失败日志", 5_000);
    await delay(400);  // 抽屉滑入动画走完再截
    await p.shot("bots-ci-failed.png");
    await evaluate(p.send, click(".bx-drawer .dsx-btn", "让它照日志修"));
    await waitFor(p.send, `(document.querySelector(".bxe-ci")?.textContent || "").includes("在照日志修")`, "照日志修", 10_000);
    await evaluate(p.send, click(".bx-tile", "导出带表头"));
    await waitFor(p.send, `document.querySelectorAll(".bxe-fb li").length === 2`, "评审意见逐条", 10_000);
    assert.ok(await evaluate(p.send, `document.querySelector(".bxe-fb").textContent.includes("src/export.ts:42")`), "逐行意见带位置");
    assert.ok(await evaluate(p.send, `[...document.querySelectorAll(".bx-drawer .dsx-btn")].some((b) => b.textContent.includes("让它照意见改"))`));
    await delay(400);
    await p.shot("bots-pr-review.png");
    await p.close();

    // 9b. 汇报存进知识库 / 在任务台接着聊
    p = await page(cdp, 1440, 900, "ivy-light", "/bots/m0000000002", `!!document.querySelector(".bx-report-body")`);
    await evaluate(p.send, skipTour);
    assert.ok(await evaluate(p.send, `[...document.querySelectorAll(".bxe-share .dsx-btn")].some((b) => b.textContent.includes("在任务台接着聊"))`), "接着聊");
    await evaluate(p.send, click(".bxe-share .dsx-btn", "存进知识库"));
    await waitFor(p.send, `document.querySelector(".bxe-share").textContent.includes("存进知识库了")`, "存进知识库", 10_000);
    await p.close();

    // 9c. 首页页签：巡视 → 建议做成工作单
    p = await page(cdp, 1440, 900, "ivy-light", "/bots?tab=patrol&", `document.querySelectorAll(".bxe-sug").length === 3`);
    await evaluate(p.send, skipTour);
    assert.equal(await evaluate(p.send, `document.querySelector(".dsx-tab.on").textContent`), "巡视");
    assert.ok(await evaluate(p.send, `[...document.querySelectorAll(".bxe-checks .bx-dep.off input")].every((i) => i.disabled)`), "没权限的那项不能勾");
    await p.shot("bots-patrol.png");
    await evaluate(p.send, click(".bxe-sug .dsx-btn", "做成工作单"));
    await waitFor(p.send, `location.pathname.startsWith("/bots/m") && location.pathname !== "/bots/m0000000002"`, "跳到新工作单", 10_000);
    await p.close();

    // 9d. 任务来源：写回失败可以再写一次
    p = await page(cdp, 1440, 900, "ivy-light", "/bots?tab=sources&", `document.querySelectorAll(".bxe-src").length === 1`);
    await evaluate(p.send, skipTour);
    assert.ok(await evaluate(p.send, `location.pathname==="/automation" && !document.querySelector(".bw-order > details").open`));
    await evaluate(p.send, click(".bw-order > details > summary"));
    assert.ok(await evaluate(p.send, `document.querySelector(".bxe-ledger").textContent.includes("没写回去")`));
    await evaluate(p.send, click(".bxe-ledger .dsx-btn", "再写一次"));
    await waitFor(p.send, `document.querySelector(".bxe-ledger").textContent.includes("已写回")`, "写回去了", 10_000);
    await evaluate(p.send, click(".dsx-btn", "连接表格"));
    await waitFor(p.send, `!!document.querySelector(".bxe-add")`, "加来源表单", 5_000);
    await p.shot("bots-sources.png");
    await p.close();

    // 9e. 群聊讨论：看记录 → 结论做成工作单
    p = await page(cdp, 1440, 900, "ivy-light", "/bots?tab=discuss&", `document.querySelectorAll(".bxe-disc-row").length >= 1`);
    await evaluate(p.send, skipTour);
    await evaluate(p.send, click(".bxe-disc-row"));
    await waitFor(p.send, `document.querySelectorAll(".bxe-turns li").length === 3 && !!document.querySelector(".bxe-sum")`, "讨论内容", 10_000);
    await p.shot("bots-discuss.png");
    await evaluate(p.send, click(".bxe-sum .dsx-btn", "做成工作单"));
    await waitFor(p.send, `location.pathname.startsWith("/bots/m") && location.pathname !== "/bots/m0000000002"`, "讨论结论变工作单", 10_000);
    await p.close();

    // 9e'. 手机宽（朱墨）：开讨论的表单不伸出卡片，「几轮」分段控件没被挤成一条缝，标签在字段上面
    p = await page(cdp, 390, 844, "zhumo-light", "/bots?tab=discuss&", `!!document.querySelector(".bxe-form .dsx-seg")`, true);
    await evaluate(p.send, skipTour);
    assert.ok(await evaluate(p.send, `(() => { const form = document.querySelector(".bxe-form"); const c = form.closest(".dsx-card").getBoundingClientRect();
      const out = [...form.querySelectorAll("*")].some((e) => { const r = e.getBoundingClientRect(); return r.width > 0 && (r.right > c.right + 0.5 || r.left < c.left - 0.5); });
      const seg = form.querySelector(".dsx-seg").getBoundingClientRect(); const lb = form.querySelector(".bxe-lb").getBoundingClientRect();
      const checks = form.querySelector(".bxe-checks").getBoundingClientRect();
      return !out && seg.width > 100 && checks.top >= lb.bottom - 1 && document.documentElement.scrollWidth <= 390; })()`),
      "手机上开讨论表单：不出卡片、几轮没挤扁、标签在上");
    await p.shot("bots-discuss-mobile.png");
    await p.close();

    // 9f. 名册：记下的 + 对话；目标框的「派活前先给我看」；额度预估
    p = await page(cdp, 1440, 900, "ivy-light", "/bots", `!!document.querySelector('[aria-label="IvyeaAgent 记下的"]')`);
    await evaluate(p.send, skipTour);
    assert.ok(await evaluate(p.send, `document.querySelector('[aria-label="IvyeaAgent 记下的"]').textContent.includes("3")`), "记忆条数");
    assert.ok(await evaluate(p.send, `[...document.querySelectorAll(".bx-composer .bx-auto")].some((x) => x.textContent.includes("派活前先给我看"))`), "目标框开关");
    await evaluate(p.send, `document.querySelector('[aria-label="IvyeaAgent 记下的"]').click()`);
    await waitFor(p.send, `document.querySelectorAll(".bxe-mem-list li").length === 3`, "记忆列表", 10_000);
    await evaluate(p.send, typeInto(".bxe-mem-add input", "广告预算每天不超过 50 美元"));
    await evaluate(p.send, click(".bxe-mem-add .dsx-btn", "记下"));
    await waitFor(p.send, `document.querySelectorAll(".bxe-mem-list li").length === 4`, "加了一条", 10_000);
    await p.shot("bots-memory.png");
    await evaluate(p.send, click(".bw-pd-acts .dsx-btn", "关闭"));
    await evaluate(p.send, `document.querySelector('[aria-label="和 IvyeaAgent 对话"]').click()`);
    await waitFor(p.send, `location.pathname === "/console" && location.search.includes("ext-ivyea-")`, "去任务台的固定会话", 10_000);
    await p.close();

    // 9g. 任务台：这段对话 → 做成工作单 / 存成 Bot
    p = await page(cdp, 1440, 900, "ivy-light", "/console?session=s3&", `!!document.querySelector(".cce-tobots")`);
    await evaluate(p.send, skipTour);
    await evaluate(p.send, `(() => { const t = document.querySelector(".cc-thread"); t.scrollTop = t.scrollHeight; return 1; })()`);
    await delay(600);
    await p.shot("console-tobots-bar.png");
    assert.ok(await evaluate(p.send, `(() => { const r = document.querySelector(".cce-tobots").getBoundingClientRect(); return r.top > 0 && r.bottom < innerHeight; })()`),
      "滚到底时能看见「这段对话」那一行（在最后一轮之后）");
    await evaluate(p.send, click(".cce-tobots button", "存成 Bot"));
    await waitFor(p.send, `[...document.querySelectorAll(".bw-pd-field input")].some((i) => i.value === "选品参谋")`, "提炼出的草稿", 15_000);
    await delay(400);
    await p.shot("console-to-bot.png");
    await evaluate(p.send, click(".bw-pd-acts .dsx-btn", "建好"));
    await waitFor(p.send, `document.body.textContent.includes("建好了「选品参谋」")`, "建成分身", 10_000);
    await evaluate(p.send, click(".bw-pd-acts .dsx-btn", "关闭"));
    // 多环节对话显示「转成 Bot 工作单」，单一任务显示「做成工作单」。
    assert.ok(await evaluate(p.send, click(".cce-tobots button", "工作单")), "找到对话转工作单入口");
    await waitFor(p.send, `(document.querySelector(".bw-pd-field textarea")?.value || "").length > 0`, "目标预填最后一问", 10_000);
    await evaluate(p.send, click(".bw-pd-acts .dsx-btn", "拆任务"));
    await waitFor(p.send, `location.pathname.startsWith("/bots/m") && location.pathname !== "/bots/m0000000002"`, "对话变工作单", 10_000);
    await waitFor(p.send, `(document.querySelector(".dsx-head-meta")?.textContent || "").includes("应 任务台")`, "记成任务台要的", 10_000);
    await p.close();

    // 6. 能力市场 → 智能体：名册在最前，模型服务商默认折叠
    p = await page(cdp, 1440, 900, "ivy-light", "/capabilities?tab=agents&", `!!document.querySelector(".bxr-table tbody tr")`);
    await evaluate(p.send, skipTour);
    const h2 = JSON.parse(await evaluate(p.send, texts(".capx-section h2")));
    assert.equal(h2[0], "Bot 名册", JSON.stringify(h2));
    assert.ok(await evaluate(p.send, `!document.querySelector(".bp-card")`), "主脑服务商默认折叠");
    assert.ok(await evaluate(p.send, `!!document.querySelector(".bxr-role")`), "管理员能改角色");
    assert.ok(await evaluate(p.send, `[...document.querySelectorAll(".bxr-table tr.sub")].some((r) => r.textContent.includes("审查员") && r.textContent.includes("中控自建"))`), "名册里有分身");
    // 折叠着也看得出现在的主脑是谁（标题行）
    await waitFor(p.send, `(document.querySelector(".bp-fold")?.textContent || "").includes("DeepSeek")`, "标题行写出当前主脑", 15_000);
    await evaluate(p.send, click(".bp-fold"));
    await waitFor(p.send, `document.querySelectorAll(".bp-card").length >= 20`, "展开模型服务商", 15_000);
    const bp = JSON.parse(await evaluate(p.send, `JSON.stringify({
      logos: [...document.querySelectorAll(".bp-card .qp-mark img")].length,
      cards: document.querySelectorAll(".bp-card").length,
      current: [...document.querySelectorAll(".bp-card.st-current b")].map((b) => b.textContent),
      pick: [...document.querySelectorAll(".bp-card")].filter((c) => [...c.querySelectorAll("button")].some((b) => b.textContent === "设为主脑")).length,
      setup: document.querySelectorAll(".bp-card.st-setup").length })`));
    assert.deepEqual(bp.current, ["DeepSeek"], `正在用的只有一家：${JSON.stringify(bp)}`);
    assert.ok(bp.logos >= bp.cards - 2, `各家用自己的标志（只许自定义这类没有标志的退回首字）：${JSON.stringify(bp)}`);
    assert.ok(bp.pick >= 3 && bp.setup >= 10, `配好的能设为主脑、没配的去配置：${JSON.stringify(bp)}`);
    await p.shot("bots-roster.png");
    await p.close();

    // 5. 手机宽
    p = await page(cdp, 390, 844, "ivy-light", "/bots/m0000000001", `!!document.querySelector(".bw-turn")`, true);
    await evaluate(p.send, skipTour);
    const f = JSON.parse(await evaluate(p.send, `JSON.stringify({ over: document.documentElement.scrollWidth - innerWidth,
      map: getComputedStyle(document.querySelector(".bw-map")).flexDirection,
      wide: [...document.querySelectorAll(".bw-turn, .bw-node")].filter((e) => e.getBoundingClientRect().right > innerWidth + 1).length })`));
    assert.ok(f.over <= 1 && f.map === "column" && f.wide === 0, `手机流程：${JSON.stringify(f)}`);
    assert.ok(await evaluate(p.send, `!document.querySelector(".bw-mode") || getComputedStyle(document.querySelector(".bw-mode")).display === "none"`), "手机不显示逐张/并排");
    await p.shot("bots-mobile-flow.png");
    await evaluate(p.send, click(".dsx-tab", "白板"));
    await waitFor(p.send, `!!document.querySelector(".bx-tile")`, "手机白板", 10_000);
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
    // 手机宽：新页签不横向溢出
    for (const t of ["patrol", "sources", "discuss"]) {
      p = await page(cdp, 390, 844, "ivy-light", `/bots?tab=${t}&`, `!!document.querySelector(".bxe-stack, .bxe-srcs, .bxe-src, .dsx-card")`, true);
      await evaluate(p.send, skipTour);
      const over = await evaluate(p.send, `document.documentElement.scrollWidth - innerWidth`);
      assert.ok(over <= 1, `手机 ${t} 横向溢出 ${over}px`);
      await p.shot(`bots-mobile-${t}.png`);
      await p.close();
    }
    console.log("bots OK");
  } finally {
    chrome.kill("SIGKILL");
    harness.kill("SIGTERM");
    await delay(300);
    await rm(profile, { recursive: true, force: true });
  }
}

run().catch((e) => { console.error(e); process.exit(1); });
