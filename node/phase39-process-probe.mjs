import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

import { AuthError } from "./auth.mjs";
import { createServer } from "./server.mjs";
import { FixtureProvider } from "./runtime-provider.mjs";

const SCRIPT = fileURLToPath(import.meta.url);
const runtimeEnv = {
  IVYEA_AGENT_EXTERNAL_ENABLED: "0",
  IVYEA_MCP_EXTERNAL_ENABLED: "0",
  IVYEA_BACKGROUND_JOBS_EXTERNAL_ENABLED: "0",
  SELLERSPRITE_BROWSER_ENABLED: "false",
  LISTING_PUBLISH_EXECUTION_ENABLED: "false",
  lingxing_operate_enabled: "false",
};

function fixtureAuth() {
  return {
    handle() { return false; },
    principal(request) {
      const user = String(request.headers["x-phase39-user"] || "");
      if (!user) throw new AuthError(401, "not authenticated");
      return {
        id: user,
        email: `${user}@example.test`,
        role: "user",
        tenant_id: String(request.headers["x-phase39-tenant"] || "tenant-a"),
        permissions: [],
      };
    },
    ensureOrigin() {},
    close() {},
  };
}

function fixtureProvider(dataDir) {
  return new FixtureProvider({
    dataDir,
    env: runtimeEnv,
    settings: { ivyea_agent_provider: "fixture", ivyea_agent_model: "fixture-chat" },
  });
}

function listen(server) {
  return new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => resolve(`http://127.0.0.1:${server.address().port}`));
  });
}

async function close(server) {
  if (server?.listening) await new Promise((resolve) => server.close(resolve));
}

function headers(options = {}) {
  return {
    "x-phase39-user": options.user === undefined ? "alice" : options.user,
    "x-phase39-tenant": options.tenant || "tenant-a",
    ...(options.headers || {}),
  };
}

async function json(base, path, options = {}) {
  const init = {
    method: options.method || (options.body === undefined ? "GET" : "POST"),
    headers: headers(options),
  };
  if (options.body !== undefined) {
    init.headers["content-type"] = "application/json";
    init.body = JSON.stringify(options.body);
  }
  const response = await fetch(`${base}${path}`, init);
  const raw = await response.text();
  let body = null;
  try { body = raw ? JSON.parse(raw) : null; } catch { body = raw; }
  return { response, raw, body };
}

async function bytes(base, path, options = {}) {
  const response = await fetch(`${base}${path}`, { method: "GET", headers: headers(options) });
  return { response, body: Buffer.from(await response.arrayBuffer()) };
}

async function upload(base, filename, content, options = {}) {
  const body = {
    filename,
    session_id: options.session || "phase39-session-a",
    ...(options.mimeType ? { mime_type: options.mimeType } : {}),
  };
  if (Buffer.isBuffer(content)) body.content_base64 = content.toString("base64");
  else body.content = String(content);
  const result = await json(base, "/v1/console/files", {
    method: "POST",
    user: options.user,
    tenant: options.tenant,
    headers: { "x-ivyea-session": options.session || "phase39-session-a" },
    body,
  });
  assert.equal(result.response.status, 201, JSON.stringify(result.body));
  return result.body.file;
}

function pngFixture() {
  const bytes = Buffer.alloc(24);
  Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]).copy(bytes, 0);
  bytes.writeUInt32BE(3, 16);
  bytes.writeUInt32BE(4, 20);
  return bytes;
}

function names(result) {
  return result.body.files.map((row) => row.name).sort();
}

async function child(dataDir, mode) {
  const networkCalls = [];
  const server = createServer({
    auth: fixtureAuth(),
    dataDir,
    provider: fixtureProvider(dataDir),
    runtimeEnv,
    fetchImpl: async () => {
      networkCalls.push("network");
      throw new Error("network forbidden");
    },
  });
  const base = await listen(server);
  try {
    let seeded = {};
    if (mode === "seed") {
      seeded.alice = await upload(
        base,
        "alice-report.txt",
        "Authorization: Bearer phase39-process-secret\npassword=phase39-password\ntoken: phase39-token\nvisible line\n",
        { session: "phase39-session-a" },
      );
      seeded.aliceOther = await upload(base, "alice-other.md", "alice session b\n", { session: "phase39-session-b" });
      seeded.bob = await upload(base, "bob-only.md", "bob session b\n", { user: "bob", session: "phase39-session-b" });
      seeded.tenantB = await upload(base, "tenant-b.md", "other tenant\n", { tenant: "tenant-b", session: "phase39-session-a" });
      seeded.image = await upload(base, "preview.png", pngFixture(), { session: "phase39-session-a", mimeType: "image/png" });
      seeded.pdf = await upload(base, "report.pdf", Buffer.from("%PDF-1.7\nphase39 process fixture\n"), {
        session: "phase39-session-a",
        mimeType: "application/pdf",
      });
    }

    const ownList = await json(base, "/api/ivyea-agent/console/sessions/phase39-session-a/files?limit=20&offset=0", {
      user: "alice",
      tenant: "tenant-a",
      headers: { "x-ivyea-session": "phase39-session-b" },
    });
    const samePathDifferentHeader = await json(base, "/api/ivyea-agent/console/sessions/phase39-session-a/files", {
      user: "alice",
      tenant: "tenant-a",
      headers: { "x-ivyea-session": "unrelated-session" },
    });
    const aliceSessionB = await json(base, "/api/ivyea-agent/console/sessions/phase39-session-b/files", {
      user: "alice",
      tenant: "tenant-a",
    });
    const bobSessionB = await json(base, "/api/ivyea-agent/console/sessions/phase39-session-b/files", {
      user: "bob",
      tenant: "tenant-a",
    });
    const tenantBList = await json(base, "/api/ivyea-agent/console/sessions/phase39-session-a/files", {
      user: "alice",
      tenant: "tenant-b",
    });
    const unauthenticated = await json(base, "/api/ivyea-agent/console/sessions/phase39-session-a/files", { user: "" });

    if (mode === "isolated") {
      assert.equal(ownList.response.status, 200, JSON.stringify(ownList.body));
      assert.deepEqual(names(ownList), []);
      assert.deepEqual(names(aliceSessionB), []);
      assert.deepEqual(names(bobSessionB), []);
      assert.deepEqual(names(tenantBList), []);
      assert.equal(unauthenticated.response.status, 401);
      assert.equal(networkCalls.length, 0);
      process.stdout.write(JSON.stringify({
        mode,
        own_names: [],
        alice_session_b_names: [],
        bob_session_b_names: [],
        tenant_b_names: [],
        network_calls: networkCalls.length,
      }) + "\n");
      return;
    }

    const aliceFile = ownList.body.files.find((row) => row.name === "alice-report.txt");
    const imageFile = ownList.body.files.find((row) => row.name === "preview.png");
    const pdfFile = ownList.body.files.find((row) => row.name === "report.pdf");
    assert.equal(ownList.response.status, 200, JSON.stringify(ownList.body));
    assert.equal(samePathDifferentHeader.response.status, 200);
    assert.deepEqual(names(ownList), ["alice-report.txt", "preview.png", "report.pdf"]);
    assert.deepEqual(names(samePathDifferentHeader), names(ownList));
    assert.deepEqual(names(aliceSessionB), ["alice-other.md"]);
    assert.deepEqual(names(bobSessionB), ["bob-only.md"]);
    assert.deepEqual(names(tenantBList), ["tenant-b.md"]);
    assert.deepEqual(unauthenticated.body, { detail: "not authenticated" });
    assert.equal(unauthenticated.response.status, 401);
    assert.ok(ownList.body.files.every((row) => row.path.startsWith("session://phase39-session-a/")));

    const text = await json(base, `/api/ivyea-agent/console/files/${encodeURIComponent(aliceFile?.id || "")}/text`);
    const bobFile = bobSessionB.body.files.find((row) => row.name === "bob-only.md");
    const tenantBFile = tenantBList.body.files.find((row) => row.name === "tenant-b.md");
    const foreignText = await json(base, `/api/ivyea-agent/console/files/${encodeURIComponent(bobFile?.id || "")}/text`, { user: "alice" });
    const foreignTenantRaw = await json(base, `/api/ivyea-agent/console/files/${encodeURIComponent(tenantBFile?.id || "")}/raw`, { user: "alice" });
    const pdfText = await json(base, `/api/ivyea-agent/console/files/${encodeURIComponent(pdfFile?.id || "")}/text`);
    const ranged = await json(base, `/api/ivyea-agent/console/files/${encodeURIComponent(aliceFile?.id || "")}/raw`, {
      headers: { range: "bytes=0-4" },
    });
    const imageRaw = imageFile
      ? await bytes(base, `/api/ivyea-agent/console/files/${encodeURIComponent(imageFile.id)}/raw?download=0`)
      : null;

    assert.equal(text.response.status, 200, JSON.stringify(text.body));
    assert.equal(text.body.path, "session://phase39-session-a/alice-report.txt");
    assert.match(text.body.text, /visible line/);
    assert.doesNotMatch(text.body.text, /phase39-process-secret|phase39-password|phase39-token/);
    assert.match(text.body.text, /REDACTED/);
    assert.equal(foreignText.response.status, 404);
    assert.equal(foreignText.body.error, "file_not_found");
    assert.equal(foreignTenantRaw.response.status, 404);
    assert.equal(foreignTenantRaw.body.error, "file_not_found");
    assert.equal(pdfText.response.status, 501);
    assert.equal(pdfText.body.error, "sidecar_required");
    assert.equal(pdfText.body.delegation, "fastapi_sidecar");
    assert.equal(ranged.response.status, 206);
    assert.equal(ranged.raw, "Autho");
    assert.equal(ranged.response.headers.get("content-range"), `bytes 0-4/${Buffer.byteLength("Authorization: Bearer phase39-process-secret\npassword=phase39-password\ntoken: phase39-token\nvisible line\n")}`);
    assert.equal(ranged.response.headers.get("content-disposition")?.startsWith("attachment"), true);
    assert.equal(ranged.response.headers.get("x-content-type-options"), "nosniff");
    assert.equal(ranged.response.headers.get("accept-ranges"), "bytes");
    if (imageRaw) {
      assert.equal(imageRaw.response.status, 200);
      assert.equal(imageRaw.response.headers.get("content-type"), "image/png");
      assert.equal(imageRaw.response.headers.get("content-disposition")?.startsWith("inline"), true);
      assert.equal(imageRaw.response.headers.get("content-security-policy"), "sandbox");
      assert.ok(imageRaw.body.length > 0);
    }

    const safeRaw = [ownList.raw, samePathDifferentHeader.raw, aliceSessionB.raw, bobSessionB.raw, tenantBList.raw, text.raw, ranged.raw, pdfText.raw, foreignText.raw, foreignTenantRaw.raw].join("\n");
    assert.doesNotMatch(safeRaw, /phase39-process-secret|phase39-password|phase39-token|ivyea-ops-phase39-process/);
    assert.doesNotMatch(safeRaw, /(?:^|["'])\/(?:Users|private|tmp|srv)\//m);
    assert.equal(networkCalls.length, 0);

    process.stdout.write(JSON.stringify({
      mode,
      alice_id: seeded.alice?.id || aliceFile?.id || "",
      alice_other_id: seeded.aliceOther?.id || "",
      bob_id: seeded.bob?.id || bobFile?.id || "",
      tenant_b_id: seeded.tenantB?.id || tenantBFile?.id || "",
      pdf_id: seeded.pdf?.id || pdfFile?.id || "",
      own_names: names(ownList),
      own_path: aliceFile?.path || "",
      session_header_ignored: names(samePathDifferentHeader).join(",") === names(ownList).join(","),
      alice_session_b_names: names(aliceSessionB),
      bob_session_b_names: names(bobSessionB),
      tenant_b_names: names(tenantBList),
      text_redacted: !/phase39-process-secret|phase39-password|phase39-token/.test(text.body.text),
      parser_status: pdfText.response.status,
      range_status: ranged.response.status,
      range_body: ranged.raw,
      image_inline: Boolean(imageRaw && imageRaw.response.headers.get("content-disposition")?.startsWith("inline")),
      paths_redacted: !/(?:^|["'])\/(?:Users|private|tmp|srv)\//m.test(safeRaw),
      network_calls: networkCalls.length,
    }) + "\n");
  } finally {
    await close(server);
  }
}

function spawnChild(dataDir, mode) {
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, [SCRIPT, dataDir, mode], {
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
      if (code !== 0) reject(new Error(`phase39 child ${mode} exited ${code ?? signal}: ${stderr || stdout}`));
      else resolve({ stdout, stderr });
    });
  });
}

function output(result) {
  const line = result.stdout.trim().split("\n").filter(Boolean).at(-1) || "";
  return JSON.parse(line);
}

async function main() {
  const root = await mkdtemp(join(tmpdir(), "ivyea-ops-phase39-process-"));
  const shared = join(root, "shared");
  const isolated = join(root, "isolated");
  try {
    const seeded = output(await spawnChild(shared, "seed"));
    const replay = output(await spawnChild(shared, "replay"));
    const isolatedResult = output(await spawnChild(isolated, "isolated"));

    assert.deepEqual(replay.own_names, seeded.own_names);
    assert.deepEqual(replay.alice_session_b_names, seeded.alice_session_b_names);
    assert.deepEqual(replay.bob_session_b_names, seeded.bob_session_b_names);
    assert.deepEqual(replay.tenant_b_names, seeded.tenant_b_names);
    assert.equal(replay.alice_id, seeded.alice_id);
    assert.equal(replay.bob_id, seeded.bob_id);
    assert.equal(replay.tenant_b_id, seeded.tenant_b_id);
    assert.equal(replay.pdf_id, seeded.pdf_id);
    assert.equal(seeded.own_names.includes("alice-report.txt"), true);
    assert.equal(seeded.own_names.includes("report.pdf"), true);
    assert.equal(seeded.session_header_ignored, true);
    assert.equal(seeded.text_redacted, true);
    assert.equal(seeded.parser_status, 501);
    assert.equal(seeded.range_status, 206);
    assert.equal(seeded.range_body, "Autho");
    assert.equal(seeded.image_inline, true);
    assert.equal(seeded.paths_redacted, true);
    assert.equal(seeded.network_calls, 0);
    assert.equal(replay.network_calls, 0);
    assert.deepEqual(isolatedResult.own_names, []);
    assert.deepEqual(isolatedResult.alice_session_b_names, []);
    assert.deepEqual(isolatedResult.bob_session_b_names, []);
    assert.deepEqual(isolatedResult.tenant_b_names, []);
    assert.equal(isolatedResult.network_calls, 0);
    process.stdout.write("phase39-process-probe: passed; fresh-process console file aliases persisted opaque fixtures, enforced owner/tenant/session scope, redacted paths and previews, preserved raw Range/inline semantics, delegated PDF parsing, isolated data roots, and network_calls=0\n");
  } finally {
    await rm(root, { recursive: true, force: true });
  }
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  const mode = process.argv[3] || "";
  const run = mode ? child(process.argv[2], mode) : main();
  run.catch((error) => {
    console.error(error);
    process.exitCode = 1;
  });
}
