import assert from "node:assert/strict";
import { DatabaseSync } from "node:sqlite";
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";
import { mkdtemp, rm, stat } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

import {
  KNOWLEDGE_SCHEMA_VERSION,
  KnowledgeStore,
} from "./knowledge-store.mjs";

const SCRIPT = fileURLToPath(import.meta.url);

function processExec() {
  return process.execPath;
}

function child(mode, dataDir, ...args) {
  return new Promise((resolve, reject) => {
    const childProcess = spawn(processExec(), [SCRIPT, mode, dataDir, ...args], {
      cwd: process.cwd(),
      env: { ...process.env, IVYEA_OPS_DATA_DIR: dataDir, IVYEA_AGENT_EXTERNAL_ENABLED: "0" },
      stdio: ["ignore", "pipe", "pipe"],
    });
    let stdout = "";
    let stderr = "";
    childProcess.stdout.on("data", (chunk) => { stdout += chunk; });
    childProcess.stderr.on("data", (chunk) => { stderr += chunk; });
    childProcess.once("error", reject);
    childProcess.once("exit", (code, signal) => {
      if (code !== 0) {
        reject(new Error(`${mode} child failed (${code ?? signal}): ${stderr || stdout}`));
        return;
      }
      resolve({ stdout, stderr });
    });
  });
}

function seed(dataDir) {
  const store = new KnowledgeStore({ dataDir });
  store.upsertKnowledge({
    id: "process-card",
    title: "Process fixture card",
    body: "cross process lexical fixture",
    source_type: "fixture",
    source_url: "https://fixture.invalid/process",
    tags: ["process", "fixture"],
  });
  store.writeMemory("owner-a", {
    operation: "add",
    name: "session-a-memory",
    category: "probe",
    content: "owner a session a private memory",
    keywords: "process isolation",
  }, { sessionId: "session-a" });
  store.writeMemory("owner-a", {
    operation: "add",
    name: "session-b-memory",
    category: "probe",
    content: "owner a session b private memory",
  }, { sessionId: "session-b" });
  store.close();
  process.stdout.write("knowledge-process-probe seed: passed\n");
}

function write(dataDir, id, sessionId) {
  const store = new KnowledgeStore({ dataDir });
  store.upsertKnowledge({
    id,
    title: `Concurrent ${id}`,
    body: `concurrent write ${id}`,
    source_type: "fixture",
  });
  store.writeMemory("owner-a", {
    operation: "add",
    name: id,
    category: "concurrent",
    content: `concurrent memory ${id}`,
  }, { sessionId });
  store.close();
  process.stdout.write(`knowledge-process-probe write ${id}: passed\n`);
}

async function read(dataDir) {
  const store = new KnowledgeStore({ dataDir });
  assert.equal(store.getKnowledge("process-card")?.title, "Process fixture card");
  assert.equal(store.listKnowledge().filter((entry) => entry.id.startsWith("parallel-")).length, 2);

  const sessionA = store.listMemory("owner-a", { sessionId: "session-a" });
  const sessionANames = new Set(sessionA.map((entry) => entry.name));
  assert.equal(sessionANames.has("session-a-memory"), true);
  assert.equal(sessionANames.has("session-b-memory"), false);
  assert.equal(sessionANames.has("parallel-a"), true);
  assert.equal(sessionANames.has("parallel-b"), true);
  assert.equal(store.listMemory("owner-b", { sessionId: "session-a" }).length, 0);
  assert.equal(store.listMemory("owner-a", { sessionId: "foreign-session" }).some((entry) => entry.name === "session-a-memory"), false);
  assert.equal(store.searchMemory("private memory", { owner: "owner-a", sessionId: "session-a" }).some((row) => row.title === "session-a-memory"), true);
  assert.equal(store.searchMemory("private memory", { owner: "owner-b", sessionId: "session-a" }).length, 0);

  const dbPath = join(dataDir, "ivyea_knowledge.sqlite3");
  assert.equal((await stat(dbPath)).mode & 0o777, 0o600);
  store.close();
  process.stdout.write("knowledge-process-probe read: passed\n");
}

function corruptionCheck(dataDir) {
  const store = new KnowledgeStore({ dataDir });
  assert.throws(() => store.status(), (error) => error?.code === "knowledge_store_corrupt");
  store.close();
  process.stdout.write("knowledge-process-probe corruption: passed\n");
}

function futureSchemaCheck(dataDir) {
  const store = new KnowledgeStore({ dataDir });
  assert.throws(() => store.status(), (error) => error?.code === "knowledge_store_schema_unsupported");
  store.close();
  process.stdout.write("knowledge-process-probe future-schema: passed\n");
}

async function main() {
  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-knowledge-process-probe-"));
  const newerDir = await mkdtemp(join(tmpdir(), "ivyea-ops-knowledge-schema-probe-"));
  try {
    await child("seed", dataDir);
    await Promise.all([
      child("write", dataDir, "parallel-a", "session-a"),
      child("write", dataDir, "parallel-b", "session-a"),
    ]);
    await child("read", dataDir);

    const corruptDb = new DatabaseSync(join(dataDir, "ivyea_knowledge.sqlite3"));
    corruptDb.prepare("UPDATE knowledge_entries SET tags_json=? WHERE id=?").run("{broken-json", "process-card");
    corruptDb.close();
    await child("corruption", dataDir);

    const newer = new KnowledgeStore({ dataDir: newerDir });
    newer.status();
    newer.close();
    const newerDb = new DatabaseSync(join(newerDir, "ivyea_knowledge.sqlite3"));
    newerDb.exec(`PRAGMA user_version = ${KNOWLEDGE_SCHEMA_VERSION + 1}`);
    newerDb.close();
    await child("future-schema", newerDir);

    process.stdout.write("knowledge-process-probe: passed\n");
  } finally {
    await rm(dataDir, { recursive: true, force: true });
    await rm(newerDir, { recursive: true, force: true });
  }
}

const mode = process.argv[2] || "";
if (mode === "seed") seed(process.argv[3]);
else if (mode === "write") write(process.argv[3], process.argv[4], process.argv[5]);
else if (mode === "read") await read(process.argv[3]);
else if (mode === "corruption") corruptionCheck(process.argv[3]);
else if (mode === "future-schema") futureSchemaCheck(process.argv[3]);
else await main();
