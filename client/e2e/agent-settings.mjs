/**
 * 系统配置的智能体两块拆开 + AI 额度浮标选谁、怎么排（2026-12-15 维护者：「AI 模型」卡头写着 Antigravity 的状态、
 * 下面却是 IvyeaAgent 的设置；浮标显示没额度的 Antigravity 而不是有额度的 Claude；没登录的要沉底或不放）。
 *
 * 钉住的事：
 *   1. 连接卡叫「全局智能体」，展开是选谁 / 实测；IvyeaAgent 的厂商、Key 表单**不在**这张卡里（它配好了的时候），
 *      只有一个去「IvyeaAgent 设置」的入口
 *   2. 「智能体」一组里有「IvyeaAgent 设置」卡：卡头写在不在用，里面是模型 / 服务 / 订阅登录
 *   3. 切到 Claude 后：连接卡那一行马上变成 Claude Code；IvyeaAgent 设置卡头变「没在用」，里面说明现在用的是谁
 *   4. IvyeaAgent 还没配好（新用户、首启向导）：全局智能体卡里就地展开它的设置
 *   5. 浮标显示在用且有额度的 Claude（不是用完的 Antigravity）；弹出卡里能用的在上、用完的在中间、
 *      没登录 / 失效的收成一行一家沉底，没装的不列；DeepSeek 写余额和现在是高峰还是空闲
 *   6. 手机宽度不横向溢出
 *
 * 跑：HARNESS_PORT=5296 node e2e/agent-settings.mjs
 */
import assert from "node:assert/strict";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";

import { WsCDP, chromeArgs, click, delay, evaluate, waitFor } from "./cdp.mjs";
import { ORIGIN, startHarness } from "./harnessServer.mjs";

const q = (sel) => JSON.stringify(sel);
const text = (send, sel) => evaluate(send, `(document.querySelector(${q(sel)})?.innerText || "")`);
const aiCard = `[...document.querySelectorAll(".cnx-card")].find((c) => c.querySelector(".cnx-name")?.innerText === "全局智能体")`;
// 真鼠标点：先滚进视口（设置对话框里内容很长，视口外的坐标点不到东西）
const tap = async (send, sel, afterFold = null) => {
  if (!afterFold) await evaluate(send, `document.querySelector(${q(sel)})?.scrollIntoView({ block: "center" })`);
  // 连接卡与设置卡有独立的展开、定位动画。等按钮停止移动并核对真实落点。
  const landed = await evaluate(send, `(async () => {
    const selector = ${q(sel)};
    const deadline = performance.now() + 4000;
    let stableSince = performance.now(), x, y;
    let pending = ${q(afterFold)};
    while (performance.now() < deadline) {
      await new Promise(requestAnimationFrame);
      const el = document.querySelector(selector);
      if (!el || el.disabled) { stableSince = performance.now(); continue; }
      if (pending) {
        // “去看看”会在展开后异步滚到卡头。先确认真实落点，再回到连接卡选择智能体。
        const card = document.querySelector(pending);
        const host = card?.closest(".hs-in-dialog");
        const header = card?.querySelector(":scope > .hsf-hd");
        if (!host || !header) continue;
        const delta = card.getBoundingClientRect().top - host.getBoundingClientRect().top
          - host.clientTop - parseFloat(getComputedStyle(card).scrollMarginTop);
        const target = Math.max(0, Math.min(host.scrollHeight - host.clientHeight, host.scrollTop + delta));
        const h = header.getBoundingClientRect();
        if (Math.abs(target - host.scrollTop) > 1 ||
            !header.contains(document.elementFromPoint(h.left + h.width / 2, h.top + h.height / 2))) continue;
        pending = null;
        el.scrollIntoView({ block: "center", behavior: "instant" });
        stableSince = performance.now();
        continue;
      }
      const r = el.getBoundingClientRect();
      const cx = r.left + r.width / 2, cy = r.top + r.height / 2;
      if (cx !== x || cy !== y || !el.contains(document.elementFromPoint(cx, cy))) {
        x = cx; y = cy; stableSince = performance.now();
        continue;
      }
      if (performance.now() - stableSince < 180) continue;
      window.__settingsHits = [];
      for (const kind of ["mousedown", "mouseup", "click"]) {
        document.addEventListener(kind, e => {
          if (e.isTrusted && e.composedPath().includes(el)) window.__settingsHits.push(e.type);
        }, { capture: true, once: true });
      }
      return true;
    }
    return false;
  })()`);
  assert.ok(landed, "按钮移动中或不可点击 " + sel);
  await click(send, sel);
  assert.deepEqual(await evaluate(send, "window.__settingsHits"), ["mousedown", "mouseup", "click"], "点击目标漂移 " + sel);
};
const openSettings = (send) => evaluate(send, `window.dispatchEvent(new CustomEvent("ivyea-ops:open-settings", { detail: {} }))`);

// Vite 开发服务给出 SVG URL，构建后可能内联。核对当前图像的解码、实际像素和完整 SVG，
// XML 解析消除 URL 编码和属性引号差异，文件名、标题或供应商文案均不能代替图像本身。
const logoURL = id => new URL(`../src/components/quota/logos/${id}.svg`, import.meta.url);
async function checkLogo(send, selector, id) {
  const source = await readFile(logoURL(id), "utf8");
  // qpop-in 从 opacity:0 开始，在入场动画显示出图标之后再采样。
  await waitFor(send, `document.querySelector(${q(selector)})?.checkVisibility({opacityProperty:true, visibilityProperty:true})`, id + " 图标可见");
  const result = await evaluate(send, `(async () => {
    const img = document.querySelector(${q(selector)});
    await img.decode();
    const src = img.currentSrc;
    const uri = new URL(src);
    if (uri.protocol !== "data:" && uri.origin !== location.origin) throw Error("non-local logo");
    const response = await fetch(src);
    if (!response.ok) throw Error("missing logo");
    const xml = text => {
      const root = new DOMParser().parseFromString(text, "image/svg+xml").documentElement;
      if (root.localName !== "svg" || root.querySelector("parsererror")) throw Error("invalid logo");
      return new XMLSerializer().serializeToString(root);
    };
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = 64;
    const ctx = canvas.getContext("2d");
    ctx.drawImage(img, 0, 0, 64, 64);
    const painted = ctx.getImageData(0,0,64,64).data.some((x,i) => i%4 === 3 && x > 0);
    return {painted, visible: img.naturalWidth > 0 && img.naturalHeight > 0 && img.width > 0 && img.height > 0 &&
        img.checkVisibility({opacityProperty:true, visibilityProperty:true}),
      same: xml(await response.text()) === xml(${q(source)}), encoding: uri.protocol === "data:" ? "inline" : "file"};
  })()`);
  assert.ok(result.visible && result.painted, id + " 图标未呈现 " + JSON.stringify(result));
  assert.ok(result.same, id + " 图标内容不匹配");
  console.log("rendered", id, result.encoding);
}

async function run() {
  const harness = await startHarness();
  const profile = await mkdtemp(path.join(os.tmpdir(), "ivyea-agent-settings-profile-"));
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

    // ── 5：浮标（先看，后面切全局会改验证台状态）
    await send("Page.navigate", { url: ORIGIN + "/?r=/console" });
    await waitFor(send, `!!document.querySelector(".qfab .qp-mark img")`, "额度小标", 120_000);
    const chip = ".qfab .qp-mark img";
    await checkLogo(send, chip, "claude");
    const original = await evaluate(send, `document.querySelector(${q(chip)}).src`);
    const wrong = "data:image/svg+xml;base64," + (await readFile(logoURL("codex"))).toString("base64");
    await evaluate(send, `document.querySelector(${q(chip)}).src = ${q(wrong)}`);
    await assert.rejects(checkLogo(send, chip, "claude"), /claude 图标内容不匹配/);
    console.log("rejected Codex substituted for Claude");
    await evaluate(send, `document.querySelector(${q(chip)}).src = ${q(original)}`);
    await checkLogo(send, chip, "claude");
    assert.ok((await evaluate(send, `document.querySelector(".qfab").title`)).includes("Claude Code"));
    await click(send, ".qfab");
    await waitFor(send, `document.querySelectorAll(".qpop-row").length > 0`, "弹出卡");
    const rows = await evaluate(send, `[...document.querySelectorAll(".qpop-row .qpop-name")].map((e) => e.innerText)`);
    assert.deepEqual(rows, ["Claude Code", "DeepSeek", "Antigravity"], "能用的在上（在用的打头）、用完的在后：" + rows);
    const broken = await evaluate(send, `[...document.querySelectorAll(".qpop-broken li")].map((e) => e.innerText.replace(/\\s+/g, " ").trim())`);
    assert.deepEqual(broken, ["Codex 登录失效", "Grok 没登录"], "没登录 / 失效的沉底一行一家：" + broken);
    for (const [i, id] of ["claude", "deepseek", "antigravity"].entries()) {
      await checkLogo(send, `.qpop-list > li:nth-child(${i+1}) .qp-mark img`, id);
    }
    for (const [i, id] of ["codex", "grok"].entries()) {
      await checkLogo(send, `.qpop-broken > li:nth-child(${i+1}) .qp-mark img`, id);
    }
    const pop = await text(send, ".qpop");
    assert.ok(!pop.includes("Nowhere"), "没装的不该列出来");
    assert.ok((await text(send, ".qpop-row:first-child")).includes("在用"), "在用的那家要标出来");
    const ds = await evaluate(send, `[...document.querySelectorAll(".qpop-row")].find((r) => r.innerText.includes("DeepSeek")).innerText`);
    assert.ok(ds.includes("¥3.40") && /(高峰|空闲)时段(（[^）]+）)? · .+ 转(空闲|高峰)/.test(ds), "DeepSeek 写余额和峰谷：" + ds);
    await writeFile(path.join(shots, "quota-fab-pop.png"), Buffer.from((await send("Page.captureScreenshot", { format: "png" })).data, "base64"));
    await evaluate(send, `document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }))`);

    // ── 1：全局智能体卡
    await openSettings(send);
    await waitFor(send, `!!(${aiCard})`, "连接卡", 30_000);
    assert.ok((await evaluate(send, `${aiCard}.innerText`)).includes("IvyeaAgent"), "卡头写的是现在的全局智能体");
    await evaluate(send, `${aiCard}.click()`);
    await waitFor(send, `document.querySelectorAll(".cnx-panel .agx-row").length === 6`, "卡里列出各家");
    const panel = await text(send, ".cnx-panel");
    assert.ok(!panel.includes("模型厂商") && !panel.includes("API Key"), "IvyeaAgent 自己的设置不该在全局智能体卡里");
    assert.equal(await evaluate(send, `!!document.querySelector(".cnx-panel #ivyea-oauth, .cnx-panel #ivyea-service")`), false);
    assert.ok((await text(send, ".cnx-panel .gap-link")).includes("IvyeaAgent 设置"), "给一个去 IvyeaAgent 设置的入口");

    // ── 2：IvyeaAgent 设置卡
    const own = "#agent-ivyea-agent";
    await waitFor(send, `!!document.querySelector(${q(own)})`, "IvyeaAgent 设置卡");
    assert.equal(await text(send, `${own} .hsf-title`), "IvyeaAgent 设置");
    assert.ok((await text(send, `${own} .hsf-sum`)).startsWith("在用"), await text(send, `${own} .hsf-sum`));
    await tap(send, ".cnx-panel .gap-link .agx-link");
    await waitFor(send, `document.querySelector(${q(own)}).classList.contains("open")`, "入口点开 IvyeaAgent 设置");
    await waitFor(send, `document.querySelectorAll(${q(own + " .hsf-sub")}).length === 3`, "模型 / 服务 / 订阅登录三块");
    const subs = await evaluate(send, `[...document.querySelectorAll(${q(own + " .hsf-sub > .hsf-hd .hsf-title")})].map((e) => e.innerText)`);
    assert.deepEqual(subs, ["模型", "服务", "订阅登录"]);
    assert.equal(await evaluate(send, `!!document.querySelector(${q(own + " .agp-note")})`), false, "在用时不提示「没在用」");

    // ── 3：切到 Claude
    await tap(send, ".cnx-panel .agx-row[data-agent='claude'] [data-act='select']", own);
    await waitFor(send, `(${aiCard}.querySelector(".cnx-card-line")?.innerText || "").includes("Claude Code")`, "卡头那行跟着换成 Claude");
    await waitFor(send, `(document.querySelector(${q(own + " .hsf-sum")})?.innerText || "").startsWith("没在用")`, "IvyeaAgent 卡头变没在用");
    await waitFor(send, `!!document.querySelector(${q(own + " .agp-note")})`, "说明现在用的是谁");
    assert.ok((await text(send, `${own} .agp-note`)).includes("Claude Code"));
    assert.equal(await evaluate(send, `!!document.querySelector(".cnx-panel .gap-link")`), false, "Claude 没有自己的设置卡，不给入口");
    await writeFile(path.join(shots, "agent-settings-desktop.png"), Buffer.from((await send("Page.captureScreenshot", { format: "png" })).data, "base64"));

    // ── 6：手机
    await send("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
    await delay(400);
    const overflow = await evaluate(send, `[...document.querySelectorAll(".cnx-panel *, #agents-group *")]
      .filter((el) => el.getBoundingClientRect().right > window.innerWidth + 1).map((el) => el.className).slice(0, 5)`);
    assert.deepEqual(overflow, [], "手机宽度有元素溢出：" + overflow.join(", "));

    // ── 4：IvyeaAgent 还没配好（新验证台状态）
    await send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
    await send("Page.navigate", { url: ORIGIN + "/?ga=unready&r=/console" });
    await waitFor(send, `!!document.querySelector(".cc-input")`, "任务台", 30_000);
    await openSettings(send);
    await waitFor(send, `!!(${aiCard})`, "连接卡", 30_000);
    await evaluate(send, `${aiCard}.click()`);
    await waitFor(send, `!!document.querySelector(".cnx-panel .gap-own")`, "没配好时就地展开");
    await waitFor(send, `(document.querySelector(".cnx-panel .gap-own")?.innerText || "").includes("模型厂商")`, "它的模型表单直接展开");
    const ownInline = await text(send, ".cnx-panel .gap-own");
    assert.ok(ownInline.includes("IvyeaAgent 还没配好") && ownInline.includes("模型厂商"), ownInline);

    assert.deepEqual(errors, [], "页面报错：" + errors.join("\n"));
    console.log("agent-settings e2e ✓");
  } finally {
    chrome.kill("SIGKILL");
    harness.kill("SIGTERM");
    await rm(profile, { recursive: true, force: true }).catch(() => {});
  }
}

run().catch((e) => { console.error(e); process.exit(1); });
