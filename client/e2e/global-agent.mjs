/**
 * 系统配置 → 智能体：切全局、实测、接入共享层，在真实 <App/> 里点一遍。
 *
 * 钉住的事：
 *   1. 本机六家都列出来（2026-12-15 加了 Grok），没装的不给「设为全局」，当前全局有标记
 *   2. 点「设为全局」后标记真的挪过去，页头「全局」跟着变，看图路线跟着变（能看图的直接自己看）
 *   3. 「实测」把文本和看图两段结果都写出来
 *   4. 共享层没接的能一键接上，状态当场变
 *   5. 手机宽度下没有横向溢出
 *   7. 换全局智能体 / 给它指定模型后，任务台的模型位**马上**跟着变（以前要发一条消息才变）
 *   6. 界面只认能力旗子（2026-12-09 解耦复查）：自带共享层的那家显示「内置」、不给断开；
 *      「各家用哪个模型」只列能在 ops 里指定模型的那几家
 *
 * 跑：node e2e/global-agent.mjs
 */
import assert from "node:assert/strict";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";

import { WsCDP, chromeArgs, click, delay, evaluate, waitFor } from "./cdp.mjs";
import { ORIGIN, startHarness } from "./harnessServer.mjs";

// 选择器里只用单引号：cdp.click 把选择器放进双引号字符串里求值
const row = (id) => `.agx-row[data-agent='${id}']`;
const q = (sel) => JSON.stringify(sel);
// 真鼠标点：先滚进视口（2026-12-15 起智能体列表在连接卡里，位置更靠下，视口外的坐标点不到东西）
const tap = async (send, sel) => {
  await evaluate(send, `document.querySelector(${q(sel)})?.scrollIntoView({ block: "center" })`);
  await delay(150);
  await click(send, sel);
};
const text = (send, sel) => evaluate(send, `(document.querySelector(${q(sel)})?.innerText || "")`);

async function run() {
  const harness = await startHarness();
  const profile = await mkdtemp(path.join(os.tmpdir(), "ivyea-global-agent-profile-"));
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
    // 真实入口：系统配置是个对话框，各处靠全局事件带分区打开（lib/settingsNav.openSettings）
    await send("Page.navigate", { url: ORIGIN + "/?r=/console" });
    await waitFor(send, `!!document.querySelector(".cc-input")`, "任务台加载", 20_000);
    await evaluate(send, `window.dispatchEvent(new CustomEvent("ivyea-ops:open-settings", { detail: { section: "agents" } }))`);
    // 老深链 section=agents：现在落到「全局智能体」连接卡（2026-12-15 起选谁在连接卡里）
    await waitFor(send, `document.querySelectorAll(".agx-row").length === 6`, "六家智能体列出来", 20_000);
    assert.equal(await evaluate(send, `document.querySelector(".cnx-card.sel .cnx-name")?.innerText`), "全局智能体");

    // 1
    assert.equal(await evaluate(send, `document.querySelectorAll(".agx-row.is-on").length`), 1);
    assert.ok((await text(send, row("ivyea"))).includes("全局"));
    assert.equal(await evaluate(send, `!!document.querySelector(${q(row("hermes") + " [data-act='select']")})`), false,
      "没装的不该有「设为全局」");
    assert.ok((await text(send, row("hermes"))).includes("没装"));
    assert.ok((await text(send, row("codex"))).includes("codex login"), "没登录要说去哪登录");
    assert.ok((await text(send, ".agx-now")).includes("看图模型代看"));

    // 6（在切全局之前看：这时 IvyeaAgent 是全局）
    assert.ok((await text(send, row("ivyea"))).includes("共享层 · 内置"), "自带共享层的那家要显示内置");
    assert.equal(await evaluate(send, `!!document.querySelector(${q(row("ivyea") + " [data-act='disconnect']")})`), false,
      "自带的共享层不该给「断开」");
    assert.ok(!(await text(send, row("claude"))).includes("内置"), "外部智能体的共享层不是内置的");
    await tap(send, "#agent-models .hsf-hd");
    await waitFor(send, `document.querySelectorAll("#agent-models .agx-model").length > 0`, "展开「各家用哪个模型」");
    const modelRows = await evaluate(send, `[...document.querySelectorAll("#agent-models .agx-model > span")].map((el) => el.innerText)`);
    assert.equal(modelRows.length, 4, "只列装了且能指定模型的四家：" + JSON.stringify(modelRows));
    assert.ok(!modelRows.some((t) => t.includes("IvyeaAgent")), "IvyeaAgent 的模型在「IvyeaAgent 设置」里配，不在这里");

    const chip = ".cc-chip-model .cc-chip-label";
    assert.equal(await text(send, chip), "deepseek-v4-pro", "IvyeaAgent 是全局时模型位显示它的主脑");

    // 2
    await tap(send, `${row("claude")} [data-act='select']`);
    await waitFor(send, `document.querySelector(${q(row("claude"))}).classList.contains("is-on")`, "全局挪到 Claude");
    assert.equal(await evaluate(send, `document.querySelectorAll(".agx-row.is-on").length`), 1);
    const now = await text(send, ".agx-now");
    assert.ok(now.includes("Claude Code") && now.includes("主脑直读"), now);
    assert.ok((await text(send, ".agx-notice")).includes("已切到 Claude Code"));

    // 3
    await tap(send, `${row("claude")} [data-act='probe']`);
    await waitFor(send, `(document.querySelector(${q(row("claude") + " .agx-probe")})?.innerText || "").includes("看图：通过")`,
      "实测结果写出来");
    assert.ok((await text(send, `${row("claude")} .agx-probe`)).includes("文本：通过"));

    // 4
    await waitFor(send, `!!document.querySelector(${q(row("antigravity") + " [data-act='connect']")})`, "Antigravity 显示未接入");
    await tap(send, `${row("antigravity")} [data-act='connect']`);
    await waitFor(send, `(document.querySelector(${q(row("antigravity") + " .agx-chip")})?.innerText || "").includes("已接入")`,
      "接入后状态变");

    // 7 —— 不发消息，模型位自己跟着变
    await waitFor(send, `(document.querySelector(${q(chip)})?.innerText || "") === "Claude Code"`, "切到 Claude 后模型位马上变");
    assert.ok((await evaluate(send, `document.querySelector(".cc-chip-model").title`)).includes("系统配置 → 全局智能体"),
      "外部智能体的模型位只读，提示去哪里指定");
    assert.equal(await evaluate(send, `!!document.querySelector(".cc-chip-model .cc-chip-chev")`), false,
      "外部智能体不认逐轮模型，不该给下拉");
    // 在「各家用哪个模型」里给 Claude 指定一个：真输入框 + 真保存按钮
    const claudeModel = `[...document.querySelectorAll("#agent-models .agx-model")].find((el) => el.innerText.startsWith("Claude Code"))`;
    await evaluate(send, `(() => { const box = ${claudeModel}.querySelector("input"); box.focus(); })()`);
    await send("Input.insertText", { text: "opus-x" });
    await evaluate(send, `${claudeModel}.querySelector("button").click()`);
    await waitFor(send, `(document.querySelector(${q(chip)})?.innerText || "") === "opus-x"`,
      "在 ops 里给它指定的模型，模型位马上显示出来");
    assert.ok((await evaluate(send, `document.querySelector(".cc-chip-model").title`)).includes("Claude Code · opus-x"),
      "悬停提示写全「谁 · 模型」");
    await tap(send, `${row("ivyea")} [data-act='select']`);
    await waitFor(send, `(document.querySelector(${q(chip)})?.innerText || "") === "deepseek-v4-pro"`, "切回 IvyeaAgent 后模型位马上变回");
    assert.equal(await evaluate(send, `!!document.querySelector(".cc-chip-model .cc-chip-chev")`), true,
      "IvyeaAgent 认逐轮模型，下拉回来");
    await tap(send, `${row("claude")} [data-act='select']`);       // 后面几步按 Claude 是全局来看

    const shot = await send("Page.captureScreenshot", { format: "png" });
    await writeFile(path.join(process.env.SHOT_DIR || os.tmpdir(), "global-agent-desktop.png"), Buffer.from(shot.data, "base64"));

    // 5
    await send("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
    await delay(400);
    const overflow = await evaluate(send, `[...document.querySelectorAll(".agx, .agx *")]
      .filter((el) => el.getBoundingClientRect().right > window.innerWidth + 1).map((el) => el.className).slice(0, 5)`);
    assert.deepEqual(overflow, [], "手机宽度下智能体卡片有元素溢出：" + overflow.join(", "));
    const mshot = await send("Page.captureScreenshot", { format: "png", captureBeyondViewport: false });
    await writeFile(path.join(process.env.SHOT_DIR || os.tmpdir(), "global-agent-mobile.png"), Buffer.from(mshot.data, "base64"));

    assert.deepEqual(errors, [], "页面报错：" + errors.join("\n"));
    console.log("global-agent e2e ✓");
  } finally {
    chrome.kill("SIGKILL");
    harness.kill("SIGTERM");
    await rm(profile, { recursive: true, force: true }).catch(() => {});
  }
}

run().catch((e) => { console.error(e); process.exit(1); });
