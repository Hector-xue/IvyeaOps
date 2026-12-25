/**
 * Listing：多张产品真值、看图失败原因、竞品拆解，在真实 <App/> 里点一遍（?lst=full 的模拟数据）。
 *
 * 钉住的事：
 *   1. 每张上传图下面有「这张图是什么」下拉；只有主图带「主图」角标
 *   2. 把另一张设为主图：角标挪过去，原主图自动变成「其他角度」
 *   3. AI 分析区把「看图没做全」的原因照实列出，看图结果可展开
 *   4. 文案页：竞品 ASIN 默认带上上次拆过的；拆解面板列出每家标题长度（超 75 标红）、空白点、没做成的部分
 *   5. 乱填 ASIN 有提示；手机宽度不横向溢出
 *   0. 采集只拿到 1 张图时，提示里写出每一层失败的原因
 *
 * 跑：HARNESS_PORT=5299 node e2e/listing-truth.mjs
 */
import assert from "node:assert/strict";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";

import { WsCDP, chromeArgs, click, delay, evaluate, waitFor } from "./cdp.mjs";
import { ORIGIN, startHarness } from "./harnessServer.mjs";

const q = (sel) => JSON.stringify(sel);
const text = (send, sel) => evaluate(send, `(document.querySelector(${q(sel)})?.innerText || "")`);
const item = (f) => `.lst-upload-item[data-file='${f}']`;

async function run() {
  const harness = await startHarness();
  const profile = await mkdtemp(path.join(os.tmpdir(), "ivyea-listing-truth-profile-"));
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
    await send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
    await send("Page.navigate", { url: ORIGIN + "/?r=/listing&lst=full" });
    await waitFor(send, `!!document.querySelector(".lst-project-card")`, "项目列表", 20_000);
    await click(send, ".lst-project-card");
    await waitFor(send, `document.querySelectorAll(".lst-upload-item").length === 3`, "三张产品真值", 20_000);

    // 0：采集只拿到 1 张图时，提示里照实写出每一层为什么没拿到（scrape_notes），不再只说一句「多半被拦了」
    const callouts = await evaluate(send, `[...document.querySelectorAll(".lst-callout.warn")].map((e) => e.innerText).join("\\n")`);
    assert.ok(callouts.includes("这次只采到 1 张图") && callouts.includes("Amazon 直连 5 次都被反爬拦截"), callouts);

    // 1
    assert.ok((await text(send, ".lst-step")).includes("产品真值"));
    assert.equal(await evaluate(send, `document.querySelectorAll(".lst-white-badge").length`), 1);
    assert.ok(await evaluate(send, `!!document.querySelector(${q(item("white.png") + " .lst-white-badge")})`));
    assert.equal(await evaluate(send, `document.querySelector(${q(item("side.png") + " .lst-role")}).value`), "angle");
    await evaluate(send, `document.querySelector(".lst-upload-row").scrollIntoView({ block: "center" })`);
    await delay(200);
    await click(send, item("zip.png") + " .lst-role");
    await waitFor(send, `!!document.querySelector(".dsx-field-popup [role=option]")`, "图片用途菜单");
    const opts = await evaluate(send, `[...document.querySelectorAll(".dsx-field-popup .dsx-menu-text")].map(o => o.innerText)`);
    assert.ok(opts.includes("细节") && opts.includes("包装"), opts.join(","));

    // 2：实际打开主题菜单，再把细节图指定为主图
    await click(send, ".dsx-field-popup [role=option][value='primary']");
    await waitFor(send, `!!document.querySelector(${q(item("zip.png") + " .lst-white-badge")})`, "主图角标挪到新图");
    assert.equal(await evaluate(send, `document.querySelectorAll(".lst-white-badge").length`), 1);
    assert.equal(await evaluate(send, `document.querySelector(${q(item("white.png") + " .lst-role")}).value`), "angle",
      "原主图应自动变成「角度」");

    // 3
    const ve = await text(send, "[data-testid='vision-errors']");
    assert.ok(ve.includes("Claude Code 直接看") && ve.includes("1 张图读取/下载失败"), ve);
    assert.ok((await text(send, ".lst-insights summary")).includes("看图结果"));
    await evaluate(send, `document.querySelector(".lst-upload-row").scrollIntoView({ block: "start" })`);
    await delay(200);
    await writeFile(path.join(shots, "listing-truth-product.png"),
      Buffer.from((await send("Page.captureScreenshot", { format: "png" })).data, "base64"));

    // 4
    await evaluate(send, `document.querySelector(".lsx-steps").scrollIntoView({ block: "center" })`);
    await delay(200);
    await click(send, ".lsx-step:nth-child(2)");
    await waitFor(send, `!!document.querySelector("[data-testid='competitor-teardown']")`, "竞品拆解面板");
    assert.equal(await evaluate(send, `document.querySelector("[data-testid='competitor-asins']").value`), "B0COMP0001 B0COMP0002");
    const ct = await text(send, "[data-testid='competitor-teardown']");
    for (const want of ["竞品拆解（2 家）", "标题 131 字符（超 75）", "没人讲抗摔", "我们的标题", "没做成的部分", "B0COMP0003"]) {
      assert.ok(ct.includes(want), `拆解面板缺「${want}」`);
    }
    assert.equal(await evaluate(send, `document.querySelectorAll(".lst-ct-head .lst-ct-over").length`), 1, "只有超 75 的那家标红");
    await evaluate(send, `document.querySelector("[data-testid='competitor-teardown']").scrollIntoView()`);
    await writeFile(path.join(shots, "listing-truth-copy.png"),
      Buffer.from((await send("Page.captureScreenshot", { format: "png" })).data, "base64"));

    // 5
    await evaluate(send, `(() => {
      const el = document.querySelector("[data-testid='competitor-asins']");
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(el, "abc 123");
      el.dispatchEvent(new Event("input", { bubbles: true }));
    })()`);
    await waitFor(send, `(document.querySelector(".lst-extra-notes .lst-ct-over")?.innerText || "").includes("没认出 ASIN")`, "乱填有提示");

    await send("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
    await delay(400);
    const overflow = await evaluate(send, `[...document.querySelectorAll(".lst-ct, .lst-ct *, .lst-extra-notes, .lst-extra-notes *")]
      .filter((el) => el.getBoundingClientRect().right > window.innerWidth + 1).map((el) => el.className || el.tagName).slice(0, 5)`);
    assert.deepEqual(overflow, [], "手机宽度溢出：" + overflow.join(", "));
    await writeFile(path.join(shots, "listing-truth-mobile.png"),
      Buffer.from((await send("Page.captureScreenshot", { format: "png" })).data, "base64"));

    assert.deepEqual(errors, [], "页面报错：" + errors.join("\n"));
    console.log("listing-truth e2e ✓");
  } finally {
    chrome.kill("SIGKILL");
    harness.kill("SIGTERM");
    await rm(profile, { recursive: true, force: true }).catch(() => {});
  }
}

run().catch((e) => { console.error(e); process.exit(1); });
