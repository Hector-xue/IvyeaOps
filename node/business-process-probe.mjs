import assert from "node:assert/strict";
import { DatabaseSync } from "node:sqlite";
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";
import { mkdtemp, rm, stat, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

import {
  BUSINESS_DB_FILENAME,
  BUSINESS_SCHEMA_VERSION,
  BusinessStore,
  tokenHash,
} from "./business-store.mjs";

const SCRIPT = fileURLToPath(import.meta.url);
const PAIRING_ID = "business-probe-pairing";
const TOKEN = "business-probe-token";

function child(mode, dataDir) {
  return new Promise((resolve, reject) => {
    const processChild = spawn(process.execPath, [SCRIPT, mode, dataDir], {
      cwd: process.cwd(),
      env: { ...process.env, IVYEA_OPS_DATA_DIR: dataDir },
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

function resultFixture() {
  return {
    mode: "keyword",
    query: "business probe",
    marketplace: "US",
    source: "upload",
    page: { title: "Probe export", url: "" },
    rows: [{ asin: "B000PROBE1", title: "Probe row" }],
    text: "",
  };
}

function seed(dataDir) {
  const store = new BusinessStore({ dataDir });
  const pairing = store.createPairing({
    pairingId: PAIRING_ID,
    pairingCode: "PROBE1",
    token: TOKEN,
    owner: "owner-a",
    ownerEmail: "owner-a@example.test",
    sessionId: "session-a",
    mode: "keyword",
    query: "business probe",
    marketplace: "US",
    deviceLabel: "process probe",
    expiresAt: Date.now() + 60_000,
  });
  assert.equal(pairing.pairing_token, TOKEN);
  const imported = store.storePairImport({
    pairingId: PAIRING_ID,
    owner: "owner-a",
    ownerEmail: "owner-a@example.test",
    sessionId: "session-a",
    result: resultFixture(),
  });
  assert.match(imported.import_id, /^[0-9a-f-]{36}$/);
  store.saveListingQuery({
    owner: "owner-a",
    sessionId: "session-a",
    kind: "product_search",
    request: { store_id: 123, skus: ["SKU-PROBE"] },
    payload: { attributes: { opaque_title: "Probe title" } },
    provenance: { source: "product/search", fixture: true },
  });
  store.close();
  process.stdout.write("business-process-probe seed: passed\n");
}

function duplicate(dataDir) {
  const store = new BusinessStore({ dataDir });
  assert.throws(() => store.pairingForToken(TOKEN), (error) => error?.code === "pairing_used");
  assert.throws(() => store.storePairImport({
    pairingId: PAIRING_ID,
    owner: "owner-a",
    ownerEmail: "owner-a@example.test",
    sessionId: "session-a",
    result: resultFixture(),
  }), (error) => error?.code === "pairing_used");
  store.close();
  process.stdout.write("business-process-probe duplicate: passed\n");
}

async function read(dataDir) {
  const store = new BusinessStore({ dataDir });
  const ownImports = store.listImports({ owner: "owner-a", sessionId: "session-a" });
  assert.equal(ownImports.length, 1);
  assert.equal(ownImports[0].text, "");
  assert.equal(ownImports[0].rows[0].title, "Probe row");
  assert.equal(store.listImports({ owner: "owner-a", sessionId: "session-b" }).length, 0);
  assert.equal(store.listImports({ owner: "owner-b", sessionId: "session-a" }).length, 0);
  const dbPath = join(dataDir, BUSINESS_DB_FILENAME);
  assert.equal((await stat(dbPath)).mode & 0o777, 0o600);
  const raw = new DatabaseSync(dbPath);
  const queryRow = raw.prepare("SELECT id FROM listing_queries WHERE owner=? AND session_id=? LIMIT 1").get("owner-a", "session-a");
  assert.match(queryRow.id, /^[0-9a-f-]{36}$/);
  assert.ok(store.getListingQuery({ owner: "owner-a", sessionId: "session-a", queryId: queryRow.id }));
  assert.equal(store.getListingQuery({ owner: "owner-a", sessionId: "session-b", queryId: queryRow.id }), null);
  assert.equal(store.getListingQuery({ owner: "owner-b", sessionId: "session-a", queryId: queryRow.id }), null);
  const pairingRow = raw.prepare("SELECT token_hash FROM sellersprite_pairings WHERE id=?").get(PAIRING_ID);
  assert.equal(pairingRow.token_hash, tokenHash(TOKEN));
  assert.notEqual(pairingRow.token_hash, TOKEN);
  assert.equal(raw.prepare("SELECT name FROM pragma_table_info('sellersprite_pairings') WHERE name='pairing_token'").get(), undefined);
  raw.close();
  store.close();
  process.stdout.write("business-process-probe read: passed\n");
}

function corruptJson(dataDir) {
  const database = new DatabaseSync(join(dataDir, BUSINESS_DB_FILENAME));
  database.prepare("UPDATE sellersprite_imports SET rows_json=? WHERE id=(SELECT id FROM sellersprite_imports LIMIT 1)").run("{broken-json");
  database.close();
  const store = new BusinessStore({ dataDir });
  assert.throws(() => store.listImports({ owner: "owner-a", sessionId: "session-a" }), (error) => error?.code === "business_store_corrupt");
  store.close();
  process.stdout.write("business-process-probe corrupt-json: passed\n");
}

async function integrity(dataDir) {
  const store = new BusinessStore({ dataDir });
  store.status();
  store.close();
  const databasePath = join(dataDir, BUSINESS_DB_FILENAME);
  await writeFile(databasePath, Buffer.from("not a sqlite database", "utf8"));
  const reopened = new BusinessStore({ dataDir });
  assert.throws(() => reopened.status(), (error) => error?.code === "business_store_corrupt");
  reopened.close();
  process.stdout.write("business-process-probe integrity: passed\n");
}

function futureSchema(dataDir) {
  const reopened = new BusinessStore({ dataDir });
  assert.throws(() => reopened.status(), (error) => error?.code === "business_store_schema_unsupported");
  reopened.close();
  process.stdout.write("business-process-probe future-schema: passed\n");
}

async function main() {
  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-business-process-probe-"));
  const corruptDir = await mkdtemp(join(tmpdir(), "ivyea-ops-business-corrupt-probe-"));
  const integrityDir = await mkdtemp(join(tmpdir(), "ivyea-ops-business-integrity-probe-"));
  const futureDir = await mkdtemp(join(tmpdir(), "ivyea-ops-business-schema-probe-"));
  try {
    await child("seed", dataDir);
    await child("duplicate", dataDir);
    await child("read", dataDir);
    const corruptStore = new BusinessStore({ dataDir: corruptDir });
    corruptStore.createPairing({ pairingId: "corrupt-pairing", pairingCode: "CORRUPT", token: "corrupt-token", owner: "owner-a", mode: "keyword", query: "corrupt", marketplace: "US", expiresAt: Date.now() + 60_000 });
    corruptStore.storeImport({ owner: "owner-a", sessionId: "session-a", result: resultFixture() });
    corruptStore.close();
    await child("corrupt-json", corruptDir);
    const integrityStore = new BusinessStore({ dataDir: integrityDir });
    integrityStore.status();
    integrityStore.close();
    await child("integrity", integrityDir);
    const future = new BusinessStore({ dataDir: futureDir });
    future.status();
    future.close();
    const futureDatabase = new DatabaseSync(join(futureDir, BUSINESS_DB_FILENAME));
    futureDatabase.exec(`PRAGMA user_version = ${BUSINESS_SCHEMA_VERSION + 1}`);
    futureDatabase.close();
    await child("future-schema", futureDir);
    process.stdout.write("business-process-probe: passed\n");
  } finally {
    await rm(dataDir, { recursive: true, force: true });
    await rm(corruptDir, { recursive: true, force: true });
    await rm(integrityDir, { recursive: true, force: true });
    await rm(futureDir, { recursive: true, force: true });
  }
}

const mode = process.argv[2] || "";
if (mode === "seed") seed(process.argv[3]);
else if (mode === "duplicate") duplicate(process.argv[3]);
else if (mode === "read") await read(process.argv[3]);
else if (mode === "corrupt-json") corruptJson(process.argv[3]);
else if (mode === "integrity") await integrity(process.argv[3]);
else if (mode === "future-schema") futureSchema(process.argv[3]);
else await main();
