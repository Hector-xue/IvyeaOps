import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createServer } from "./server.mjs";

const SCRIPT = fileURLToPath(import.meta.url);

async function runChild(dataDir) {
  const fixtureServer = createServer({
    auth: false,
    dataDir,
    businessFixtures: {
      "market.history": {
        scope: { owner: "anonymous", session_id: "*" },
        response: [{ id: "process-history", mode: "keyword", query: "probe", marketplace: "US", ts: 1, report: "fixture" }],
      },
      "amazon.listing.demo": {
        scope: { owner: "anonymous", session_id: "probe-session" },
        response: { title_score: 90, bullet_count: 5, suggestions: [] },
      },
    },
  });
  await new Promise((resolve, reject) => {
    fixtureServer.once("error", reject);
    fixtureServer.listen(0, "127.0.0.1", resolve);
  });
  const base = `http://127.0.0.1:${fixtureServer.address().port}`;
  try {
    const history = await fetch(`${base}/api/market/history`);
    assert.equal(history.status, 200);
    const rows = await history.json();
    assert.ok(Array.isArray(rows));
    assert.equal(rows[0].id, "process-history");
    assert.match(history.headers.get("x-ivyea-query-id"), /^[0-9a-f]{64}$/);
    assert.equal(history.headers.get("x-ivyea-runtime"), "node-native");

    const listing = await fetch(`${base}/api/amazon/listing/demo`, {
      headers: { "x-ivyea-session": "probe-session" },
    });
    assert.equal(listing.status, 200);
    assert.equal((await listing.json()).title_score, 90);

    const noFixtureServer = createServer({ auth: false, dataDir: join(dataDir, "no-fixture") });
    await new Promise((resolve, reject) => {
      noFixtureServer.once("error", reject);
      noFixtureServer.listen(0, "127.0.0.1", resolve);
    });
    try {
      const delegated = await fetch(`http://127.0.0.1:${noFixtureServer.address().port}/api/market/history`);
      assert.equal(delegated.status, 503);
      assert.equal((await delegated.json()).error, "sidecar_required");
    } finally {
      await new Promise((resolve) => noFixtureServer.close(resolve));
    }
    process.stdout.write(`phase21-process-probe child: ${dataDir} api fixture/sidecar boundaries passed\n`);
  } finally {
    await new Promise((resolve) => fixtureServer.close(resolve));
  }
}

function child(dataDir) {
  return new Promise((resolve, reject) => {
    const processChild = spawn(process.execPath, [SCRIPT, "child", dataDir], {
      cwd: process.cwd(),
      env: { ...process.env, IVYEA_OPS_DATA_DIR: dataDir, IVYEA_AGENT_EXTERNAL_ENABLED: "0", IVYEA_MCP_EXTERNAL_ENABLED: "0" },
      stdio: ["ignore", "pipe", "pipe"],
    });
    let stdout = "";
    let stderr = "";
    processChild.stdout.on("data", (chunk) => { stdout += chunk; });
    processChild.stderr.on("data", (chunk) => { stderr += chunk; });
    processChild.once("error", reject);
    processChild.once("exit", (code, signal) => {
      if (code !== 0) {
        reject(new Error(`phase21 child failed (${code ?? signal}): ${stderr || stdout}`));
        return;
      }
      resolve({ stdout, stderr });
    });
  });
}

async function main() {
  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-phase21-process-"));
  try {
    const first = await child(join(dataDir, "first"));
    assert.match(first.stdout, /api fixture\/sidecar boundaries passed/);
    const second = await child(join(dataDir, "second"));
    assert.match(second.stdout, /api fixture\/sidecar boundaries passed/);
    process.stdout.write("phase21-process-probe: passed; isolated children used offline fixture transport only\n");
  } finally {
    await rm(dataDir, { recursive: true, force: true });
  }
}

if ((process.argv[2] || "") === "child") await runChild(process.argv[3]);
else await main();
