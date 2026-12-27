/**
 * 断链重接不能把正文摞两遍。
 *
 * 用户报的是"还是一个劲的重复输出，只有再刷新一下才正常显示"，截图里同一张表连着
 * 出现三份、一份比一份长。根因不在模型（那一轮存档里 assistant 的正文从头到尾只有
 * 一份），在这条路上：管子断了之后前端**不重发**、改接活轮日志（agent 的
 * live_turn.follow），而活轮日志是**从头回放**的 —— 它不知道客户端手上已经有多少字。
 * 接回来的这一格里还攒着断线前那半截，回放的完整正文直接摞在后面。断两次摞三份。
 * 刷新之所以"就正常了"：刷新走存档，存档里本来就只有一份。
 *
 * 跑：node e2e/live-reattach.mjs
 */
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtemp } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";

// turnStream 会在 requestAnimationFrame 里批量落字（一个字一次 setState 时长报告的
// markdown 每秒要重解析几十遍）。这里让它同步执行 —— 断言看的是最终落地的内容。
globalThis.window = {
  requestAnimationFrame: (cb) => { cb(); return 0; },
  cancelAnimationFrame: () => {},
};

const work = await mkdtemp(path.join(os.tmpdir(), "ivyea-reattach-"));
const outfile = path.join(work, "turnStream.mjs");
const build = spawnSync(
  "npx", ["esbuild", "src/lib/turnStream.ts", "--bundle", "--format=esm", `--outfile=${outfile}`],
  { cwd: path.resolve("."), encoding: "utf8" });
if (build.status !== 0) throw new Error(build.stderr || build.stdout || "bundle failed");
const { createTurnStream } = await import(pathToFileURL(outfile).href);

/** 一格轮次的最小状态机，形状照 Console 的 patchTurn。 */
function makeTurn() {
  const turn = { text: "", segments: [], steps: [], thoughts: [] };
  const stream = createTurnStream({
    patch: (p) => Object.assign(turn, typeof p === "function" ? p(turn) : p),
    notify: () => {}, setFileChanges: () => {}, setTodos: () => {}, setCtxUsage: () => {},
  });
  return { turn, stream };
}

const HEAD = "## 大厂具名薪资\n\n| 公司 | 月薪 |\n|---|---|\n| 字节 | 3.5–7 万 |";
const FULL = `${HEAD}\n| 阿里云 | 2–5 万 |\n| 腾讯云 | 3.5–6.5 万 |`;

// ── 断链前：已经流出半截正文 ──────────────────────────────────────────────
const { turn, stream } = makeTurn();
stream.handlers.onToken(HEAD);
assert.equal(turn.text, HEAD, "断线前手上有半截正文");

// ── 重新接进活轮日志：回放**从头再来一遍** ────────────────────────────────
stream.handlers.onLiveBegin({ running: true, seq: 12, dropped: 0 });
assert.equal(turn.text, "", "接进回放的第一件事是把旧的半截清掉");
assert.deepEqual(turn.segments, [], "分段同理 —— 回放会重新封一遍");

for (const chunk of [HEAD, "\n| 阿里云 | 2–5 万 |", "\n| 腾讯云 | 3.5–6.5 万 |"]) {
  stream.handlers.onToken(chunk);
}
stream.handlers.onFinal({ text: FULL });

assert.equal(turn.text, FULL, "回放完只有一份正文");
assert.equal(turn.text.split("| 字节 |").length - 1, 1, "那一行只出现一次（这条是回归用例）");
assert.equal(stream.text(), FULL, "内部缓冲也只有一份 —— 跟进建议、落盘都读它");

// ── 没断过的那条路一个字都不能变 ──────────────────────────────────────────
const plain = makeTurn();
plain.stream.handlers.onToken("正常的一轮");
plain.stream.handlers.onFinal({ text: "正常的一轮" });
assert.equal(plain.turn.text, "正常的一轮");

console.log("live-reattach: 全部通过");

// 1.17.1 对非异常文本可能仍发 ok。只用本轮的真实工具消息纠正，不解析模型正文。
for (const [name, content, expected] of [
  ["ivyea_ops_call_tool", '{"ok":false,"tool":"image_status","error":"timeout"}', "timeout"],
  ["ivyea_ops_call_tool", '{"ok":true,"tool":{},"state":"submitted"}', "submitted"],
  ["mcp_call_tool", '[工具返回错误]\n{"ok":false,"error":"not_found"}', "error"],
  ["mcp_call_tool", '[工具返回错误]\n{"ok":false,"error":"partial"}', "partial"],
  ["mcp_call_tool", '{"results":[]}', "ok"],
  ["Read", '{"ok":false}', "ok"],
]) {
  const run = makeTurn();
  const step = { name, id: "call1", seq: 1, phase: "tool", status: "running" };
  run.stream.handlers.onStep(step);
  run.stream.handlers.onStep({ ...step, status: "ok" });
  run.stream.handlers.onFinal({ text: "摘要", messages: [
    { role: "tool", content: "[工具返回错误]" }, { role: "user", content: "核对" }, { role: "tool", content },
  ] });
  assert.equal(run.turn.steps.length, 1);
  assert.equal(run.turn.steps[0].status, expected);
  assert.equal(run.turn.text, "摘要");
}

const reordered = makeTurn();
for (const id of ["a", "b"]) {
  reordered.stream.handlers.onStep({ name: "ivyea_ops_call_tool", id, status: "ok" });
}
reordered.stream.handlers.onFinal({ messages: [
  { role: "user" }, { role: "tool", tool_call_id: "b", content: '{"ok":false}' },
  { role: "tool", tool_call_id: "a", content: '{"ok":true}' },
] });
assert.deepEqual(reordered.turn.steps.map(s => s.status), ["ok", "error"]);

for (const content of ["未配置 MCP 服务器：mock", "MCP 错误（mock）：断线", "已拦截：只读", "mock.put 缺必填参数：id", "用户终止。"]) {
  const run = makeTurn();
  run.stream.handlers.onStep({ name: "mcp_call_tool", id: "1", status: "ok" });
  run.stream.handlers.onFinal({ messages: [{ role: "user" }, { role: "tool", content }] });
  assert.notEqual(run.turn.steps[0].status, "ok");
}
const restoreFile = path.join(work, "restore.mjs");
assert.equal(spawnSync("npx", ["esbuild", "src/lib/sessionRestore.ts", "--bundle", "--format=esm", "--outfile=" + restoreFile]).status, 0);
const { restoreSession } = await import(pathToFileURL(restoreFile).href);
for (const missing of [0, 1, 2]) {
  const messages = [0, 1].flatMap(i => [
    { role: "user", content: "question" + i }, { role: "assistant", tool_calls: [{ id: "x" }] },
    { role: "tool", tool_call_id: "x", content: JSON.stringify({ ok: !!i }) },
    ...(missing === i ? [] : [{ role: "assistant", content: "reply" }]),
  ]);
  const steps = [0, 1].map(seq => ({ id: "x", seq, name: "ivyea_ops_call_tool", status: "ok", args: { name: "op" + seq } }));
  const restored = restoreSession({ messages, steps }).turns.filter(r => r.role === "assistant");
  assert.deepEqual(restored.map(r => [r.steps[0].title, r.steps[0].status]), [["op0", "error"], ["op1", "ok"]]);
}
