/**
 * 悬浮球 + 额度小标：拖动、跟随、各页面在不在，在真实 <App/> 里用真输入（鼠标 / 触摸）走一遍。
 *
 * 钉住的事（2026-12-10 用户：「手机端只有服务器终端页面没有对话标且拖不动」）：
 *   1. 电脑：拖球，小标跟着走；拖小标，球也跟着走（同一份位置）；拖完不会顺手打开
 *   2. 拖过之后点一下小标照样能打开额度卡（拖动的外框不吞正常点击）
 *   3. 服务器终端页有对话球
 *   4. 任务台没有球（它本身就是对话页），小标站在球上次的位置，而不是回到右下角
 *   5. 手机（触摸）：拖小标能拖动，位置刷新后还在
 *   6. 球贴底 / 贴顶时小标在球旁边、和球的底边 / 顶边对齐（2026-12-10 用户：「贴底和贴顶的时候让长条标挨着底和顶」）；
 *      球在中间时叠在球上方。默认右下角也算贴底。电脑、手机都钉。
 *
 * 跑：HARNESS_PORT=5298 node e2e/fab-drag.mjs
 */
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import os from "node:os";
import path from "node:path";

import { WsCDP, chromeArgs, delay, evaluate, waitFor } from "./cdp.mjs";
import { ORIGIN, startHarness } from "./harnessServer.mjs";

const rect = (sel) => `(() => { const r = document.querySelector(${JSON.stringify(sel)})?.getBoundingClientRect();
  return r ? { x: Math.round(r.left), y: Math.round(r.top), w: Math.round(r.width), h: Math.round(r.height) } : null; })()`;
const center = (r) => ({ x: r.x + r.w / 2, y: r.y + r.h / 2 });

/** 小标在球旁边（右半边在左侧、左半边在右侧，隔 8px），顶边或底边和球对齐。 */
function assertBeside(ball, badge, edge, what) {
  const info = `${what}：球 ${JSON.stringify(ball)} 小标 ${JSON.stringify(badge)}`;
  const leftOf = Math.abs((badge.x + badge.w) - (ball.x - 8)) <= 3;
  const rightOf = Math.abs(badge.x - (ball.x + ball.w + 8)) <= 3;
  assert.ok(leftOf || rightOf, `小标不在球旁边（${info}）`);
  if (edge === "bottom") assert.ok(Math.abs((badge.y + badge.h) - (ball.y + ball.h)) <= 3, `小标底边没和球对齐（${info}）`);
  else assert.ok(Math.abs(badge.y - ball.y) <= 3, `小标顶边没和球对齐（${info}）`);
}

/** 球在中间：小标叠在球上方（隔 8px）。 */
function assertAbove(ball, badge, what) {
  assert.ok(Math.abs((badge.y + badge.h) - (ball.y - 8)) <= 3, `${what}：小标没在球上方：${JSON.stringify([ball, badge])}`);
}

async function mouseDrag(send, from, dx, dy) {
  await send("Input.dispatchMouseEvent", { type: "mousePressed", x: from.x, y: from.y, button: "left", clickCount: 1 });
  for (let i = 1; i <= 8; i++) {
    await send("Input.dispatchMouseEvent", { type: "mouseMoved", x: from.x + dx * i / 8, y: from.y + dy * i / 8, button: "left", buttons: 1 });
    await delay(16);
  }
  await send("Input.dispatchMouseEvent", { type: "mouseReleased", x: from.x + dx, y: from.y + dy, button: "left", clickCount: 1 });
  await delay(150);
}

async function touchDrag(send, from, dx, dy) {
  const pt = (k) => [{ x: from.x + dx * k, y: from.y + dy * k, id: 1 }];
  await send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: pt(0) });
  for (let i = 1; i <= 8; i++) { await send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: pt(i / 8) }); await delay(16); }
  await send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
  await delay(200);
}

async function run() {
  const harness = await startHarness();
  const profile = await mkdtemp(path.join(os.tmpdir(), "ivyea-fab-drag-"));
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
    await send("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
    const go = async (r) => {
      await send("Page.navigate", { url: `${ORIGIN}/?t=zhumo-light&r=${r}` });
      await waitFor(send, `!!document.querySelector(".qfab")`, "额度小标", 120_000);
      await delay(400);
    };
    await go("/bi");
    await evaluate(send, `localStorage.removeItem("ivyea-agent-fab-pos")`);
    await go("/bi");

    // 1. 拖球 → 小标跟着
    const ball0 = await evaluate(send, rect(".ivyea-agent-fab"));
    const badge0 = await evaluate(send, rect(".qfab"));
    assert.ok(ball0 && badge0, "球和小标都应在");
    assertBeside(ball0, badge0, "bottom", "默认右下角");
    await mouseDrag(send, center(ball0), -300, -200);
    const ball1 = await evaluate(send, rect(".ivyea-agent-fab"));
    const badge1 = await evaluate(send, rect(".qfab"));
    assert.ok(Math.abs(ball1.x - (ball0.x - 300)) <= 2 && Math.abs(ball1.y - (ball0.y - 200)) <= 2, `球没跟手：${JSON.stringify([ball0, ball1])}`);
    assertAbove(ball1, badge1, "拖到中间");
    assert.equal(await evaluate(send, `!!document.querySelector(".ivyea-agent-fab.is-hidden")`), false, "拖完不该打开对话面板");

    //    拖小标 → 球跟着
    await mouseDrag(send, center(badge1), 120, 80);
    const ball2 = await evaluate(send, rect(".ivyea-agent-fab"));
    assert.ok(Math.abs(ball2.x - (ball1.x + 120)) <= 2 && Math.abs(ball2.y - (ball1.y + 80)) <= 2, `拖小标球没动：${JSON.stringify([ball1, ball2])}`);
    assert.equal(await evaluate(send, `!!document.querySelector(".qpop")`), false, "拖完不该打开额度卡");

    //    拖球松在球外（没有 click 可吞）之后，下一次真点球要能打开对话面板
    const ball3 = await evaluate(send, rect(".ivyea-agent-fab"));
    await mouseDrag(send, center(ball3), -60, 0);
    const b4 = center(await evaluate(send, rect(".ivyea-agent-fab")));
    for (const type of ["mousePressed", "mouseReleased"]) await send("Input.dispatchMouseEvent", { type, x: b4.x, y: b4.y, button: "left", clickCount: 1 });
    await waitFor(send, `!!document.querySelector(".ivyea-agent-fab.is-hidden")`, "拖完再点球能打开");
    await evaluate(send, `document.querySelector(".ivyea-agent-panel [aria-label='收起']").click()`);
    await waitFor(send, `!document.querySelector(".ivyea-agent-fab.is-hidden")`, "收起对话面板");

    // 2. 点一下小标能打开
    await waitFor(send, `!!document.querySelector(".qfab")`, "面板关掉后小标回来");
    const badge2 = await evaluate(send, rect(".qfab"));
    const c = center(badge2);
    for (const type of ["mousePressed", "mouseReleased"]) await send("Input.dispatchMouseEvent", { type, x: c.x, y: c.y, button: "left", clickCount: 1 });
    await waitFor(send, `!!document.querySelector(".qpop")`, "点小标打开额度卡");
    await send("Input.dispatchKeyEvent", { type: "keyDown", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27 });

    // 3. 终端页有球
    await go("/terminal");
    await waitFor(send, `!!document.querySelector(".ivyea-agent-fab")`, "终端页的对话球", 15_000);

    // 4. 任务台没有球，小标站在球上次的位置
    await go("/console");
    assert.equal(await evaluate(send, `!!document.querySelector(".ivyea-agent-fab")`), false, "任务台不该挂对话球");
    const badge4 = await evaluate(send, rect(".qfab"));
    const ballLast = JSON.parse(await evaluate(send, `localStorage.getItem("ivyea-agent-fab-pos")`));
    assert.ok(Math.abs((badge4.y + badge4.h) - (ballLast.y + ball2.h)) <= 3, `小标没站到球的位置：${JSON.stringify([ballLast, badge4])}`);

    // 6. 电脑：拖到贴顶 → 并排、顶边对齐；拖到贴底 → 并排、底边对齐
    await go("/bi");
    const t0 = await evaluate(send, rect(".ivyea-agent-fab"));
    await mouseDrag(send, center(t0), 0, -2000);
    assertBeside(await evaluate(send, rect(".ivyea-agent-fab")), await evaluate(send, rect(".qfab")), "top", "电脑贴顶");
    const t1 = await evaluate(send, rect(".ivyea-agent-fab"));
    await mouseDrag(send, center(t1), 0, 2000);
    assertBeside(await evaluate(send, rect(".ivyea-agent-fab")), await evaluate(send, rect(".qfab")), "bottom", "电脑贴底");
    //    球在左半边：小标在球右边
    const t2 = await evaluate(send, rect(".ivyea-agent-fab"));
    await mouseDrag(send, center(t2), -1000, 0);
    assertBeside(await evaluate(send, rect(".ivyea-agent-fab")), await evaluate(send, rect(".qfab")), "bottom", "电脑左下角");

    // 5. 手机触摸拖小标
    await send("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
    await send("Emulation.setTouchEmulationEnabled", { enabled: true, maxTouchPoints: 1 });
    await evaluate(send, `localStorage.removeItem("ivyea-agent-fab-pos")`);
    await go("/terminal");
    const mb0 = await evaluate(send, rect(".qfab"));
    const mball0 = await evaluate(send, rect(".ivyea-agent-fab"));
    assert.ok(mball0, "手机终端页应有对话球");
    assertBeside(mball0, mb0, "bottom", "手机默认右下角");
    await touchDrag(send, center(mb0), -150, -300);
    const mball1 = await evaluate(send, rect(".ivyea-agent-fab"));
    assert.ok(mball1.y < mball0.y - 250, `手机上拖小标没拖动：${JSON.stringify([mball0, mball1])}`);
    await go("/terminal");
    const mball2 = await evaluate(send, rect(".ivyea-agent-fab"));
    assert.ok(Math.abs(mball2.y - mball1.y) <= 2, `刷新后位置没记住：${JSON.stringify([mball1, mball2])}`);
    //    手机上拖球本身
    await touchDrag(send, center(mball2), 0, 200);
    const mball3 = await evaluate(send, rect(".ivyea-agent-fab"));
    assert.ok(mball3.y > mball2.y + 150, `手机上拖球没拖动：${JSON.stringify([mball2, mball3])}`);
    //    手机：贴顶 / 贴底并排
    await touchDrag(send, center(mball3), 0, -2000);
    assertBeside(await evaluate(send, rect(".ivyea-agent-fab")), await evaluate(send, rect(".qfab")), "top", "手机贴顶");
    const mball4 = await evaluate(send, rect(".ivyea-agent-fab"));
    await touchDrag(send, center(mball4), 0, 2000);
    assertBeside(await evaluate(send, rect(".ivyea-agent-fab")), await evaluate(send, rect(".qfab")), "bottom", "手机贴底");

    assert.deepEqual(errors, [], "页面报错：\n" + errors.join("\n"));
    console.log("fab-drag: ok");
  } finally {
    chrome.kill("SIGKILL");
    harness.kill("SIGTERM");
    await rm(profile, { recursive: true, force: true }).catch(() => undefined);
  }
}

run().catch((e) => { console.error(e); process.exit(1); });
