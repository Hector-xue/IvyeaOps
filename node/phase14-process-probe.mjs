import assert from "node:assert/strict";
import { DatabaseSync } from "node:sqlite";
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";
import { mkdtemp, rm, stat } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { KNOWLEDGE_SCHEMA_VERSION, KnowledgeStore } from "./knowledge-store.mjs";
import { NativeKnowledgeService } from "./knowledge-native.mjs";

const SCRIPT = fileURLToPath(import.meta.url);

function child(mode, dataDir, ...args) {
  return new Promise((resolve, reject) => {
    const processChild = spawn(process.execPath, [SCRIPT, mode, dataDir, ...args], {
      cwd: process.cwd(),
      env: { ...process.env, IVYEA_OPS_DATA_DIR: dataDir, IVYEA_AGENT_EXTERNAL_ENABLED: "0" },
      stdio: ["ignore", "pipe", "pipe"],
    });
    let stdout = "";
    let stderr = "";
    processChild.stdout.on("data", (chunk) => { stdout += chunk; });
    processChild.stderr.on("data", (chunk) => { stderr += chunk; });
    processChild.once("error", reject);
    processChild.once("exit", (code, signal) => {
      if (code !== 0) {
        reject(new Error(`${mode} child failed (${code ?? signal}): ${stderr || stdout}`));
        return;
      }
      resolve({ stdout, stderr });
    });
  });
}

function openNative(dataDir) {
  const store = new KnowledgeStore({ dataDir });
  return { store, native: new NativeKnowledgeService({ dataDir, store }) };
}

function seed(dataDir) {
  const { store, native } = openNative(dataDir);
  native.ingest({
    id: "phase14-alice",
    filename: "alice.md",
    path: "phase14/alice.md",
    content: "Phase fourteen alpha policy token=phase14-secret",
    owner: "alice",
    tenantId: "tenant-a",
    sessionId: "session-a",
    confirm: true,
  });
  native.ingest({
    id: "phase14-bob",
    filename: "bob.md",
    path: "phase14/bob.md",
    content: "Phase fourteen beta policy",
    owner: "bob",
    tenantId: "tenant-a",
    sessionId: "session-b",
    confirm: true,
  });
  native.memoryWrite({
    owner: "alice",
    tenantId: "tenant-a",
    sessionId: "session-a",
    input: { operation: "add", name: "probe-memory", category: "facts", kind: "fact", content: "token=phase14-memory-secret" },
  });
  native.memoryWrite({
    owner: "alice",
    tenantId: "tenant-a",
    sessionId: "session-a",
    input: { operation: "add", name: "future-memory", category: "facts", content: "future probe", valid_from: new Date(Date.now() + 60_000).toISOString() },
  });
  assert.equal(native.status().index.documents, 2);
  store.close();
  process.stdout.write("phase14-process-probe seed: passed\n");
}

function write(dataDir, id) {
  const { store, native } = openNative(dataDir);
  const result = native.ingest({
    id: `phase14-${id}`,
    filename: `${id}.md`,
    path: `phase14/${id}.md`,
    content: `Phase fourteen concurrent ${id}`,
    owner: "alice",
    tenantId: "tenant-a",
    sessionId: "session-a",
    confirm: true,
    idempotencyKey: `phase14-${id}`,
  });
  assert.equal(result.applied, true);
  store.close();
  process.stdout.write(`phase14-process-probe write ${id}: passed\n`);
}

async function read(dataDir) {
  const { store, native } = openNative(dataDir);
  const alice = native.search("phase fourteen alpha", { owner: "alice", tenantId: "tenant-a", sessionId: "session-a" });
  assert.equal(alice.length, 1);
  assert.equal(native.search("phase fourteen beta", { owner: "alice", tenantId: "tenant-a" }).length, 0);
  assert.equal(native.search("phase fourteen alpha", { owner: "alice", tenantId: "other" }).length, 0);
  assert.equal(native.search("phase fourteen parallel-a", { owner: "alice", tenantId: "tenant-a" }).length, 1);
  assert.equal(native.search("phase fourteen parallel-b", { owner: "alice", tenantId: "tenant-a" }).length, 1);
  assert.equal(native.status().index.documents, 4);
  const episodes = native.memoryEpisodes({ owner: "alice", tenantId: "tenant-a", sessionId: "session-a" });
  assert.ok(episodes.length >= 2);
  assert.doesNotMatch(JSON.stringify(episodes), /phase14-(?:memory|secret)/);
  assert.ok(native.memoryPrune({ owner: "alice", tenantId: "tenant-a", sessionId: "session-a", dryRun: true }).candidates.some((row) => row.name === "future-memory"));
  const dbPath = join(dataDir, "ivyea_knowledge.sqlite3");
  assert.equal((await stat(dbPath)).mode & 0o777, 0o600);
  store.close();
  process.stdout.write("phase14-process-probe read: passed\n");
}

function corruption(dataDir) {
  assert.throws(() => new KnowledgeStore({ dataDir }).status(), (error) => error?.code === "knowledge_store_corrupt");
  process.stdout.write("phase14-process-probe corruption: passed\n");
}

function futureSchema(dataDir) {
  assert.throws(() => new KnowledgeStore({ dataDir }).status(), (error) => error?.code === "knowledge_store_schema_unsupported");
  process.stdout.write("phase14-process-probe future-schema: passed\n");
}

async function main() {
  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-phase14-process-probe-"));
  const corruptDir = await mkdtemp(join(tmpdir(), "ivyea-ops-phase14-corrupt-probe-"));
  const futureDir = await mkdtemp(join(tmpdir(), "ivyea-ops-phase14-schema-probe-"));
  try {
    await child("seed", dataDir);
    await Promise.all([child("write", dataDir, "parallel-a"), child("write", dataDir, "parallel-b")]);
    await child("read", dataDir);

    const corrupt = openNative(corruptDir);
    corrupt.native.ingest({ id: "corrupt-card", filename: "corrupt.md", path: "corrupt.md", content: "corrupt fixture", owner: "alice", tenantId: "tenant-a", confirm: true });
    corrupt.store.close();
    const corruptDb = new DatabaseSync(join(corruptDir, "ivyea_knowledge.sqlite3"));
    corruptDb.prepare("UPDATE knowledge_entries SET tags_json=? WHERE id=?").run("{broken-json", "corrupt-card");
    corruptDb.close();
    await child("corruption", corruptDir);

    const newer = new KnowledgeStore({ dataDir: futureDir });
    newer.status();
    newer.close();
    const newerDb = new DatabaseSync(join(futureDir, "ivyea_knowledge.sqlite3"));
    newerDb.exec(`PRAGMA user_version = ${KNOWLEDGE_SCHEMA_VERSION + 1}`);
    newerDb.close();
    await child("future-schema", futureDir);

    process.stdout.write("phase14-process-probe: passed\n");
  } finally {
    await rm(dataDir, { recursive: true, force: true });
    await rm(corruptDir, { recursive: true, force: true });
    await rm(futureDir, { recursive: true, force: true });
  }
}

const mode = process.argv[2] || "";
if (mode === "seed") seed(process.argv[3]);
else if (mode === "write") write(process.argv[3], process.argv[4]);
else if (mode === "read") await read(process.argv[3]);
else if (mode === "corruption") corruption(process.argv[3]);
else if (mode === "future-schema") futureSchema(process.argv[3]);
else await main();
