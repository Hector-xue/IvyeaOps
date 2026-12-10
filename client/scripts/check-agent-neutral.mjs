#!/usr/bin/env node
/**
 * 门禁：工作台代码不许按「是哪一家智能体」分叉（2026-12-09 解耦复查，ADR-0064）。
 *
 * 全局智能体是可插拔的：后端每家一个适配器，总览接口给出每家的 capabilities（能力旗子）。
 * 界面只该问能力（`r.capabilities.builtin_shared`、`model_override` …），不该写
 * `r.id === "ivyea"` —— 以前设置页就是这么写的，换一家自带共享层的智能体就显示错。
 * 后端同一条规则在 server/tests/test_architecture.py。
 *
 * 豁免：
 * - `src/agents/`（CloudCLI / claudecodeui 移植子树：按 provider 分派到各家会话格式，另一套体系）
 * - ALLOW 里列的文件，各有理由
 *
 * 同时守 Console.tsx 的体量：它是任务台的组装根，逻辑放进 console/ 下的 hook 和组件。
 */
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, relative, sep } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("../src", import.meta.url));
const SKIP_DIRS = new Set(["agents", "node_modules", "dist"]);
const ALLOW = new Map([
  ["api/globalAgent.ts", "显示名兜底表（没拉过总览时用）"],
  ["pages/workbench/LingXingConfig.tsx", "把老配置里的执行器名 ivyea-agent 规整成 id，不是分叉"],
  ["pages/Setup.tsx", "安装向导按组件名给安装提示（组件清单，不是全局智能体）"],
]);
const NAMES = "ivyea|ivyea-agent|claude|codex|hermes|antigravity|agy";
const PATTERN = new RegExp(`(===|!==)\\s*["'](${NAMES})["']|["'](${NAMES})["']\\s*(===|!==)`);
const CONSOLE = "pages/workbench/Console.tsx";
const CONSOLE_MAX_LINES = 400;

/** @param {string} dir @param {string[]} out */
function walk(dir, out = []) {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) {
      if (!SKIP_DIRS.has(name)) walk(p, out);
    } else if (/\.(ts|tsx)$/.test(name)) {
      out.push(p);
    }
  }
  return out;
}

const bad = [];
let files = 0;
for (const file of walk(ROOT)) {
  const rel = relative(ROOT, file).split(sep).join("/");
  files++;
  if (ALLOW.has(rel)) continue;
  readFileSync(file, "utf8").split("\n").forEach((line, i) => {
    const code = line.replace(/\/\/.*$/, "");
    if (PATTERN.test(code)) bad.push(`${rel}:${i + 1}: ${line.trim()}`);
  });
}

const consoleLines = readFileSync(join(ROOT, CONSOLE), "utf8").split("\n").length;
const problems = [];
if (bad.length) {
  problems.push("按智能体名字分叉了 —— 改成问能力（AgentRow.capabilities），差异写进后端适配器：\n  " + bad.join("\n  "));
}
if (consoleLines > CONSOLE_MAX_LINES) {
  problems.push(`${CONSOLE} 有 ${consoleLines} 行（上限 ${CONSOLE_MAX_LINES}）：它是组装根，逻辑放进 pages/workbench/console/ 下的 hook / 组件`);
}
if (files < 50) problems.push(`只扫到 ${files} 个文件，路径不对？`);
if (problems.length) {
  console.error(problems.join("\n\n"));
  process.exit(1);
}
console.log(`check-agent-neutral: ${files} 个文件，没有按智能体名字分叉；Console.tsx ${consoleLines} 行`);
