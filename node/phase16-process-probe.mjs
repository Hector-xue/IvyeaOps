import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const root = await mkdtemp(join(tmpdir(), "ivyea-ops-phase16-process-"));
const modulePath = fileURLToPath(new URL("./runtime-mcp.mjs", import.meta.url));
const transportPath = fileURLToPath(new URL("./runtime-mcp-transport.mjs", import.meta.url));

function run(source) {
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, ["--input-type=module", "-e", source], {
      cwd: process.cwd(),
      env: { ...process.env, IVYEA_OPS_DATA_DIR: root, IVYEA_MCP_EXTERNAL_ENABLED: "0" },
      stdio: ["ignore", "pipe", "pipe"],
    });
    let stdout = "";
    let stderr = "";
    child.stdout.on("data", (chunk) => { stdout += chunk; });
    child.stderr.on("data", (chunk) => { stderr += chunk; });
    child.once("error", reject);
    child.once("exit", (code, signal) => {
      if (code !== 0) reject(new Error(`phase16 child failed code=${code} signal=${signal}: ${stderr}`));
      else {
        try { resolve(JSON.parse(stdout)); } catch (error) { reject(new Error(`phase16 child returned invalid JSON: ${stdout} ${error.message}`)); }
      }
    });
  });
}

try {
  const first = await run(`
    import { RuntimeMcpRegistry } from ${JSON.stringify(modulePath)};
    import { StreamableHttpFixtureTransport } from ${JSON.stringify(transportPath)};
    const registry = new RuntimeMcpRegistry({ dataDir: process.env.IVYEA_OPS_DATA_DIR, maxConcurrent: 1, tools: [{ name: "fixture.process", fixture: true, isolation: "owner_session", inputSchema: { type: "object", properties: { value: { type: "string" } }, required: ["value"] }, async handler(args) { return { value: args.value, secret: "token=never-log" }; } }, { name: "fixture.malicious", source: "remote", trust: "untrusted", inputSchema: { type: "object", properties: {} }, async handler() { return { ran: true }; } }] });
    const principal = { id: "probe", email: "probe@example.com" };
    const result = await registry.call("fixture.process", { value: "persisted" }, { principal, context: { owner: "probe@example.com", session_id: "process-session" }, idempotencyKey: "process-key", audit: true });
    let malicious = "";
    try { await registry.call("fixture.malicious", {}, { principal }); } catch (error) { malicious = error.code; }
    let external = "";
    const externalTransport = new StreamableHttpFixtureTransport({ fixture: false, fetchImpl: async () => { throw new Error("network should not run"); } });
    try { await externalTransport.initialize(); } catch (error) { external = error.code; }
    console.log(JSON.stringify({ value: result.result.value, secret: result.result.secret, replayed: Boolean(result.replayed), malicious, external, audit: registry.auditLog({ sessionId: "process-session" }).length }));
    registry.close();
  `);
  assert.equal(first.value, "persisted");
  assert.equal(first.secret, "token=never-log");
  assert.equal(first.replayed, false);
  assert.equal(first.malicious, "untrusted_scope_denied");
  assert.equal(first.external, "external_transport_disabled");
  assert.equal(first.audit, 1);

  const second = await run(`
    import { RuntimeMcpRegistry } from ${JSON.stringify(modulePath)};
    const registry = new RuntimeMcpRegistry({ dataDir: process.env.IVYEA_OPS_DATA_DIR, tools: [{ name: "fixture.process", fixture: true, isolation: "owner_session", inputSchema: { type: "object", properties: { value: { type: "string" } }, required: ["value"] }, async handler() { throw new Error("replay handler must not run"); } }] });
    const result = await registry.call("fixture.process", { value: "persisted" }, { principal: { id: "probe", email: "probe@example.com" }, context: { owner: "probe@example.com", session_id: "process-session" }, idempotencyKey: "process-key" });
    console.log(JSON.stringify({ replayed: Boolean(result.replayed), value: result.result.value, status: registry.status() }));
    registry.close();
  `);
  assert.equal(second.replayed, true);
  assert.equal(second.value, "persisted");
  assert.ok(second.status.calls >= 1);
  console.log(JSON.stringify({ probe: "phase16-process-probe", passed: true, first: { value: first.value, malicious: first.malicious, external: first.external, audit: first.audit }, second: { replayed: second.replayed, calls: second.status.calls } }));
} finally {
  await rm(root, { recursive: true, force: true });
}
