import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";
import { mkdir, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { FixtureProvider } from "./runtime-provider.mjs";
import { createServer } from "./server.mjs";

const SCRIPT = fileURLToPath(import.meta.url);
const runtimeEnv = {
  IVYEA_AGENT_EXTERNAL_ENABLED: "0",
  IVYEA_MCP_EXTERNAL_ENABLED: "0",
  SELLERSPRITE_BROWSER_ENABLED: "false",
  LISTING_PUBLISH_EXECUTION_ENABLED: "false",
};

function listen(server) {
  return new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => resolve(`http://127.0.0.1:${server.address().port}`));
  });
}

async function json(base, path, options = {}) {
  const response = await fetch(`${base}${path}`, {
    method: options.method || (options.body === undefined ? "GET" : "POST"),
    headers: options.body === undefined ? {} : { "content-type": "application/json" },
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
  });
  const raw = await response.text();
  let body = null;
  try { body = raw ? JSON.parse(raw) : null; } catch { body = raw; }
  return { response, body, raw };
}

async function close(server) {
  if (server?.listening) await new Promise((resolve) => server.close(resolve));
}

async function child(mode, dataDir) {
  await mkdir(dataDir, { recursive: true });
  const provider = new FixtureProvider({
    dataDir,
    env: runtimeEnv,
    settings: { ivyea_agent_provider: "fixture", ivyea_agent_model: "fixture-chat" },
  });
  const server = createServer({ auth: false, dataDir, provider, runtimeEnv });
  const base = await listen(server);
  try {
    const health = await json(base, "/v1/health");
    assert.equal(health.response.status, 200);
    assert.equal(health.body.provider.provider, "fixture");
    assert.equal(health.body.provider.external_enabled, false);
    assert.equal(health.body.capabilities.external_mcp, false);
    assert.equal(health.body.compatibility.complete, false);
    assert.equal(health.body.boundaries.listing_sellersprite.sellersprite_browser_enabled, false);
    assert.equal(health.body.boundaries.listing_sellersprite.listing_publish_execution_enabled, false);

    const bootstrap = await json(base, "/v1/system/bootstrap");
    assert.equal(bootstrap.body.complete, false);
    assert.equal(bootstrap.body.runtime_compatibility.provider_boundary.network, false);
    const manifest = await json(base, "/v1/manifest");
    assert.equal(manifest.body.complete, false);
    assert.ok(manifest.body.routes.runtime_native.includes("/v1/chat/stream"));
    assert.ok(manifest.body.routes.sidecar_required.some((route) => route.includes("auth")));

    if (mode === "run") {
      const chat = await json(base, "/v1/chat", { body: { message: "process fixture chat" } });
      assert.equal(chat.response.status, 200);
      assert.match(chat.body.text, /^fixture:/);
      const stream = await json(base, "/v1/chat/stream", { body: { message: "process fixture stream" } });
      assert.equal(stream.response.status, 200);
      assert.match(stream.raw, /event: start/);
      assert.match(stream.raw, /event: final/);
      const sessionId = stream.raw.match(/"session_id":"([A-Za-z0-9_-]+)"/)?.[1];
      assert.ok(sessionId);
      const session = await json(base, `/v1/chat/sessions/${sessionId}`);
      assert.deepEqual(session.body.session.messages.map((message) => message.role), ["user", "assistant"]);
      await writeFile(join(dataDir, "phase28-process-marker.json"), JSON.stringify({ session_id: sessionId }));

      const skills = await json(base, "/v1/skills");
      assert.equal(skills.response.status, 200);
      assert.equal(skills.body.source, "node_fixture");
      assert.equal((await json(base, "/v1/files")).response.status, 200);
      assert.equal((await json(base, "/v1/retrieval/status")).response.status, 200);
      assert.equal((await json(base, "/v1/knowledge/search?q=fixture")).response.status, 200);
      assert.equal((await json(base, "/v1/memory/list")).response.status, 200);
      const serviceStart = await json(base, "/v1/system/service/start", { body: {} });
      assert.equal(serviceStart.response.status, 501);
      assert.equal(serviceStart.body.executed, false);
      const blocked = await json(base, "/v1/orders/process-order/cancel", { body: {} });
      assert.equal(blocked.response.status, 501);
      assert.equal(blocked.body.runtime, "node-native");
      process.stdout.write(`${JSON.stringify({ mode, session_id: sessionId, task_id: session.body.tasks.at(-1)?.id || "" })}\n`);
      return;
    }

    if (mode === "replay") {
      const marker = JSON.parse(await readFile(join(dataDir, "phase28-process-marker.json"), "utf8"));
      const session = await json(base, `/v1/chat/sessions/${marker.session_id}`);
      assert.equal(session.response.status, 200);
      assert.deepEqual(session.body.session.messages.map((message) => message.role), ["user", "assistant"]);
      const replay = await fetch(`${base}/v1/chat/sessions/${marker.session_id}/live?from=0`);
      const replayBody = await replay.text();
      assert.equal(replay.status, 200);
      assert.match(replayBody, /event: start/);
      assert.match(replayBody, /event: final/);
      assert.match(replayBody, /event: live_end/);
      process.stdout.write(`${JSON.stringify({ mode, session_id: marker.session_id, replayed: true })}\n`);
      return;
    }

    if (mode === "isolated") {
      const sessions = await json(base, "/v1/chat/sessions");
      assert.equal(sessions.response.status, 200);
      assert.deepEqual(sessions.body.sessions, []);
      process.stdout.write(`${JSON.stringify({ mode, sessions: 0, isolated: true })}\n`);
      return;
    }
    throw new Error(`unknown process probe mode: ${mode}`);
  } finally {
    await close(server);
  }
}

function runChild(mode, dataDir) {
  return new Promise((resolve, reject) => {
    const processChild = spawn(process.execPath, [SCRIPT, mode, dataDir], {
      cwd: process.cwd(),
      env: { ...process.env, ...runtimeEnv },
      stdio: ["ignore", "pipe", "pipe"],
    });
    let stdout = "";
    let stderr = "";
    processChild.stdout.on("data", (chunk) => { stdout += chunk; });
    processChild.stderr.on("data", (chunk) => { stderr += chunk; });
    processChild.once("error", reject);
    processChild.once("exit", (code, signal) => {
      if (code !== 0) reject(new Error(`phase28 child failed (${code ?? signal}): ${stderr || stdout}`));
      else resolve({ stdout, stderr });
    });
  });
}

async function main() {
  const root = await mkdtemp(join(tmpdir(), "ivyea-ops-phase28-process-"));
  const shared = join(root, "shared");
  const isolated = join(root, "isolated");
  try {
    const first = await runChild("run", shared);
    assert.match(first.stdout, /"mode":"run"/);
    const replay = await runChild("replay", shared);
    assert.match(replay.stdout, /"replayed":true/);
    const independent = await runChild("isolated", isolated);
    assert.match(independent.stdout, /"isolated":true/);
    process.stdout.write("phase28-process-probe: passed; fixture lifecycle replayed across a fresh process and isolated dataDir remained empty\n");
  } finally {
    await rm(root, { recursive: true, force: true });
  }
}

if (process.argv[2] === "run" || process.argv[2] === "replay" || process.argv[2] === "isolated") {
  await child(process.argv[2], process.argv[3]);
} else {
  await main();
}
