import assert from "node:assert/strict";
import { createServer } from "node:http";
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { loadSettings, readSettingsFile, saveSettings } from "./config.mjs";
import { ChatCompletionsProvider } from "./runtime-provider.mjs";

const SCRIPT = fileURLToPath(import.meta.url);
const SECRET = "phase13-process-secret";
const KEY_ENV = "PHASE13_PROVIDER_KEY";

function redact(value) {
  return String(value || "").replaceAll(SECRET, "[redacted]");
}

function processExec() {
  return process.execPath;
}

function runChild(mode, dataDir, baseUrl = "") {
  return new Promise((resolve, reject) => {
    const child = spawn(processExec(), [SCRIPT, mode, dataDir, baseUrl], {
      cwd: process.cwd(),
      env: {
        ...process.env,
        IVYEA_OPS_DATA_DIR: dataDir,
        IVYEA_AGENT_EXTERNAL_ENABLED: "1",
        [KEY_ENV]: SECRET,
      },
      stdio: ["ignore", "pipe", "pipe"],
    });
    let stdout = "";
    let stderr = "";
    child.stdout.on("data", (chunk) => { stdout += chunk; });
    child.stderr.on("data", (chunk) => { stderr += chunk; });
    child.once("error", reject);
    child.once("exit", (code, signal) => {
      if (code !== 0) {
        reject(new Error(`${mode} child failed (${code ?? signal}): ${redact(stderr || stdout)}`));
        return;
      }
      assert.equal(redact(stdout).includes("[redacted]"), false, `${mode} child output leaked the provider key`);
      resolve({ stdout, stderr });
    });
  });
}

async function runChildMode(mode, dataDir, baseUrl) {
  if (mode === "seed") {
    saveSettings({
      ivyea_agent_provider: "openai-compatible",
      ivyea_agent_model: "process-probe-model",
      ivyea_agent_api_key: "",
      ivyea_agent_api_key_ref: `env:${KEY_ENV}`,
      ivyea_agent_base_url: baseUrl,
      ivyea_agent_headers: JSON.stringify({ "x-process-probe": "phase13" }),
      ivyea_agent_external_enabled: true,
      ivyea_agent_timeout_ms: 5_000,
      ivyea_agent_retry_max: 0,
      ivyea_agent_retry_base_ms: 0,
    }, { dataDir });
    const provider = new ChatCompletionsProvider({ dataDir, env: process.env });
    const health = provider.health();
    assert.equal(health.provider, "openai-compatible");
    assert.equal(health.model, "process-probe-model");
    assert.equal(health.available, true);
    assert.equal(health.key_source, "environment_reference");
    assert.deepEqual(health.header_names, ["x-process-probe"]);
    return;
  }

  const settings = loadSettings({ dataDir });
  assert.equal(settings.ivyea_agent_provider, "openai-compatible");
  assert.equal(settings.ivyea_agent_model, "process-probe-model");
  assert.equal(settings.ivyea_agent_api_key, "");
  assert.equal(settings.ivyea_agent_api_key_ref, `env:${KEY_ENV}`);
  const raw = JSON.stringify(readSettingsFile(dataDir));
  assert.equal(raw.includes(SECRET), false);
  assert.equal(raw.includes("Authorization"), false);

  const provider = new ChatCompletionsProvider({ dataDir, env: process.env });
  const health = provider.health();
  assert.equal(health.available, true);
  assert.equal(health.key_status, "configured");
  assert.equal(health.key_source, "environment_reference");
  assert.equal(JSON.stringify(health).includes(SECRET), false);
  assert.equal(JSON.stringify(health).includes("Authorization"), false);

  if (mode === "inspect") return;
  if (mode !== "transport") throw new Error("unknown phase13 probe mode");

  const completion = await provider.complete({ messages: [{ role: "user", content: "process probe" }] });
  assert.equal(completion.text, "process fixture answer");
  assert.deepEqual(completion.usage, { prompt_tokens: 2, completion_tokens: 2, total_tokens: 4 });
  assert.equal(completion.finish_reason, "stop");
}

async function runParent() {
  const root = await mkdtemp(join(tmpdir(), "ivyea-ops-phase13-probe-"));
  const dataDir = join(root, "data");
  let requestSeen = false;
  let server;
  try {
    server = createServer((request, response) => {
      const chunks = [];
      request.on("data", (chunk) => chunks.push(chunk));
      request.on("end", () => {
        requestSeen = true;
        assert.equal(request.method, "POST");
        assert.equal(request.url, "/v1/chat/completions");
        assert.equal(request.headers.authorization, `Bearer ${SECRET}`);
        assert.equal(request.headers["x-process-probe"], "phase13");
        const body = JSON.parse(Buffer.concat(chunks).toString("utf8"));
        assert.equal(body.model, "process-probe-model");
        assert.equal(body.stream, false);
        const payload = JSON.stringify({
          id: "phase13-process-completion",
          model: "process-probe-model",
          choices: [{ message: { role: "assistant", content: "process fixture answer" }, finish_reason: "stop" }],
          usage: { prompt_tokens: 2, completion_tokens: 2, total_tokens: 4 },
        });
        response.writeHead(200, { "content-type": "application/json", "content-length": Buffer.byteLength(payload) });
        response.end(payload);
      });
    });
    await new Promise((resolve, reject) => {
      server.once("error", reject);
      server.listen(0, "127.0.0.1", resolve);
    });
    const address = server.address();
    assert.ok(address && typeof address === "object");
    const baseUrl = `http://127.0.0.1:${address.port}/v1`;

    await runChild("seed", dataDir, baseUrl);
    await runChild("inspect", dataDir);
    await runChild("transport", dataDir);
    assert.equal(requestSeen, true);

    const raw = JSON.stringify(readSettingsFile(dataDir));
    assert.equal(raw.includes(SECRET), false);
    assert.equal(raw.includes("Bearer"), false);
    console.log("phase13-process-probe: ok");
  } finally {
    if (server?.listening) await new Promise((resolve) => server.close(resolve));
    await rm(root, { recursive: true, force: true });
  }
}

const mode = process.argv[2];
if (mode) await runChildMode(mode, process.argv[3], process.argv[4] || "");
else await runParent();
