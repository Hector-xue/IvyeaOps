/**
 * 报告页历史记录的纯计算 —— src/lib/reportHistory.ts 的用例（不进浏览器）。
 * 跑：node e2e/report-history-lib.mjs
 */
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtemp, rm } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";

const work = await mkdtemp(path.join(os.tmpdir(), "ivyea-rh-lib-"));
const outfile = path.join(work, "rh.mjs");
const build = spawnSync("npx", ["esbuild", "src/lib/reportHistory.ts", "--bundle", "--format=esm", `--outfile=${outfile}`],
                        { cwd: path.resolve("."), encoding: "utf8" });
if (build.status !== 0) throw new Error(build.stderr || build.stdout || "bundle failed");
const L = await import(pathToFileURL(outfile).href);

try {
  // 2026-12-15 15:30 本地时间
  const now = new Date(2026, 11, 15, 15, 30).getTime();
  const at = (d, h = 10, m = 0) => new Date(2026, 11, 15 - d, h, m).getTime();
  const row = (key, ts, extra = {}) => ({ key, mode: "keyword", title: key, site: "US", facts: [], ts, onOpen() {}, ...extra });

  // 按天分组：组的顺序固定，组内保持传进来的顺序，空组不出
  const rows = [row("a", at(0, 15)), row("b", at(0, 9)), row("c", at(1)), row("d", at(3)), row("e", at(20)), row("f", at(400))];
  const g = L.groupRows(rows, now);
  assert.deepEqual(g.map((x) => [x.label, x.rows.map((r) => r.key).join("")]),
    [["今天", "ab"], ["昨天", "c"], ["近 7 天", "d"], ["近 30 天", "e"], ["更早", "f"]]);
  assert.deepEqual(L.groupRows([row("x", at(3))], now).map((x) => x.label), ["近 7 天"]);

  // 筛选：标题 / 站点 / 状态 / 次要信息都能搜，不分大小写；词 / ASIN
  const mixed = [row("Yoga Mat", at(0), { facts: ["数据：西柚"] }), row("B07H9PZGSP", at(0), { mode: "asin", site: "DE", status: { label: "在涨", tone: "good" } })];
  assert.deepEqual(L.filterRows(mixed, "yoga", "all").map((r) => r.key), ["Yoga Mat"]);
  assert.deepEqual(L.filterRows(mixed, "西柚", "all").map((r) => r.key), ["Yoga Mat"]);
  assert.deepEqual(L.filterRows(mixed, "de", "all").map((r) => r.key), ["B07H9PZGSP"]);
  assert.deepEqual(L.filterRows(mixed, "在涨", "all").map((r) => r.key), ["B07H9PZGSP"]);
  assert.deepEqual(L.filterRows(mixed, "  ", "asin").map((r) => r.key), ["B07H9PZGSP"]);
  assert.deepEqual(L.filterRows(mixed, "yoga", "asin"), []);

  // 时间：一小时内相对，今天/昨天钟点，再早日期，跨年带年
  assert.equal(L.timeLabel(now - 20_000, now), "刚刚");
  assert.equal(L.timeLabel(now - 4 * 60_000, now), "4 分钟前");
  assert.equal(L.timeLabel(at(0, 9, 5), now), "09:05");
  assert.equal(L.timeLabel(at(1, 22, 0), now), "22:00");
  assert.equal(L.timeLabel(at(1, 22, 0), now, false), "昨天 22:00");     // 内嵌格子不分组，要自己说是昨天
  assert.equal(L.timeLabel(at(0, 9, 5), now, false), "09:05");
  assert.equal(L.timeLabel(at(7), now), "12/8");
  assert.equal(L.timeLabel(new Date(2025, 6, 29).getTime(), now), "2025/7/29");

  // 任务状态：生成中 / 失败 / 停止；完成看结论，结论色调不认识的当普通
  assert.deepEqual(L.jobStatus("running"), { label: "生成中", tone: "live" });
  assert.deepEqual(L.jobStatus("queued"), { label: "生成中", tone: "live" });
  assert.deepEqual(L.jobStatus("failed"), { label: "失败", tone: "bad" });
  assert.deepEqual(L.jobStatus("cancelled"), { label: "已停止", tone: "muted" });
  assert.deepEqual(L.jobStatus("done", null), { label: "已完成", tone: "plain" });
  assert.deepEqual(L.jobStatus("done", { label: "在涨", tone: "good" }), { label: "在涨", tone: "good" });
  assert.deepEqual(L.jobStatus("done", { label: "进入难度高", tone: "brand" }), { label: "进入难度高", tone: "plain" });
  console.log("report-history-lib ok");
} finally {
  await rm(work, { recursive: true, force: true });
}
