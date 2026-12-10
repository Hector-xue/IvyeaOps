/**
 * 所有导航页的页头标题不许被祖先容器裁掉（电脑 + 手机），在真实 <App/> 里逐页量。
 *
 * 2026-12-10 两次栽在这里：
 *   · 图片翻译页外框 overflow-x:hidden → 变成滚动容器，吸顶页头（负外边距贴顶）的上半截被裁；
 *   · 手机上带标签的页头改成 position:relative 却留着吸顶用的 top:-16px，整块再往上挪，标题被裁。
 *
 * 跑：HARNESS_PORT=5298 node e2e/header-clip.mjs
 */
import assert from "node:assert/strict";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import os from "node:os";
import path from "node:path";

import { WsCDP, chromeArgs, delay, evaluate, waitFor } from "./cdp.mjs";
import { ORIGIN, startHarness } from "./harnessServer.mjs";

const NAV = await readFile(new URL("../src/lib/navRegistry.ts", import.meta.url), "utf8");
const ROUTES = [...new Set([...NAV.matchAll(/to: "(\/[^"]*)"/g)].map((m) => m[1]))];
// 整页工具，没有标准页头
const NO_HEADER = new Set(["/console", "/terminal", "/agents"]);

async function run() {
  const harness = await startHarness();
  const profile = await mkdtemp(path.join(os.tmpdir(), "ivyea-header-clip-"));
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
    const bad = [];
    let checked = 0;
    for (const [w, h, mobile] of [[1440, 900, false], [390, 844, true]]) {
      await send("Emulation.setDeviceMetricsOverride", { width: w, height: h, deviceScaleFactor: 1, mobile });
      for (const r of ROUTES.filter((x) => !NO_HEADER.has(x.split("?")[0]))) {
        // 开发服务器偶尔取不到模块（Failed to fetch dynamically imported module），页面白屏：重开一次，
        // 两次都没有页头才算失败。生产是构建好的文件 + lazyRetry，不受这个影响
        let ok = false;
        for (let attempt = 0; attempt < 2 && !ok; attempt++) {
          await send("Page.navigate", { url: `${ORIGIN}/?t=zhumo-light&r=${encodeURIComponent(r)}` });
          ok = await waitFor(send, `!!document.querySelector(".content .dsx-title")`, `${w}px ${r} 的页头`, 60_000)
            .then(() => true, () => false);
        }
        assert.ok(ok, `${w}px ${r} 两次都没等到页头：` + errors.slice(-2).join(" | ").slice(0, 600));
        await delay(800);
        const clips = await evaluate(send, `(() => {
          const t = document.querySelector(".content .dsx-title").getBoundingClientRect();
          const out = [];
          for (let el = document.querySelector(".content .dsx-title").parentElement; el && el !== document.body; el = el.parentElement) {
            const cs = getComputedStyle(el);
            if (cs.overflowY === "visible" && cs.overflowX !== "hidden") continue;
            const r = el.getBoundingClientRect();
            if (t.top < r.top - 0.5) out.push(String(el.className).slice(0, 40) + "：标题顶 " + Math.round(t.top) + " < 容器顶 " + Math.round(r.top));
          }
          return out;
        })()`);
        checked++;
        if (clips.length) bad.push(`${w}px ${r} → ${clips.join("；")}`);
      }
    }
    assert.ok(checked >= 20, `只量了 ${checked} 页，导航表没读对`);
    assert.deepEqual(bad, [], "页头标题被裁：\n" + bad.join("\n"));
    console.log(`header-clip: ok（${checked} 页次）`);
  } finally {
    chrome.kill("SIGKILL");
    harness.kill("SIGTERM");
    await rm(profile, { recursive: true, force: true }).catch(() => undefined);
  }
}

run().catch((e) => { console.error(e); process.exit(1); });
