/**
 * 服务器监控 → AI 额度：在真实 <App/> 里看一遍（数据是验证台的 /monitor/quota 假接口，状态照本机真跑的结果摆）。
 *
 * 钉住的事（2026-12-09 用户：「服务器监控里面也加一个类似的配额监控，参考 VibeBar」）：
 *   1. 四家都列出来：读到的写每个窗口的「已用」（2026-12-10 用户：各家官方都显示已用，剩余显示看不惯），
 *      剩余写在小字里；读不到的照实写原因 + 下一步，原文能展开；每家有自己的标志
 *   2. 仪表默认看在用且有额度的那一家（Claude 当前会话已用 83% / 剩 17%；用完的 Antigravity 不抢），点别的卡切过去
 *   3. 页面上不出现完整邮箱（只给打码后的账号）
 *   4. 朱墨主题：同一张卡第二条进度条是墨色、第一条是朱红；常春藤里两条同色（不受影响）
 *   5. 收件箱有额度提醒时多一个「AI 额度」筛选，点提醒跳回 /servmon#quota
 *   6. 手机宽度不横向溢出
 *
 * 跑：HARNESS_PORT=5297 node e2e/quota-panel.mjs
 */
import assert from "node:assert/strict";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";

import { WsCDP, chromeArgs, delay, evaluate, waitFor } from "./cdp.mjs";
import { ORIGIN, startHarness } from "./harnessServer.mjs";

const cards = `[...document.querySelectorAll("#quota .qp-card")]`;
const card = (name) => `${cards}.find((c) => c.querySelector(".qp-name b").innerText === ${JSON.stringify(name)})`;
const barColors = (name) => `[...${card(name)}.querySelectorAll(".qp-bar i")].map((i) => getComputedStyle(i).backgroundColor)`;

async function run() {
  const harness = await startHarness();
  const profile = await mkdtemp(path.join(os.tmpdir(), "ivyea-quota-profile-"));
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
    await send("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });

    const open = async (theme) => {
      await send("Page.navigate", { url: `${ORIGIN}/?t=${theme}&r=/servmon` });
      await waitFor(send, `${cards}.length === 5`, "五张额度卡（没装的那家不列）", 120_000);   // 冷启动的验证台第一次编译要一会儿
    };
    await open("zhumo-light");

    // 1
    const claude = await evaluate(send, `${card("Claude Code")}.innerText`);
    assert.ok(claude.includes("已用 83%") && claude.includes("剩 17%") && claude.includes("当前会话（5 小时）")
      && claude.includes("本周（全部模型）"), claude);
    // 每家有标志（不是首字母方块）
    const marks = await evaluate(send, `${cards}.map((c) => !!c.querySelector(".qp-mark img"))`);
    assert.deepEqual(marks, [true, true, true, true, true], "额度卡缺标志：" + marks);
    // 顺序：在用且有额度的打头、按量计费的余额、用完的、读不到的沉底（2026-12-15）
    const order = await evaluate(send, `${cards}.map((c) => c.querySelector(".qp-name b").innerText)`);
    assert.deepEqual(order, ["Claude Code", "DeepSeek", "Antigravity", "Codex", "Grok"], "额度卡顺序：" + order);
    const ds = await evaluate(send, `${card("DeepSeek")}.innerText`);
    assert.ok(ds.includes("余额 ¥3.40") && /(高峰|空闲)时段/.test(ds) && ds.includes("法定节假日"), ds);
    assert.ok((await evaluate(send, `${card("Claude Code")}.innerText`)).includes("在用"));
    // 进度条宽度 = 已用
    const w = await evaluate(send, `${card("Claude Code")}.querySelector(".qp-bar i").style.width`);
    assert.equal(w, "83%", "进度条应按已用画：" + w);
    assert.match(claude, /小时 \d+ 分后重置/);
    const codex = await evaluate(send, `${card("Codex")}.innerText`);
    assert.ok(!codex.includes("读不到") && codex.includes("登录失效") && codex.includes("codex login"), codex);
    assert.equal(await evaluate(send, `!!${card("Codex")}.querySelector(".qp-raw")`), false);
    await evaluate(send, `${card("Codex")}.querySelector(".qp-raw-btn").click()`);
    await waitFor(send, `${card("Codex")}.querySelector(".qp-raw")?.innerText.includes("401")`, "展开原文");
    assert.ok((await evaluate(send, `${card("Grok")}.innerText`)).includes("grok login"));

    // 2
    const focus = () => evaluate(send, `[document.querySelector("#quota .qp-focus-hd b").innerText, document.querySelector("#quota .qg-num").innerText.replace(/\\s/g, "")]`);
    assert.deepEqual(await focus(), ["Claude Code", "83%"]);
    await evaluate(send, `${card("Antigravity")}.click()`);
    await waitFor(send, `document.querySelector("#quota .qp-focus-hd b").innerText === "Antigravity"`, "切到 Antigravity");
    assert.deepEqual(await focus(), ["Antigravity", "100%"]);

    // 3
    const leak = await evaluate(send, `(document.querySelector("#quota").innerText.match(/[\\w.+-]{3,}@[\\w-]+\\.[\\w.]+/g) || [])`);
    assert.deepEqual(leak, [], "出现了没打码的邮箱");

    // 4
    const zm = await evaluate(send, barColors("Claude Code"));
    assert.equal(zm[1], "rgb(20, 21, 24)", "朱墨第二条应是墨色（--zm-obsidian #141518）：" + zm);
    assert.notEqual(zm[0], zm[1]);
    await evaluate(send, `document.getElementById("quota").scrollIntoView({ block: "start" })`);
    await delay(300);
    await writeFile(path.join(shots, "quota-panel-zhumo.png"),
      Buffer.from((await send("Page.captureScreenshot", { format: "png" })).data, "base64"));
    await open("ivy-light");
    const ivy = await evaluate(send, barColors("Claude Code"));
    // Claude 的当前会话剩 17% 落在提醒档（橙），本周那条是常态色：常春藤的常态色是绿
    assert.equal(ivy[1], "rgb(18, 161, 80)", "常春藤第二条应是常春藤绿：" + ivy);

    // 5
    await send("Page.navigate", { url: `${ORIGIN}/?r=/inbox` });
    await waitFor(send, `[...document.querySelectorAll(".dsx-seg button")].some((b) => b.innerText.includes("AI 额度"))`, "收件箱的 AI 额度筛选", 30_000);
    await evaluate(send, `[...document.querySelectorAll(".dsx-seg button")].find((b) => b.innerText.includes("AI 额度")).click()`);
    await waitFor(send, `document.querySelectorAll(".ibx-item").length === 1 && document.querySelector(".ibx-kind").innerText === "AI 额度"`, "只剩额度提醒");
    await evaluate(send, `document.querySelector(".ibx-item").click()`);
    await waitFor(send, `location.pathname === "/servmon" || new URLSearchParams(location.search).get("r") === "/servmon" || location.href.includes("servmon")`, "跳到服务器监控", 15_000);
    await waitFor(send, `${cards}.length === 5`, "额度卡出现", 30_000);

    // 6
    await send("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
    await open("zhumo-light");
    await delay(300);
    const overflow = await evaluate(send, `document.documentElement.scrollWidth - document.documentElement.clientWidth`);
    assert.ok(overflow <= 1, `手机宽度横向溢出 ${overflow}px`);
    const clipped = await evaluate(send, `(() => {
      const box = document.querySelector("#quota").getBoundingClientRect();
      return [...document.querySelectorAll("#quota .qp-card, #quota .qp-focus, #quota .qp-actions button")]
        .filter((el) => el.getBoundingClientRect().right > box.right + 0.5).map((el) => el.className);
    })()`);
    assert.deepEqual(clipped, [], "手机宽度有东西伸出面板：" + clipped.join(" | "));
    await evaluate(send, `document.getElementById("quota").scrollIntoView({ block: "start" })`);
    await delay(300);
    await writeFile(path.join(shots, "quota-panel-mobile.png"),
      Buffer.from((await send("Page.captureScreenshot", { format: "png" })).data, "base64"));

    assert.deepEqual(errors, []);
    console.log("quota-panel: ok");
  } finally {
    chrome.kill("SIGKILL");
    harness.kill("SIGTERM");
    await rm(profile, { recursive: true, force: true }).catch(() => undefined);
  }
}

run().catch((e) => { console.error(e); process.exit(1); });
