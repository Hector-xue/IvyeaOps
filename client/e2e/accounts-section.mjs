/**
 * 服务器监控 → AI 额度 → 各家账号区：在真实 <App/> 里按 2026-12-15 维护者截图的样子跑一遍（验证台 ?accts=real）。
 *
 * 钉住的事（用户：「为什么一个登录三个都显示？为什么 codex 的有小卡片显示当前在用，另外两个没有」）：
 *   1. 终端里登录、还没存进账号库的号（Claude、Antigravity）也是一张卡：标「当前在用」「终端里登录的」，额度取额度监控读到的
 *   2. 在 Codex 里添加账号（设备码，原来没登录）→「已登录 …，现在就在用它」只出现在 Codex 那一块，另外两家没有
 *   3. 免费版 Codex 只有一个用完了的 30 天窗口：卡上写「30 天窗口」和已用 100%，不再是「没读到额度」
 *   4. 手机宽度不横向溢出
 *
 * 跑：HARNESS_PORT=5297 node e2e/accounts-section.mjs
 */
import assert from "node:assert/strict";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";

import { WsCDP, chromeArgs, delay, evaluate, waitFor } from "./cdp.mjs";
import { ORIGIN, startHarness } from "./harnessServer.mjs";

const sec = (label) => `document.querySelector(${JSON.stringify(`section.acx-sec[aria-label="${label} 账号"]`)})`;
const tap = (expr) => `(() => { const el = ${expr}; el.scrollIntoView({ block: "center" }); el.click(); return true; })()`;

async function run() {
  const harness = await startHarness();
  const profile = await mkdtemp(path.join(os.tmpdir(), "ivyea-accounts-profile-"));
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
    await send("Page.navigate", { url: `${ORIGIN}/?t=zhumo-light&r=/servmon&accts=real` });
    await waitFor(send, `!!${sec("Antigravity")}`, "三家账号区", 120_000);

    // 1
    for (const [name, who] of [["Claude Code", "ab***@example.com"], ["Antigravity", "lx***@example.com"]]) {
      const cardsIn = await evaluate(send, `[...${sec(name)}.querySelectorAll(".acx-card")].map((c) => c.innerText)`);
      assert.equal(cardsIn.length, 1, `${name} 应该有一张当前登录的卡：${JSON.stringify(cardsIn)}`);
      assert.ok(cardsIn[0].includes(who) && cardsIn[0].includes("当前在用") && cardsIn[0].includes("终端里登录的"), cardsIn[0]);
      assert.ok(await evaluate(send, `${sec(name)}.querySelectorAll(".acx-card .qp-win").length >= 1`), `${name} 卡上没有额度条`);
    }
    assert.equal(await evaluate(send, `!!${sec("Codex")}.querySelector(".acx-card")`), false, "Codex 原来没登录，不该有卡");

    // 2
    await evaluate(send, tap(`[...${sec("Codex")}.querySelectorAll("button")].find((b) => b.innerText.includes("添加账号"))`));
    await waitFor(send, `!!${sec("Codex")}.querySelector(".acx-done")`, "Codex 登录完成", 30_000);
    const doneIn = await evaluate(send, `[...document.querySelectorAll(".acx-done")].map((d) => d.closest("section").getAttribute("aria-label"))`);
    assert.deepEqual(doneIn, ["Codex 账号"], "登录成功的提示只该在 Codex 那一块：" + doneIn);
    assert.ok((await evaluate(send, `${sec("Codex")}.querySelector(".acx-done").innerText`)).includes("现在就在用它"));

    // 3
    const codex = await evaluate(send, `${sec("Codex")}.querySelector(".acx-card").innerText`);
    assert.ok(codex.includes("30 天窗口") && codex.includes("100%") && codex.includes("当前在用") && !codex.includes("没读到额度"), codex);

    await evaluate(send, `${sec("Claude Code")}.scrollIntoView({ block: "start" }); 1`);
    await delay(300);
    await writeFile(path.join(shots, "accounts-section-desktop.png"),
      Buffer.from((await send("Page.captureScreenshot", { format: "png" })).data, "base64"));

    // 4
    await send("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
    await delay(500);
    const over = await evaluate(send, `document.documentElement.scrollWidth - innerWidth`);
    assert.ok(over <= 0, "手机宽度横向溢出 " + over + "px");

    assert.deepEqual(errors, [], "页面报错：" + errors.join("\n"));
    console.log("accounts-section e2e ✓");
  } finally {
    chrome.kill("SIGKILL");
    harness.kill("SIGTERM");
    await delay(300);
    await rm(profile, { recursive: true, force: true }).catch(() => {});
  }
}

run().catch((e) => { console.error(e); process.exit(1); });
