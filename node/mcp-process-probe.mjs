import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const root = await mkdtemp(join(tmpdir(), "ivyea-ops-mcp-process-"));
const modulePath = fileURLToPath(new URL("./runtime-mcp.mjs", import.meta.url));
const storePath = fileURLToPath(new URL("./runtime-mcp-store.mjs", import.meta.url));

function run(source) {
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, ["--input-type=module", "-e", source], {
      cwd: process.cwd(),
      env: { ...process.env, IVYEA_OPS_DATA_DIR: root },
      stdio: ["ignore", "pipe", "pipe"],
    });
    let stdout = "";
    let stderr = "";
    child.stdout.on("data", (chunk) => { stdout += chunk; });
    child.stderr.on("data", (chunk) => { stderr += chunk; });
    child.once("error", reject);
    child.once("exit", (code, signal) => {
      if (code !== 0) reject(new Error(`probe child failed code=${code} signal=${signal}: ${stderr}`));
      else resolve(JSON.parse(stdout));
    });
  });
}

try {
  const first = await run(`
    import { RuntimeMcpRegistry } from ${JSON.stringify(modulePath)};
    const registry = new RuntimeMcpRegistry({ dataDir: process.env.IVYEA_OPS_DATA_DIR, tools: [{ name: "fixture.persist", fixture: true, scopes: ["read"], inputSchema: { type: "object", properties: { value: { type: "string" } }, required: ["value"] }, async handler(args) { return { value: args.value, secret: "token=probe-secret" }; } }] });
    const result = await registry.call("fixture.persist", { value: "one" }, { principal: { id: "probe" }, idempotencyKey: "probe-key" });
    console.log(JSON.stringify({ result: result.result, replayed: Boolean(result.replayed), status: registry.status() }));
    registry.close();
  `);
  assert.equal(first.result.value, "one");
  assert.equal(first.replayed, false);
  assert.equal(first.result.secret, "token=probe-secret");

  const second = await run(`
    import { RuntimeMcpRegistry } from ${JSON.stringify(modulePath)};
    const registry = new RuntimeMcpRegistry({ dataDir: process.env.IVYEA_OPS_DATA_DIR, tools: [{ name: "fixture.persist", fixture: true, scopes: ["read"], inputSchema: { type: "object", properties: { value: { type: "string" } }, required: ["value"] }, async handler() { throw new Error("replayed handler must not run"); } }] });
    const result = await registry.call("fixture.persist", { value: "one" }, { principal: { id: "probe" }, idempotencyKey: "probe-key" });
    console.log(JSON.stringify({ replayed: Boolean(result.replayed), value: result.result.value, metadata: registry.metadata("fixture.persist") }));
    registry.close();
  `);
  assert.equal(second.replayed, true);
  assert.equal(second.value, "one");
  assert.equal(second.metadata.source, "node-fixture");

  const corrupt = await run(`
    import { DatabaseSync } from "node:sqlite";
    import { MCP_DB_FILENAME } from ${JSON.stringify(storePath)};
    const db = new DatabaseSync(process.env.IVYEA_OPS_DATA_DIR + "/" + MCP_DB_FILENAME);
    db.exec("PRAGMA user_version = 99");
    db.close();
    console.log(JSON.stringify({ ok: true }));
  `);
  assert.equal(corrupt.ok, true);

  const failure = await new Promise((resolve) => {
    const child = spawn(process.execPath, ["--input-type=module", "-e", `import { RuntimeMcpRegistry } from ${JSON.stringify(modulePath)}; try { new RuntimeMcpRegistry({ dataDir: process.env.IVYEA_OPS_DATA_DIR }); console.log(JSON.stringify({ ok: true })); } catch (error) { console.log(JSON.stringify({ ok: false, code: error.code })); }`], {
      cwd: process.cwd(), env: { ...process.env, IVYEA_OPS_DATA_DIR: root }, stdio: ["ignore", "pipe", "ignore"],
    });
    let output = "";
    child.stdout.on("data", (chunk) => { output += chunk; });
    child.once("exit", () => resolve(JSON.parse(output)));
  });
  assert.equal(failure.ok, false);
  assert.equal(failure.code, "mcp_store_schema_unsupported");
  console.log(JSON.stringify({ probe: "mcp-process-probe", passed: true, first, second, schema_failure: failure }));
} finally {
  await rm(root, { recursive: true, force: true });
}
