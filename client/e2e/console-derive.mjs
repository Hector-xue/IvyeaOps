/**
 * 任务台纯计算 —— src/pages/workbench/console/derive.ts 的用例（不进浏览器）。
 * 跑：node e2e/console-derive.mjs
 */
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtemp, rm } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";

const work = await mkdtemp(path.join(os.tmpdir(), "ivyea-derive-"));
const outfile = path.join(work, "derive.mjs");
const build = spawnSync("npx", ["esbuild", "src/pages/workbench/console/derive.ts", "--bundle", "--format=esm",
                                `--outfile=${outfile}`], { cwd: path.resolve("."), encoding: "utf8" });
if (build.status !== 0) throw new Error(build.stderr || build.stdout || "bundle failed");
const D = await import(pathToFileURL(outfile).href);

const ai = (id, endedAt, extra = {}) => ({ id, role: "assistant", text: "a", endedAt, ...extra });
const user = (id, text) => ({ id, role: "user", text });
const file = (name, sec) => ({ name, last_seen: sec });

// ── 产物归属：第一个「结束不早于它」的回答（3 秒宽容），跑着的那轮接住最新的 ──
{
  const turns = [user("u1", "q1"), ai("a1", 10_000), user("u2", "q2"), ai("a2", undefined, { running: true })];
  const map = D.assignFilesToTurns(turns, [file("late", 30), file("early", 5), file("edge", 12)]);
  assert.deepEqual(map.get("a1").map((f) => f.name), ["early", "edge"]);   // 12s ≤ 10s+3s
  assert.deepEqual(map.get("a2").map((f) => f.name), ["late"]);
  assert.equal(D.assignFilesToTurns([user("u", "x")], [file("f", 1)]).size, 0);
}

// ── 重新生成：往回找最近的提问；找不到返回 null ──
{
  const turns = [user("u1", "first"), ai("a1", 1), ai("a2", 2), user("u2", "second"), ai("a3", 3)];
  assert.equal(D.previousQuestion(turns, 2), "first");
  assert.equal(D.previousQuestion(turns, 4), "second");
  assert.equal(D.previousQuestion([ai("a", 1)], 0), null);
}

// ── 跟进建议：去编号、长度 4~40、最多 3 条 ──
assert.deepEqual(D.parseFollowUpLines("1. 广告怎么调整呢\n- 太短\n• 库存还能撑多少天\n3、下个月备多少货合适\n第四条也很合适吧"),
                 ["广告怎么调整呢", "库存还能撑多少天", "下个月备多少货合适"]);
assert.deepEqual(D.parseFollowUpLines(""), []);

// ── 审批决定：只改那一张 ──
{
  const t = { id: "a", role: "assistant", text: "", approvals: [{ req: { request_id: "r1" } }, { req: { request_id: "r2" }, decision: "allow" }] };
  const out = D.withApprovalDecision(t, "r1", "deny");
  assert.deepEqual(out.approvals.map((a) => a.decision), ["deny", "allow"]);
  assert.equal(D.withApprovalDecision(t, "r2", undefined).approvals[1].decision, undefined);
}

// ── 回退确认：超过 5 个文件要写总数，没文件就不提 ──
{
  const many = Array.from({ length: 7 }, (_, i) => ({ path: `/w/dir/f${i}.txt` }));
  const msg = D.rewindConfirmMessage(many, [{ path: "C:\\w\\x.md" }]);
  assert.ok(msg.includes("f0.txt、f1.txt、f2.txt、f3.txt、f4.txt 等 7 个"), msg);
  assert.ok(msg.includes("不会动：x.md"), msg);
  const bare = D.rewindConfirmMessage([], []);
  assert.ok(!bare.includes("恢复到当时") && !bare.includes("不会动"));
}

// ── 追加指令：被这一轮读到的（按 agent 回的 id）不再补发 ──
{
  const queue = [{ id: "1", text: "a", state: "injected", agentId: "x" }, { id: "2", text: "b", state: "injected", agentId: "y" },
                 { id: "3", text: "c", state: "queued" }];
  const turns = [ai("a", 1, { injected: [{ id: "x", text: "a（脱敏后）" }] })];
  assert.deepEqual(D.leftoverFollowUps(queue, turns).map((q) => q.text), ["b", "c"]);
  let n = 0;
  const merged = D.mergeRestoredQueue([{ id: "k", text: "b", state: "queued" }],
                                      [{ text: "b" }, { text: "  " }, { text: "new" }, null, 3], () => `id${++n}`);
  assert.deepEqual(merged.map((q) => [q.id, q.text, q.state]), [["k", "b", "queued"], ["id1", "new", "queued"]]);
  assert.equal(D.mergeRestoredQueue([], "garbage", () => "z").length, 0);
}

// ── 统计条：有落盘累计时只叠加本页 live 的轮，没有时连恢复的轮一起算 ──
{
  const restored = ai("r", 1, { restored: true, steps: [{ phase: "tool", status: "ok" }] });
  const live = ai("l", 2, { steps: [{ phase: "tool", status: "ok" }] });
  const withServer = D.sessionStatsOf([restored, live], { turns: 5 });
  const without = D.sessionStatsOf([restored, live], null);
  assert.equal(without.turns, 2);
  assert.equal(withServer.turns, 6);
}

// 外部智能体会话：ext- 前缀
assert.equal(D.isExternalSession("ext-claude-abc"), true);
assert.equal(D.isExternalSession("20261209-xyz"), false);
assert.equal(D.isExternalSession(null), false);

await rm(work, { recursive: true, force: true });
console.log("console derive checks passed");

// ── 一问一答：一问对应多条 assistant 时只取最后一段非空正文；用时 / 步数 / 首字按问归拢 ──
{
  const step = (phase = "tool") => ({ phase });
  const turns = [
    { id: "x0", role: "assistant", text: "开场白" },                                  // 没有提问的不成一问
    { id: "u1", role: "user", text: "第一问", at: 1_000 },
    { id: "a1", role: "assistant", text: "我先查一下", restored: true, steps: [step(), step("plan")] },
    { id: "a2", role: "assistant", text: "最终答案一", restored: true, steps: [step()], endedAt: 61_000 },
    { id: "u2", role: "user", text: "第二问", at: 70_000 },
    { id: "a3", role: "assistant", text: "答二", elapsedMs: 9_000, steps: [step(), step("note")],
      metrics: { startedAt: 70_000, firstTokenAt: 72_500 } },
    { id: "a4", role: "assistant", text: "", failed: true },
  ];
  const r = D.roundsOf(turns);
  assert.equal(r.length, 2);
  assert.deepEqual([r[0].n, r[0].id, r[0].answer, r[0].steps, r[0].ms], [1, "u1", "最终答案一", 2, 60_000]);
  assert.equal(r[0].firstTokenMs, undefined);
  assert.deepEqual([r[1].answer, r[1].steps, r[1].ms, r[1].firstTokenMs, r[1].failed], ["答二", 1, 9_000, 2_500, true]);
  assert.deepEqual(D.roundsOf([]), []);
}
console.log("console-derive rounds ok");
