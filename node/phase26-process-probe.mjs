import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { DatabaseSync } from "node:sqlite";
import { spawn } from "node:child_process";
import { mkdtemp, rm, symlink, unlink, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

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
    headers: { ...(options.body === undefined ? {} : { "content-type": "application/json" }), ...(options.headers || {}) },
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
  });
  const raw = await response.text();
  let body = null;
  try { body = raw ? JSON.parse(raw) : null; } catch { body = raw; }
  return { response, raw, body };
}

async function waitForJob(base, id, headers, expected = ["succeeded", "failed", "delegated", "cancelled", "timed_out"]) {
  let latest;
  for (let index = 0; index < 180; index += 1) {
    latest = await json(base, `/v1/media/process/jobs/${encodeURIComponent(id)}`, { headers });
    if (expected.includes(latest.body?.run?.status)) return latest.body.run;
    await new Promise((resolve) => setTimeout(resolve, 20));
  }
  throw new Error(`media job did not reach terminal state: ${JSON.stringify(latest?.body)}`);
}

async function waitForResult(base, id, headers) {
  let latest;
  for (let index = 0; index < 180; index += 1) {
    latest = await json(base, `/v1/results/${encodeURIComponent(id)}`, { headers });
    if (["succeeded", "failed", "cancelled", "timed_out"].includes(latest.body?.result?.status)) return latest.body.result;
    await new Promise((resolve) => setTimeout(resolve, 20));
  }
  throw new Error(`result archive did not reach terminal state: ${JSON.stringify(latest?.body)}`);
}

async function child(dataDir) {
  const headers = { "content-type": "application/json", "x-ivyea-session": "phase26-process" };
  const server = createServer({ auth: false, dataDir, resultFixtures: {}, runtimeEnv });
  const base = await listen(server);
  let fileId;
  let mediaJobId;
  let resultId;
  try {
    const health = await json(base, "/v1/health");
    assert.equal(health.response.status, 200);
    const capabilities = await json(base, "/v1/media/capabilities");
    assert.equal(capabilities.response.status, 200);
    assert.equal(capabilities.body.external_network, false);
    assert.equal(capabilities.body.child_process, false);
    const bootstrap = await json(base, "/v1/system/bootstrap");
    assert.equal(bootstrap.body.complete, false);
    assert.equal(bootstrap.body.not_complete, true);
    assert.equal(bootstrap.body.safety.sellersprite_browser_enabled, false);
    assert.equal(bootstrap.body.safety.listing_publish_execution_enabled, false);
    assert.equal(bootstrap.body.capabilities.console_files_owner_session_scope, true);
    const manifest = await json(base, "/v1/manifest");
    assert.equal(manifest.body.complete, false);
    assert.ok(manifest.body.routes.native.some((route) => route.includes("agent/files")));

    const uploaded = await json(base, "/v1/console/files", {
      method: "POST", headers,
      body: { filename: "durable-console.txt", content: "durable console\nAuthorization: Bearer no-leak", session_id: "phase26-process" },
    });
    assert.equal(uploaded.response.status, 201);
    fileId = uploaded.body.file.id;
    assert.equal(uploaded.body.file.source, "node_upload");
    const listed = await json(base, "/v1/console/sessions/phase26-process/files", { headers });
    assert.equal(listed.response.status, 200);
    assert.equal(listed.body.files.length, 1);
    assert.equal(listed.body.files[0].id, fileId);
    assert.equal(listed.body.files[0].path, "session://phase26-process/durable-console.txt");
    const text = await json(base, `/v1/agent/files/${fileId}/text`, { headers });
    assert.equal(text.response.status, 200);
    assert.equal(text.body.text.includes("no-leak"), false);
    assert.equal(text.body.text.includes("durable console\n"), true);
    const raw = await json(base, `/v1/console/files/${fileId}/metadata`, { headers });
    assert.equal(raw.response.status, 200);
    assert.equal(raw.body.file.exists, true);
    const range = await fetch(`${base}/v1/console/files/${fileId}/raw`, { headers: { ...headers, range: "bytes=0-6" } });
    assert.equal(range.status, 206);
    assert.equal(await range.text(), "durable");

    const imported = await json(base, "/v1/files/import", {
      method: "POST", headers,
      body: { fixture: "sample.md", session_id: "phase26-process", idempotency_key: "phase26-import" },
    });
    assert.equal(imported.response.status, 201);
    const importText = await json(base, `/v1/console/files/${imported.body.file.id}/text`, { headers });
    assert.equal(importText.response.status, 200);
    assert.match(importText.body.text, /IvyeaOps fixture/);
    const alias = await json(base, "/v1/chat/sessions/phase26-process/files", { headers });
    assert.equal(alias.response.status, 200);
    assert.equal(alias.body.files.length, 2);

    const traversal = await json(base, "/v1/console/files/import", {
      method: "POST", headers,
      body: { filename: "escape.txt", content: "x", path: "/etc/passwd" },
    });
    assert.equal(traversal.response.status, 422);
    assert.equal(traversal.body.error, "opaque_file_id_required");

    const ownerHash = createHash("sha256").update("anonymous").digest("hex").slice(0, 32);
    const storagePath = join(dataDir, "ivyea-compat-files", ownerHash, `${fileId}.bin`);
    const outside = join(dataDir, "outside.txt");
    await writeFile(outside, "must not be read");
    const db = new DatabaseSync(join(dataDir, "ivyea_compat.sqlite3"));
    db.prepare("UPDATE compat_files SET owner=? WHERE id=?").run("foreign-owner", fileId);
    db.close();
    const foreign = await json(base, `/v1/console/files/${fileId}/metadata`, { headers });
    assert.equal(foreign.response.status, 404);
    const restoreDb = new DatabaseSync(join(dataDir, "ivyea_compat.sqlite3"));
    restoreDb.prepare("UPDATE compat_files SET owner=? WHERE id=?").run("anonymous", fileId);
    restoreDb.close();
    await unlink(storagePath);
    await symlink(outside, storagePath);
    const escaped = await json(base, `/v1/console/files/${fileId}/raw`, { headers });
    assert.equal(escaped.response.status, 409);
    assert.equal(escaped.body.error, "symlink_not_allowed");
    await unlink(storagePath);
    await writeFile(storagePath, "durable console\nAuthorization: Bearer no-leak", { mode: 0o600 });

    const delegated = await json(base, "/v1/console/files", {
      method: "POST", headers,
      body: { filename: "archive.pdf", content_base64: Buffer.from("%PDF-1.7\n").toString("base64") },
    });
    assert.equal(delegated.response.status, 201);
    const delegatedText = await json(base, `/v1/console/files/${delegated.body.file.id}/text`, { headers });
    assert.equal(delegatedText.response.status, 501);
    assert.equal(delegatedText.body.error, "sidecar_required");

    const mediaUpload = await json(base, "/v1/media/files", {
      method: "POST", headers,
      body: { filename: "phase26-job.txt", content: "durable job fixture" },
    });
    assert.equal(mediaUpload.response.status, 201);
    const created = await json(base, `/v1/media/files/${mediaUpload.body.file.id}/process`, {
      method: "POST", headers, body: { session_id: "phase26-process", idempotency_key: "phase26-media-job" },
    });
    assert.equal(created.response.status, 202);
    mediaJobId = created.body.run.id;
    const run = await waitForJob(base, mediaJobId, headers, ["succeeded"]);
    resultId = run.result.result_id;
    assert.match(resultId, /^[0-9a-f]{24}$/);
    await waitForResult(base, resultId, headers);
    const events = await fetch(`${base}/v1/media/process/jobs/${mediaJobId}/events?from=0`, { headers });
    assert.equal(events.status, 200);
    assert.match(await events.text(), /event: final/);
    await new Promise((resolve) => server.close(resolve));

    const restarted = createServer({ auth: false, dataDir, resultFixtures: {}, runtimeEnv });
    const restartedBase = await listen(restarted);
    try {
      const persisted = await json(restartedBase, `/v1/console/files/${fileId}/metadata`, { headers });
      assert.equal(persisted.response.status, 200);
      assert.equal(persisted.body.file.id, fileId);
      const persistedText = await json(restartedBase, `/v1/console/files/${fileId}/text`, { headers });
      assert.equal(persistedText.response.status, 200);
      assert.equal(persistedText.body.text.includes("no-leak"), false);
      const persistedJob = await json(restartedBase, `/v1/media/process/jobs/${mediaJobId}`, { headers });
      assert.equal(persistedJob.response.status, 200);
      assert.equal(persistedJob.body.run.status, "succeeded");
      const persistedResult = await json(restartedBase, `/v1/results/${resultId}`, { headers });
      assert.equal(persistedResult.response.status, 200);
      assert.equal(persistedResult.body.result.status, "succeeded");
      const deleted = await json(restartedBase, `/v1/console/files/${fileId}`, { method: "DELETE", headers });
      assert.equal(deleted.response.status, 200);
      const missing = await json(restartedBase, `/v1/console/files/${fileId}`, { headers });
      assert.equal(missing.response.status, 404);
    } finally {
      if (restarted.listening) await new Promise((resolve) => restarted.close(resolve));
    }
    process.stdout.write(`phase26-process-probe child: opaque file lifecycle, restart, delegation and job replay passed (${dataDir})\n`);
  } finally {
    if (server.listening) await new Promise((resolve) => server.close(resolve));
  }
}

function runChild(dataDir) {
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, [SCRIPT, "child", dataDir], {
      cwd: process.cwd(),
      env: { ...process.env, ...runtimeEnv },
      stdio: ["ignore", "pipe", "pipe"],
    });
    let stdout = "";
    let stderr = "";
    child.stdout.on("data", (chunk) => { stdout += chunk; });
    child.stderr.on("data", (chunk) => { stderr += chunk; });
    child.once("error", reject);
    child.once("exit", (code, signal) => {
      if (code !== 0) reject(new Error(`phase26 child failed (${code ?? signal}): ${stderr || stdout}`));
      else resolve({ stdout, stderr });
    });
  });
}

async function main() {
  const root = await mkdtemp(join(tmpdir(), "ivyea-ops-phase26-process-"));
  try {
    const result = await runChild(join(root, "child"));
    process.stdout.write(result.stdout);
    if (result.stderr) process.stderr.write(result.stderr);
  } finally {
    await rm(root, { recursive: true, force: true });
  }
}

if (process.argv[2] === "child") await child(process.argv[3]);
else await main();
