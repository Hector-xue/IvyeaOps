/**
 * 起验证台的 vite（harness/ 那套：真实 <App/> + 假 HTTP 层）。
 *
 * 从 session-url.mjs 里搬出来的 —— 第二条"跑真实页面"的用例（live-dock.mjs）要用
 * 同一套东西，各抄一份的下场是端口/等待逻辑改一处漏一处。
 */
import { spawn } from "node:child_process";
import path from "node:path";

/** 换端口：HARNESS_PORT=5299 node e2e/xxx.mjs（默认 5199 被别的目录的验证台占着时用）。 */
const PORT = Number(process.env.HARNESS_PORT || 5199);
export const ORIGIN = `http://127.0.0.1:${PORT}`;

const delay = (ms) => new Promise((r) => setTimeout(r, ms));

async function answering() {
  try {
    return (await fetch(ORIGIN + "/", { signal: AbortSignal.timeout(1500) })).ok;
  } catch {
    return false;
  }
}

export async function startHarness() {
  // 端口上已经有一个验证台 = 很可能是别的目录（主仓库 / 另一个 worktree）留下的。
  // 以前这里会直接拿它来用，测的是另一份代码，结果却一路绿灯 —— 宁可直接报错。
  if (await answering()) {
    throw new Error(`${ORIGIN} 上已经有一个服务在跑（多半是别的目录留下的验证台），测出来不是这份代码。`
      + "关掉它，或者换个端口：HARNESS_PORT=5299 node e2e/<用例>.mjs");
  }
  // 直接持有 Vite 的 PID，测试结束时关闭同一个进程，避免 npx 退出后残留子进程。
  const bundle = process.env.IVYEA_HARNESS_BUNDLE;
  const args = bundle ? ["preview", "--host", "127.0.0.1", "--outDir", path.resolve(bundle)] : [];
  const vite = spawn(process.execPath, [path.resolve("node_modules/vite/bin/vite.js"), ...args, "--config", "vite.harness.config.ts", "--port", String(PORT), "--strictPort"],
                     { cwd: path.resolve("."), stdio: ["ignore", "pipe", "pipe"] });
  let log = "";
  vite.stdout.on("data", (c) => { log += c.toString("utf8"); });
  vite.stderr.on("data", (c) => { log += c.toString("utf8"); });
  const deadline = Date.now() + 60_000;
  while (Date.now() < deadline) {
    try {
      const r = await fetch(ORIGIN + "/", { signal: AbortSignal.timeout(2000) });
      if (r.ok) return vite;
    } catch { /* 还没起来 */ }
    if (vite.exitCode !== null) throw new Error(`vite 退出了(${vite.exitCode})：${log.slice(-2000)}`);
    await delay(300);
  }
  throw new Error(`验证台 60s 内没起来：${log.slice(-2000)}`);
}
