import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createServer } from "./server.mjs";

const SCRIPT = fileURLToPath(import.meta.url);

function fixtureConfig() {
  return {
    configured: true,
    jobs: {
      probe: {
        label: "Process probe",
        group: "deep",
        steps: [{ key: "fixture", title: "Fixture" }],
        result: {
          doc: { title: "Process fixture", sections: [{ title: "Probe", blocks: [{ t: "note", text: "offline" }] }] },
          spent: 1,
        },
      },
    },
  };
}

async function listen(server) {
  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", resolve);
  });
  return `http://127.0.0.1:${server.address().port}`;
}

async function json(base, path, options = {}) {
  const response = await fetch(`${base}${path}`, {
    method: options.method || (options.body === undefined ? "GET" : "POST"),
    headers: { ...(options.body === undefined ? {} : { "content-type": "application/json" }), ...(options.headers || {}) },
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
  });
  const raw = await response.text();
  return { response, raw, body: raw ? JSON.parse(raw) : null };
}

async function runChild(dataDir) {
  const server = createServer({
    auth: false,
    dataDir,
    insightFixtures: fixtureConfig(),
  });
  const base = await listen(server);
  let id;
  try {
    const created = await json(base, "/api/insight/jobs", { method: "POST", body: { kind: "probe", params: {} } });
    assert.equal(created.response.status, 200);
    id = created.body.id;
    let detail;
    for (let index = 0; index < 80; index += 1) {
      detail = await json(base, `/api/insight/jobs/${id}`);
      if (detail.body.status === "done") break;
      await new Promise((resolve) => setTimeout(resolve, 25));
    }
    assert.equal(detail.body.status, "done");
    assert.equal(detail.body.result.provenance.fixture, true);
    assert.equal(detail.body.result.data_gap.code, "fixture_only");
    await new Promise((resolve) => server.close(resolve));

    const restarted = createServer({ auth: false, dataDir, insightFixtures: fixtureConfig() });
    const restartedBase = await listen(restarted);
    try {
      const recovered = await json(restartedBase, `/api/insight/jobs/${id}`);
      assert.equal(recovered.response.status, 200);
      assert.equal(recovered.body.status, "done");
      const replay = await fetch(`${restartedBase}/api/insight/jobs/${id}/events?from=0`);
      assert.equal(replay.status, 200);
      const eventText = await replay.text();
      assert.match(eventText, /event: queued/);
      assert.match(eventText, /event: final/);
      assert.equal(replay.headers.get("x-ivyea-runtime"), "node-native");
    } finally {
      await new Promise((resolve) => restarted.close(resolve));
    }

    const noFixture = createServer({ auth: false, dataDir: join(dataDir, "no-fixture") });
    const noFixtureBase = await listen(noFixture);
    try {
      const delegated = await json(noFixtureBase, "/api/insight/jobs", { method: "POST", body: { kind: "probe", params: {} } });
      assert.equal(delegated.response.status, 503);
      assert.equal(delegated.body.error, "sidecar_required");
    } finally {
      await new Promise((resolve) => noFixture.close(resolve));
    }
    process.stdout.write(`phase22-process-probe child: ${dataDir} durable insight replay and sidecar boundary passed\n`);
  } finally {
    if (server.listening) await new Promise((resolve) => server.close(resolve));
  }
}

function child(dataDir) {
  return new Promise((resolve, reject) => {
    const processChild = spawn(process.execPath, [SCRIPT, "child", dataDir], {
      cwd: process.cwd(),
      env: { ...process.env, IVYEA_AGENT_EXTERNAL_ENABLED: "0", IVYEA_MCP_EXTERNAL_ENABLED: "0" },
      stdio: ["ignore", "pipe", "pipe"],
    });
    let stdout = "";
    let stderr = "";
    processChild.stdout.on("data", (chunk) => { stdout += chunk; });
    processChild.stderr.on("data", (chunk) => { stderr += chunk; });
    processChild.once("error", reject);
    processChild.once("exit", (code, signal) => {
      if (code !== 0) {
        reject(new Error(`phase22 child failed (${code ?? signal}): ${stderr || stdout}`));
        return;
      }
      resolve({ stdout, stderr });
    });
  });
}

async function main() {
  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-phase22-process-"));
  try {
    const first = await child(join(dataDir, "first"));
    assert.match(first.stdout, /durable insight replay and sidecar boundary passed/);
    const second = await child(join(dataDir, "second"));
    assert.match(second.stdout, /durable insight replay and sidecar boundary passed/);
    process.stdout.write("phase22-process-probe: passed; isolated children used offline insight fixtures only\n");
  } finally {
    await rm(dataDir, { recursive: true, force: true });
  }
}

if ((process.argv[2] || "") === "child") await runChild(process.argv[3]);
else await main();
