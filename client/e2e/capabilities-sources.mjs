/**
 * 能力市场「授权」「MCP」两页（2026-12-16）。
 *
 * 钉住的是：
 *   1. 授权页列的是总清单：自己接的 Helium 10、西柚在；没填 Key 的 SIF 写「未配置」，不是「已接入」；
 *      出错的那家把原因写出来；卡片左下角没有表格的直角漏出来（末行首格跟着卡片圆角）；
 *   2. MCP 页有「数据源怎么到智能体手里」，Helium 10 走 ivyea-ops 中转；表头不是英文（朱墨会把英文表头转大写）；
 *   3. 手机宽度下两页都不横向溢出（以前 MCP 页内容 784 宽、屏幕 380）；授权页每行叠成两行。
 */
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import os from "node:os";
import path from "node:path";

import { WsCDP, chromeArgs, delay, evaluate, waitFor } from "./cdp.mjs";
import { ORIGIN, startHarness } from "./harnessServer.mjs";

async function open(cdp, route, width, height) {
  const { targetId } = await cdp.send("Target.createTarget", { url: "about:blank" });
  const { sessionId } = await cdp.send("Target.attachToTarget", { targetId, flatten: true });
  const send = (method, params = {}) => cdp.send(method, params, sessionId);
  await Promise.all([send("Page.enable"), send("Runtime.enable")]);
  const mobile = width < 600;
  await send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile });
  await send("Page.navigate", { url: `${ORIGIN}/?t=zhumo-light&r=${encodeURIComponent(route.split("?")[0])}` });
  await waitFor(send, `!!document.querySelector(".content")`, route, 120_000);
  // 验证台是内存路由：?tab= 进不了浏览器地址栏，点页头的标签切过去
  const label = { auth: "授权", mcp: "MCP", agents: "智能体" }[new URLSearchParams(route.split("?")[1]).get("tab")];
  const tabs = `[...document.querySelectorAll("button, [role=tab], a")].filter((b) => b.textContent.trim() === ${JSON.stringify(label)})`;
  await waitFor(send, `${tabs}.length > 0`, `${route} 标签`, 60_000);
  await evaluate(send, `(() => { ${tabs}[0].click(); return 1; })()`);
  return { send, close: () => cdp.send("Target.closeTarget", { targetId }) };
}

const overflow = `(() => { const c = document.querySelector(".content"); return c.scrollWidth - c.clientWidth; })()`;

async function run() {
  const harness = await startHarness();
  const profile = await mkdtemp(path.join(os.tmpdir(), "ivyea-cap-sources-"));
  const { cdp, chrome } = await WsCDP.launch(chromeArgs(profile));
  try {
    // 1. 授权页（桌面）
    let p = await open(cdp, "/capabilities?tab=auth", 1440, 900);
    await waitFor(p.send, `document.querySelectorAll(".capx-src-table tbody tr").length >= 7`, "授权页清单", 30_000);
    const rows = JSON.parse(await evaluate(p.send, `JSON.stringify([...document.querySelectorAll(".capx-src-table tbody tr")].map((tr) => tr.innerText.replace(/\\s+/g, " ")))`));
    assert.ok(rows.some((r) => r.includes("Helium 10") && r.includes("自己接的") && r.includes("可用")), "Helium 10 在授权页");
    assert.ok(rows.some((r) => r.includes("西柚")), "西柚在授权页");
    assert.ok(rows.some((r) => r.startsWith("SIF") && r.includes("未配置")), "没填 Key 的 SIF 写未配置");
    assert.ok(rows.some((r) => r.includes("卖家精灵") && r.includes("密钥不合法")), "出错的写出原因");
    // 包着表格的那层（横滑容器，或直接是卡片身体里的表格末行首格）要跟着卡片圆角，不然直角漏出来
    const radius = await evaluate(p.send, `(() => { const t = document.querySelector(".capx-src-table"); const w = t.parentElement.classList.contains("dsx-table-wrap") ? t.parentElement : t.querySelector("tbody tr:last-child td:first-child"); return [getComputedStyle(w).borderBottomLeftRadius, getComputedStyle(t.closest(".dsx-card")).borderBottomLeftRadius].join("|"); })()`);
    const [inner, card] = radius.split("|");
    assert.ok(parseFloat(inner) > 0 && parseFloat(inner) <= parseFloat(card), `表格底角 ${inner} 要跟着卡片圆角 ${card}`);
    await p.close();

    // 2. MCP 页（桌面）
    p = await open(cdp, "/capabilities?tab=mcp", 1440, 900);
    await waitFor(p.send, `[...document.querySelectorAll("h2")].some((h) => h.textContent.includes("数据源怎么到智能体手里")) && document.querySelectorAll(".capx-tcard").length >= 2`, "MCP 页数据源去向", 30_000);
    const routes = await evaluate(p.send, `[...document.querySelectorAll(".capx-tcard")].map((t) => t.innerText).join("\\n")`);
    assert.match(routes, /Helium 10[\s\S]*经 ivyea-ops 中转/, "Helium 10 经中转");
    assert.match(routes, /内置智能体/);
    assert.doesNotMatch(routes, /IVYEAAGENT|CLAUDE \//, "表头别用英文（会被转大写）");
    await p.close();

    // 3. 手机：不横向溢出；授权页叠成两行（表头藏起来）
    for (const tab of ["auth", "mcp", "agents"]) {
      p = await open(cdp, `/capabilities?tab=${tab}`, 390, 844);
      await waitFor(p.send, tab === "agents" ? `!!document.querySelector(".capx-section")` : `document.querySelectorAll(".capx-src-table tbody tr, .capx-tcard tbody tr").length > 3`, `${tab} 手机`, 30_000);
      await delay(800);
      assert.ok(await evaluate(p.send, overflow) <= 1, `${tab} 手机上横向溢出`);
      if (tab === "auth") {
        assert.equal(await evaluate(p.send, `getComputedStyle(document.querySelector(".capx-src-table thead")).display`), "none", "手机上授权页不用四列表头");
      }
      await p.close();
    }
    console.log("capabilities-sources OK");
  } finally {
    chrome.kill("SIGKILL");
    harness.kill("SIGTERM");
    await delay(300);
    await rm(profile, { recursive: true, force: true });
  }
}

run().catch((e) => { console.error(e); process.exit(1); });
