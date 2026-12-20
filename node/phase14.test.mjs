import assert from "node:assert/strict";
import { deflateRawSync } from "node:zlib";
import { mkdtemp, stat } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, test } from "node:test";
import {
  NATIVE_MAX_BYTES,
  NativeKnowledgeService,
  embedText,
  parseDocument,
} from "./knowledge-native.mjs";
import { KnowledgeStore } from "./knowledge-store.mjs";

const stores = [];

afterEach(() => {
  for (const store of stores.splice(0)) store.close();
});

async function fixture() {
  const dataDir = await mkdtemp(join(tmpdir(), "ivyea-ops-phase14-"));
  const store = new KnowledgeStore({ dataDir });
  const native = new NativeKnowledgeService({ dataDir, store });
  stores.push(store);
  return { dataDir, store, native };
}

function zipFixture(entries) {
  const locals = [];
  let offset = 0;
  for (const [name, value] of entries) {
    const nameBytes = Buffer.from(name);
    const raw = Buffer.from(value);
    const compressed = deflateRawSync(raw);
    const local = Buffer.alloc(30 + nameBytes.length + compressed.length);
    local.writeUInt32LE(0x04034b50, 0);
    local.writeUInt16LE(20, 4);
    local.writeUInt16LE(8, 8);
    local.writeUInt32LE(compressed.length, 18);
    local.writeUInt32LE(raw.length, 22);
    local.writeUInt16LE(nameBytes.length, 26);
    nameBytes.copy(local, 30);
    compressed.copy(local, 30 + nameBytes.length);
    locals.push(local);
    offset += local.length;
  }
  return Buffer.concat(locals);
}

test("parses text, Markdown, JSON, CSV, HTML, code and office fixtures with explicit unsupported formats", () => {
  const cases = [
    ["plain text", "notes.txt", "alpha beta", "alpha beta"],
    ["Markdown", "guide.md", "# Heading\ncontent", "# Heading\ncontent"],
    ["JSON", "data.json", '{"asin":"B000FIXT","count":2}', '"asin": "B000FIXT"'],
    ["CSV", "rows.csv", "asin,title\nB000FIXT,Fixture\n", "asin: B000FIXT"],
    ["HTML", "page.html", "<h1>Title</h1><script>secret()</script><p>Visible</p>", "Visible"],
    ["code", "worker.mjs", "export const answer = 42;", "answer = 42"],
  ];
  for (const [, filename, input, expected] of cases) {
    const parsed = parseDocument(input, filename);
    assert.equal(parsed.ok, true, filename);
    assert.match(parsed.text, new RegExp(expected.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")), filename);
    assert.equal(parsed.parser_status, "parsed");
  }
  const docx = zipFixture([["word/document.xml", "<w:document><w:body><w:p><w:r><w:t>Office fixture</w:t></w:r></w:p></w:body></w:document>"]]);
  const office = parseDocument(docx, "fixture.docx");
  assert.equal(office.ok, true);
  assert.equal(office.format, "docx");
  assert.equal(office.text, "Office fixture");
  const unsupported = parseDocument(Buffer.from("%PDF-1.7"), "fixture.pdf");
  assert.equal(unsupported.status, "unsupported");
  assert.equal(unsupported.delegation, "fastapi_sidecar");
  assert.throws(() => parseDocument(Buffer.from("{bad"), "broken.json"), (error) => error.code === "parser_corrupt");
  assert.throws(() => parseDocument(Buffer.alloc(NATIVE_MAX_BYTES + 1), "huge.txt"), (error) => error.code === "parser_size_limit");
  assert.equal(embedText("same fixture query").length, 32);
});

test("persists owner-scoped chunks and deterministic hybrid ranking across restart, reindex and idempotent ingest", async () => {
  const { dataDir, store, native } = await fixture();
  const first = native.ingest({ filename: "policy.md", content: "# Amazon policy\nKeyword fixture ranking alpha", owner: "alice", tenantId: "tenant-a", confirm: true, idempotencyKey: "policy-1" });
  assert.equal(first.applied, true);
  const repeat = native.ingest({ filename: "policy.md", content: "# Amazon policy\nKeyword fixture ranking alpha", owner: "alice", tenantId: "tenant-a", confirm: true, idempotencyKey: "policy-1" });
  assert.equal(repeat.idempotent, true);
  const other = native.ingest({ filename: "policy.md", content: "Keyword fixture ranking beta", owner: "bob", tenantId: "tenant-a", confirm: true });
  assert.equal(other.applied, true);
  const alice = native.search("keyword alpha", { owner: "alice", tenantId: "tenant-a", limit: 5 });
  assert.equal(alice.length, 1);
  assert.equal(alice[0].provenance.ranking, "hybrid_lexical_semantic");
  assert.ok(alice[0].semantic_score >= 0);
  assert.equal(native.search("keyword beta", { owner: "alice", tenantId: "tenant-a" }).length, 0);
  assert.equal(native.search("keyword", { owner: "alice", tenantId: "other" }).length, 0);
  assert.equal(native.search("keyword", { owner: "alice", tenantId: "tenant-a", filters: { format: "markdown" } }).length, 1);
  const reindexed = native.reindex({ owner: "alice", tenantId: "tenant-a" });
  assert.equal(reindexed.status, "complete");
  assert.equal(reindexed.reindexed, 1);
  const status = native.status();
  assert.equal(status.index.semantic_enabled, true);
  assert.equal(status.index.vector_index, true);
  store.close();
  const reopenedStore = new KnowledgeStore({ dataDir });
  const reopened = new NativeKnowledgeService({ dataDir, store: reopenedStore });
  stores.push(reopenedStore);
  assert.equal(reopened.search("keyword alpha", { owner: "alice", tenantId: "tenant-a" }).length, 1);
});

test("governance review, version rollback, deletion and audit remain explicit and idempotent", async () => {
  const { store, native } = await fixture();
  const v1 = native.ingest({ id: "governed", filename: "governed.md", path: "docs/governed.md", content: "version one policy", owner: "alice", tenantId: "tenant-a", confirm: true });
  native.ingest({ id: "governed", filename: "governed.md", path: "docs/governed.md", content: "version two policy", owner: "alice", tenantId: "tenant-a", confirm: true });
  const versions = store.knowledgeVersions("governed");
  assert.equal(versions.length, 2);
  const firstVersion = versions.find((version) => version.version === 1);
  const rollback = native.rollback({ cardId: "governed", versionId: firstVersion.id, confirm: true });
  assert.equal(rollback.applied, true);
  assert.match(native.file("docs/governed.md", { owner: "alice", tenantId: "tenant-a" }).content, /version one/);
  const changes = native.changes({ limit: 20 });
  assert.ok(changes.changes.some((row) => row.kind === "rollback"));
  const event = changes.changes.find((row) => row.kind === "rollback");
  const reviewDraft = native.review({ eventId: event.event_id, decision: "approved", confirm: false });
  assert.equal(reviewDraft.review_required, true);
  const reviewed = native.review({ eventId: event.event_id, decision: "approved", confirm: true, reviewer: "admin" });
  assert.equal(reviewed.applied, true);
  const deleted = native.deleteFile("docs/governed.md", { owner: "alice", tenantId: "tenant-a" });
  assert.equal(deleted.deleted, true);
  assert.equal(native.deleteFile("docs/governed.md", { owner: "alice", tenantId: "tenant-a" }).deleted, false);
  assert.equal(native.search("version", { owner: "alice", tenantId: "tenant-a" }).length, 0);
  assert.equal(native.governance({ owner: "alice", tenantId: "tenant-a" }).summary.published_changes >= 0, true);
});

test("advanced memory keeps conflict, expiry, redaction, episodes and prune semantics owner-scoped", async () => {
  const { native } = await fixture();
  const first = native.memoryWrite({ owner: "alice", tenantId: "tenant-a", input: { operation: "add", name: "market rule", category: "facts", kind: "fact", content: "token=memory-secret; use US" } });
  assert.equal(first.conflict, false);
  const conflict = native.memoryWrite({ owner: "alice", tenantId: "tenant-a", input: { operation: "update", name: "market rule", category: "facts", kind: "fact", content: "token=other-secret; use EU" } });
  assert.equal(conflict.conflict, true);
  assert.equal(conflict.entry.uncertain, true);
  const future = native.memoryWrite({ owner: "alice", tenantId: "tenant-a", input: { operation: "add", name: "future", category: "facts", content: "not active", valid_from: new Date(Date.now() + 60_000).toISOString() } });
  assert.equal(future.entry.valid, false);
  const tenantA = native.memoryWrite({ owner: "alice", tenantId: "tenant-a", input: { operation: "add", name: "tenant scoped", category: "facts", content: "tenant A value" } });
  const tenantB = native.memoryWrite({ owner: "alice", tenantId: "tenant-b", input: { operation: "add", name: "tenant scoped", category: "facts", content: "tenant B value" } });
  assert.equal(tenantA.conflict, false);
  assert.equal(tenantB.conflict, false);
  assert.equal(native.memoryStats({ owner: "alice", tenantId: "tenant-a" }).advanced.total, 3);
  assert.equal(native.memoryStats({ owner: "alice", tenantId: "tenant-b" }).advanced.total, 1);
  const episodes = native.memoryEpisodes({ owner: "alice", tenantId: "tenant-a", query: "market", limit: 10 });
  assert.ok(episodes.length >= 2);
  assert.doesNotMatch(JSON.stringify(episodes), /memory-secret|other-secret/);
  const prune = native.memoryPrune({ owner: "alice", tenantId: "tenant-a", dryRun: true });
  assert.ok(prune.candidates.some((row) => row.name === "future"));
  assert.equal(native.memoryEpisodes({ owner: "bob", tenantId: "tenant-a" }).length, 0);
});
