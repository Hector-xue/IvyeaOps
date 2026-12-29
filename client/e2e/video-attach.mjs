/**
 * 视频给智能体看（ADR-0081）：任务台和 Bot 新工作单里附一段视频 → 上传 → 抽帧 / 看画面 / 转写进度 →
 * 完成后芯片上有缩略图和「时长 · 看了几帧 · 转写多少字」；没处理完前不许发（发出去智能体只会看到半份）。
 *
 * 跑：HARNESS_PORT=5297 node e2e/video-attach.mjs
 */
import assert from "node:assert/strict";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";

import { WsCDP, chromeArgs, delay, evaluate, waitFor } from "./cdp.mjs";
import { ORIGIN, startHarness } from "./harnessServer.mjs";

const SHOTS = process.env.SHOTS || "";

async function open(cdp, route, ready) {
  const { targetId } = await cdp.send("Target.createTarget", { url: "about:blank" });
  const { sessionId } = await cdp.send("Target.attachToTarget", { targetId, flatten: true });
  const send = (method, params = {}) => cdp.send(method, params, sessionId);
  await Promise.all([send("Page.enable"), send("Runtime.enable"), send("DOM.enable")]);
  await send("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
  await send("Page.navigate", { url: `${ORIGIN}/?t=ivy-light&r=${encodeURIComponent(route)}` });
  await waitFor(send, ready, route, 120_000);
  await delay(900);
  await evaluate(send, `(() => { const b = [...document.querySelectorAll("button")].find((x) => x.textContent.trim() === "跳过"); b && b.click(); return 1; })()`);
  const shot = async (name) => {
    if (!SHOTS) return;
    await writeFile(path.join(SHOTS, name), Buffer.from((await send("Page.captureScreenshot", { format: "png" })).data, "base64"));
  };
  const setFile = async (sel, file) => {
    const { root } = await send("DOM.getDocument", { depth: -1 });
    const { nodeId } = await send("DOM.querySelector", { nodeId: root.nodeId, selector: sel });
    assert.ok(nodeId, `找不到 ${sel}`);
    await send("DOM.setFileInputFiles", { nodeId, files: [file] });
  };
  return { send, shot, setFile, close: () => cdp.send("Target.closeTarget", { targetId }) };
}

async function run() {
  const harness = await startHarness();
  const profile = await mkdtemp(path.join(os.tmpdir(), "ivyea-video-"));
  const file = path.join(profile, "复现录屏.mp4");
  await writeFile(file, Buffer.alloc(4096, 1));
  const { cdp, chrome } = await WsCDP.launch(chromeArgs(profile));
  try {
    // 1. 任务台
    let p = await open(cdp, "/console", `!!document.querySelector(".cc-input")`);
    // 任务台输入框那一块里的文件框（页面上可能还有别的上传框）
    assert.ok(await evaluate(p.send, `(() => { let n = document.querySelector(".cc-input"); while (n && !n.querySelector("input[type=file]")) n = n.parentElement;
      const f = n && n.querySelector("input[type=file]"); f && f.setAttribute("data-e2e", "composer-file"); return !!f; })()`), "任务台的文件框");
    await p.setFile("input[data-e2e=composer-file]", file);
    await waitFor(p.send, `!!document.querySelector(".cc-video.busy")`, "处理中芯片", 10_000);
    await p.shot("video-busy.png");
    await waitFor(p.send, `!!document.querySelector(".cc-video:not(.busy)")`, "处理完", 20_000);
    const chip = await evaluate(p.send, `document.querySelector(".cc-video").textContent`);
    assert.ok(chip.includes("01:12") && chip.includes("看了 4 帧") && chip.includes("转写 1834 字"), chip);
    assert.equal(await evaluate(p.send, `document.querySelectorAll(".cc-video .cc-video-thumb").length`), 3, "最多三张缩略图");
    await p.shot("video-done.png");
    await p.close();

    // 2. Bot 新工作单：附材料
    p = await open(cdp, "/bots", `!!document.querySelector(".bx-composer")`);
    await p.setFile(".bx-composer input[type=file]", file);
    await waitFor(p.send, `[...document.querySelectorAll(".bx-mats .cc-doc")].some((x) => x.classList.contains("busy"))`, "Bot 材料处理中", 10_000);
    const set = `(() => { const el = document.querySelector(".bw-goal textarea"); Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value").set.call(el, "看一下录屏里的价格问题，修好"); el.dispatchEvent(new Event("input", { bubbles: true })); return 1; })()`;
    await evaluate(p.send, set);
    assert.ok(await evaluate(p.send, `[...document.querySelectorAll(".bx-composer .dsx-btn")].find((b) => b.textContent.includes("拆任务")).disabled`), "材料没好不让开");
    await waitFor(p.send, `!!document.querySelector(".bx-mats .cc-doc:not(.busy)")`, "Bot 材料处理完", 20_000);
    assert.ok(await evaluate(p.send, `document.querySelector(".bx-mats").textContent.includes("看了 4 帧")`));
    assert.ok(!(await evaluate(p.send, `[...document.querySelectorAll(".bx-composer .dsx-btn")].find((b) => b.textContent.includes("拆任务")).disabled`)), "好了能开");
    await p.shot("video-bots.png");
    await p.close();
    console.log("video-attach OK");
  } finally {
    chrome.kill("SIGKILL");
    harness.kill("SIGTERM");
    await delay(500);
    await rm(profile, { recursive: true, force: true }).catch(() => {});
  }
}

run().catch((e) => { console.error(e); process.exit(1); });
