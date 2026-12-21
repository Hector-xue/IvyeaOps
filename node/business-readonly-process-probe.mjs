import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

import {
  BusinessReadonlyAdapter,
  FixtureReadonlyTransport,
  businessReadonlyRoute,
  normalizeBusinessReadonlyRequest,
} from "./business-readonly.mjs";

const SCRIPT = fileURLToPath(import.meta.url);

function fixtureResponse() {
  return {
    asin: "B000FIXT01",
    valid: true,
    marketplace_hint: "US",
    note: "isolated fixture",
  };
}

function fixtureTransport() {
  return new FixtureReadonlyTransport({
    fixtures: {
      "asin.inspect": {
        scope: { owner: "owner-a", session_id: "session-a" },
        response: fixtureResponse(),
      },
    },
  });
}

function request() {
  const route = businessReadonlyRoute("/v1/amazon/asin/inspect");
  return {
    route,
    request: normalizeBusinessReadonlyRequest(route, {
      url: new URL("/v1/amazon/asin/inspect", "http://probe.local"),
      body: { asin: "B000FIXT01" },
    }),
  };
}

async function runProbe(dataDir) {
  const transport = fixtureTransport();
  assert.equal(transport.fixture, true);
  const adapter = new BusinessReadonlyAdapter({
    transport,
    rateLimit: { max: 1, windowMs: 60_000 },
  });
  const { route, request: normalized } = request();
  const ownContext = { owner: "owner-a", sessionId: "session-a", admin: false };
  const first = await adapter.read({ route, request: normalized, context: ownContext });
  assert.equal(first.status, 200);
  assert.equal(first.body.asin, "B000FIXT01");
  assert.equal(first.body.surface, "read");
  assert.match(first.body.query_id, /^[0-9a-f]{64}$/);
  assert.equal(first.body.provenance.fixture, true);
  assert.equal(first.body.provenance.scope.owner, "owner-a");
  assert.equal(first.body.provenance.scope.session_id, "session-a");

  const limited = await adapter.read({ route, request: normalized, context: ownContext });
  assert.equal(limited.status, 429);
  assert.equal(limited.body.error, "upstream_rate_limited");
  assert.equal(limited.body.query_id, "");

  const foreign = await new BusinessReadonlyAdapter({ transport: fixtureTransport() }).read({
    route,
    request: normalized,
    context: { owner: "owner-a", sessionId: "session-b", admin: false },
  });
  assert.equal(foreign.status, 503);
  assert.equal(foreign.body.error, "sidecar_required");
  assert.equal(foreign.body.provenance.fixture, false);

  const missingRoute = businessReadonlyRoute("/v1/amazon/asin/inspect");
  const missing = await new BusinessReadonlyAdapter({ transport: new FixtureReadonlyTransport({}) }).read({
    route: missingRoute,
    request: normalizeBusinessReadonlyRequest(missingRoute, {
      url: new URL("/v1/amazon/asin/inspect", "http://probe.local"),
      body: { asin: "B000FIXT02" },
    }),
    context: { owner: "owner-a", sessionId: "session-a", admin: false },
  });
  assert.equal(missing.status, 503);
  assert.equal(missing.body.data_gap.code, "sidecar_required");

  await writeFile(join(dataDir, "readonly-probe.marker"), JSON.stringify({ query_id: first.body.query_id, external: false }));
  process.stdout.write(`business-readonly-process-probe child: ${dataDir} fixture-only scoped/rate checks passed\n`);
}

function child(mode, dataDir) {
  return new Promise((resolve, reject) => {
    const processChild = spawn(process.execPath, [SCRIPT, mode, dataDir], {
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

async function main() {
  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-business-readonly-process-probe-"));
  try {
    const first = await child("probe", dataDir);
    assert.match(first.stdout, /fixture-only scoped\/rate checks passed/);
    const second = await child("probe", dataDir);
    assert.match(second.stdout, /fixture-only scoped\/rate checks passed/);
    process.stdout.write("business-readonly-process-probe: passed; isolated children used fixture transport only\n");
  } finally {
    await rm(dataDir, { recursive: true, force: true });
  }
}

if ((process.argv[2] || "") === "probe") await runProbe(process.argv[3]);
else await main();
