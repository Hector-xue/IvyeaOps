// 外部智能体（Claude Code / Codex …）跑的任务台会话，在真实组件树里的样子：
//   1. 左栏条目带上那一家的名字（续聊也由它接着跑，别让人以为是 IvyeaAgent）
//   2. 打开它，没有「回到这里」（外部智能体不记文件快照，按轮回退做不了）
//   3. 对照组：IvyeaAgent 的会话照旧有「回到这里」
import assert from "node:assert/strict";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";

import { WsCDP, chromeArgs, evaluate, waitFor } from "./cdp.mjs";
import { ORIGIN, startHarness } from "./harnessServer.mjs";

const EXT = "ext-claude-0a1b2c3d4e5f6789";

async function run() {
  const harness = await startHarness();
  const profile = await mkdtemp(path.join(os.tmpdir(), "ivyea-ext-session-profile-"));
  const { cdp, chrome } = await WsCDP.launch(chromeArgs(profile));
  try {
    const { targetId } = await cdp.send("Target.createTarget", { url: "about:blank" });
    const { sessionId } = await cdp.send("Target.attachToTarget", { targetId, flatten: true });
    const send = (method, params = {}) => cdp.send(method, params, sessionId);
    const errors = [];
    cdp.on("Runtime.exceptionThrown", (params, s) => {
      if (s === sessionId) errors.push(params.exceptionDetails?.text || "browser exception");
    });
    await Promise.all([send("Page.enable"), send("Runtime.enable")]);
    await send("Emulation.setDeviceMetricsOverride",
               { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });

    await send("Page.navigate", { url: `${ORIGIN}/?r=/console` });
    await waitFor(send, `!!document.querySelector(".cc-input")`, "任务台输入框", 60_000);

    // ── 对照组：IvyeaAgent 的会话有「回到这里」 ──────────────────────────
    await send("Page.navigate", { url: `${ORIGIN}/console?session=s3` });
    await waitFor(send, `document.querySelectorAll(".cc-bubble").length > 0`, "IvyeaAgent 会话载入", 30_000);
    assert.ok(await evaluate(send, `document.querySelectorAll(".cc-rewind").length > 0`),
              "IvyeaAgent 的会话应该有「回到这里」");

    // ── 外部智能体会话 ──────────────────────────────────────────────────
    await send("Page.navigate", { url: `${ORIGIN}/console?session=${EXT}` });
    await waitFor(send, `document.querySelectorAll(".cc-bubble").length > 0`, "外部会话载入", 30_000);
    assert.equal(await evaluate(send, `document.querySelectorAll(".cc-rewind").length`), 0,
                 "外部智能体的会话不该摆出「回到这里」");

    await waitFor(send, `!!document.querySelector(".sb-sess .src-agent")`, "左栏智能体标签", 20_000);
    const tag = await evaluate(send, `(() => {
      const el = document.querySelector(".sb-sess .src-agent");
      const row = el.closest(".sb-sess");
      const r = el.getBoundingClientRect(), rr = row.getBoundingClientRect();
      const t = row.querySelector(".sb-sess-title").getBoundingClientRect();
      return { text: el.textContent.trim(), row: row.textContent,
               inside: r.right <= rr.right + 0.5 && r.left >= rr.left - 0.5,
               overlapTitle: r.left < t.right - 0.5, h: r.height, titleW: t.width };
    })()`);
    assert.equal(tag.text, "Claude");                // 左栏窄：短名，全名在悬停提示里
    assert.ok(tag.row.includes("帮我看看这个 ASIN 的广告结构"), "标签挂在那条外部会话上");
    assert.ok(tag.inside, `标签不能溢出条目：${JSON.stringify(tag)}`);
    assert.ok(!tag.overlapTitle, `标签不能压住标题：${JSON.stringify(tag)}`);
    assert.ok(tag.titleW >= 70, `标题不能被挤没：${JSON.stringify(tag)}`);

    const clip = await evaluate(send, `(() => {
      const row = document.querySelector(".sb-sess .src-agent").closest(".sb-sess");
      row.scrollIntoView({ block: "center" });
      const r = row.getBoundingClientRect();
      return { x: 0, y: Math.max(0, r.top - 120), width: 300, height: 260, scale: 2 };
    })()`);
    const shot = await send("Page.captureScreenshot", { format: "png", clip });
    await writeFile(path.join(process.env.SHOT_DIR || os.tmpdir(), "external-session.png"),
                    Buffer.from(shot.data, "base64"));

    assert.deepEqual(errors, [], "页面不能抛异常");
    process.stdout.write("external session checks passed\n");
  } finally {
    chrome.kill("SIGKILL");
    harness.kill("SIGTERM");
    await rm(profile, { recursive: true, force: true }).catch(() => {});
  }
}

await run();
