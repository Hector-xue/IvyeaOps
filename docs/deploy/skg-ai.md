# SKG AI Node deployment

## Runtime contract

The checked-in `Dockerfile` starts the Node HTTP server from `node/server.mjs`. It
binds `HOST=0.0.0.0` and reads the platform-injected `PORT` (default `3000`).
`GET /api/health` is answered locally with `{ "status": "ok" }`, without opening
SQLite, invoking IvyeaAgent, contacting an external API, or touching a store.
`skg.deploy.json` declares the same host, dynamic port, readiness path, one
ephemeral replica, and the `node-server-dockerfile-v1` profile.

This is a staged full Node.js migration. The Node image now contains the phase-one
through phase-four local slices, the Phase 6 durable runtime, the Phase 7 knowledge/
retrieval/memory foundation, the Phase 8 controlled MCP facade, the Phase 9
SellerSprite/Listing read-only business bridge, the Phase 11 fixture-only business
facade, the Phase 12 backup/effect facade, the Phase 13 provider transport, and the
Phase 14 native knowledge/parser/retrieval/memory slice:

- phase one: `POST /api/auth/login`, `POST /api/auth/register`,
  `POST /api/auth/logout`, `GET /api/auth/me`, and `GET /api/auth/verify`;
- phase two read slice: `GET /api/settings`, `GET /api/connections/sources`,
  `GET /api/data-sources`, and `GET /api/data-sources/configured`;
- phase three settings core: admin-only `PATCH /api/settings`, Python-compatible
  AES-256-GCM key handling, atomic file persistence, retired-slot preservation,
  and the one-time `models_migrated` startup migration;
- phase four custom data-source slice: admin-only save/update/delete, local MCP
  `probe`/`test`, and OAuth status/start/callback/logout with encrypted credential
  and token boundaries. External MCP/provider calls are only safe when the
  deployment intentionally supplies the configured source; the repository
  fixtures never call real suppliers, stores, models, or ERP services;
- phase five/six durable native runtime foundation: provider-neutral DeepSeek/OpenAI/
  OpenAI-compatible `/v1/health`, `/v1/chat`, `/v1/chat/stream`, independent
  schema-versioned durable session/checkpoint/task/event storage, explicit cancel/inject/resume,
  permission/question interrupts, cross-process lease/recovery, durable event replay, messages-only rewind/branch, and in-process fixture MCP discovery/call.
  This is a foundation, not a complete IvyeaAgent replacement; the existing
  `/api/ivyea-agent/*` and unmigrated business paths remain FastAPI-compatible;
- phase seven local knowledge/retrieval/memory compatibility and Phase 14 native extension:
  `ivyea_knowledge.sqlite3` with schema guard, WAL/BEGIN IMMEDIATE transactions,
  0600 permissions, strict limits and safe relative paths; deterministic lexical compatibility
  `GET /v1/retrieval/status`, `/v1/retrieval/search` remain backward-compatible while
  Phase 14 adds allowlisted text/structured/code/office parsing, upload/import, chunks,
  persisted local vectors, hybrid retrieval, reindex, governance/review/rollback/delete
  and scoped advanced memory. Results expose source, provenance, score and capability, and
  chat context is injected only when `inject_retrieval=true` after redaction. PDF, legacy
  office, ODF/RTF, unknown formats, remote/full IvyeaAgent governance, watchlist/evidence
  and real embeddings return explicit unsupported/delegation or `501 sidecar_required`
  and remain FastAPI-owned;
- phase nine read-only business bridge: independent `ivyea_business.sqlite3`, visible
  SellerSprite pair/ingest/upload/import/revoke routes and fixture-backed Listing
  product search, product type, ERP evidence, stores and candidate-only preview under
  `/v1/sellersprite-browser/*` and `/v1/listing/publish/*`. This accepts only user-
  submitted visible DOM or CSV/JSON/XLSX data, never browser credentials/storage or
  remote browser control; real SellerSprite API, Amazon/ERP/Lingxing writes and
  Listing publish remain FastAPI-owned.

### Phase 32 search configuration boundary

Phase 32 adds the real IvyeaAgent search settings compatibility surface without turning a Node-only deployment into an external search client. `GET/POST /api/settings/search` keeps the Python settings-center shape for a logged-in user, and `GET/POST /v1/config/search` keeps the bridge shape used by `ivyea_agent_service.py`; both routes share the same provider choices, validation, redaction and offline status implementation. Node-only status is always `builtin` / `内置（离线）`, and `POST {"clear":true}` is a local compatibility reset whose response explicitly says `local_reset=true` and `sidecar_reset=false`.

A submitted `api_key`, `base_url` or provider choice is validated but never persisted, probed, logged, echoed or sent over the network. External configuration returns `error=sidecar_required` and `delegation=fastapi_sidecar`; `/v1` uses HTTP 501, while `/api/settings/search` uses HTTP 200 with `ok=false` to preserve the Python/frontend error branch. When `IVYEA_OPS_BACKEND_URL` is configured, the `/api` route falls through to the existing authenticated FastAPI proxy so the sidecar remains authoritative for real configuration and reset. Health/bootstrap/manifest expose the same capability flags and retain `complete=false`.

This boundary does not add search credentials or search defaults to `hub_settings.json`; it also does not perform provider discovery, search requests or sidecar probing. The Phase 32 tests use fixture auth, localhost HTTP, temporary data roots and fresh child processes only. Keep `Dockerfile.fastapi`, Compose, Python requirements, IvyeaAgent compatibility dependencies and the authenticated sidecar path for the real search configuration and all other delegated IvyeaAgent capabilities.

### Phase 33 settings diagnostics boundary

Phase 33 adds the two settings diagnostics paths consumed by the real frontend: `GET /api/settings/health` and `GET /api/settings/ai-log`. Both require an authenticated ordinary user and remain GET-only. With no `IVYEA_OPS_BACKEND_URL`, Node returns a local compatibility facade: health reads only encrypted-settings configured/path metadata plus an explicitly injected FixtureProvider `health()` result, while AI log returns an explicit empty compatibility log because Python `ai_synthesis_service` keeps its call history in a separate process memory. The responses identify `runtime=node-native`, `source=node_settings_diagnostics`, `fixture_only=true`, `external_transport=false`, `sidecar_probe=false`, `child_process=false` and provenance.

This facade never performs an HTTP request, PATH lookup, CLI/child-process execution, IvyeaAgent or vision probe, or external provider transport. Configured external providers are not reported as ready; only the built-in fixture can report `ai_chain.text.ok=true`. Settings secrets are reduced to configured booleans and no key/token/Cookie/localStorage/sessionStorage value is returned. SellerSprite browser/storage/Cookie/token access remains false, Listing publish remains disabled, `lingxing_operate_enabled=false`, and ERP listing evidence remains `candidate_only_preview`.

When `IVYEA_OPS_BACKEND_URL` is set, these diagnostics fall through to the existing authenticated FastAPI proxy so live integrations health and the Python AI call log remain authoritative. Keep `Dockerfile.fastapi`, `docker-compose.yml`, `server/requirements.txt`, IvyeaAgent compatibility dependencies and the authenticated sidecar for those paths; `complete=false` and `not_complete=true` remain required. Verification uses temporary data roots, fixture auth/provider wiring, localhost and isolated child processes only; see [ADR-0122](../decisions/0122-node-phase-thirty-three-settings-diagnostics-boundary.md).

### Phase 34 IvyeaAgent status/version boundary

Phase 34 adds a bounded Node-only facade for the real frontend's `GET /api/ivyea-agent/status` and `GET /api/ivyea-agent/version` consumers. Without `IVYEA_OPS_BACKEND_URL`, both routes require login and read only local settings metadata. status is deliberately unavailable (`available=false`, `health=null`, `error=sidecar_required`) and exposes only a sanitized `base_url` plus `token_configured` boolean; version leaves `version`, `installed` and `latest` blank rather than treating the Node package version as an IvyeaAgent version, and reports `latest_known=false` and `update_available=false`.

The facade never contacts IvyeaAgent, GitHub releases, a CLI, a child process or an external provider. It strips URL userinfo, query and fragment, never returns token values, and marks responses with `runtime=node-native`, `source=node_ivyea_agent_compat`, `fixture_only=true`, `external_transport=false`, `sidecar_probe=false`, `child_process=false`, `sidecar_required=true`, `delegation=fastapi_sidecar` and redacted provenance. `POST /api/ivyea-agent/upgrade` and `GET /api/ivyea-agent/upgrade/progress` return explicit `501 sidecar_required` boundaries (`started=false` / `phase=idle`) and never run pip, release checks or service control; auth, service-control and other IvyeaAgent aliases remain delegated or unsupported.

When `IVYEA_OPS_BACKEND_URL` is set, all four aliases fall through to the existing FastAPI proxy, preserving live status/version/upgrade authority. Keep `Dockerfile.fastapi`, `docker-compose.yml`, `server/requirements.txt`, IvyeaAgent compatibility dependencies and the sidecar for real behavior. Health/bootstrap/manifest continue to advertise `complete=false` / `not_complete=true`; SellerSprite browser/storage/token access, Listing publish execution and LingXing operation writes stay disabled, and ERP listing evidence stays `candidate_only_preview`. Verification is fixture/mock/offline/no-network with temporary data roots and isolated fresh processes; see [ADR-0123](../decisions/0123-node-phase-thirty-four-ivyea-agent-status-version-boundary.md).

### Phase 35 IvyeaAgent skills aliases

Phase 35 adds the two real frontend skill-catalog consumers as bounded, authenticated, GET-only Node aliases: `GET /api/ivyea-agent/skills` and `GET /api/ivyea-agent/skills/search?q=...&limit=...`. With no `IVYEA_OPS_BACKEND_URL`, the facade reuses the existing `RuntimeService.compat` and `/v1/skills` handlers, including the same `ivyea_compat.sqlite3` selection store, rather than creating a second live or fixture catalog. The local source is only `node/fixtures/ivyea-agent-skills.json`; responses identify `source=node_fixture`, `trust_boundary=builtin_fixture_only`, `trust=builtin_fixture`, `executable=false`, `installable=false`, `external_transport=false`, and `sidecar_required=false`. Selection metadata remains scoped to the principal owner and exact `x-ivyea-session`, and fresh-process replay is supported by the persistent data directory.

Node does not read `~/.ivyea/skills`, install remote skills, execute `SKILL.md`, run external commands, or execute untrusted skill content. Skill mutations, remote installation, the live IvyeaAgent catalog and execution remain `sidecar_required`; an unknown install path fails closed with `503`, while a missing local compatibility runtime also returns `503 sidecar_required`. When `IVYEA_OPS_BACKEND_URL` is configured, the original path and query fall through unchanged to the authenticated FastAPI proxy, which remains authoritative and is not called a second time by Node.

The Phase 35 contract tests and process probe use fixture auth/provider wiring, temporary data roots, localhost and a `fetchImpl` that throws on any network use; they cover redaction, 401/405 boundaries, owner/session replay, isolated roots, backend fallthrough and incomplete capability metadata. Keep `Dockerfile.fastapi`, `docker-compose.yml`, `server/requirements.txt`, IvyeaAgent compatibility dependencies and the authenticated sidecar for the live catalog, installation, mutation and execution behavior. Health/bootstrap/manifest remain `complete=false` / `not_complete=true`; SellerSprite browser/storage/token access, Listing publish execution and LingXing operation writes stay disabled, and ERP listing evidence stays `candidate_only_preview`. See [ADR-0124](../decisions/0124-node-phase-thirty-five-ivyea-agent-skills-alias-boundary.md).

The remaining business runtime still depends on the FastAPI sidecar described
below. A Node-only image can serve the SPA, health, authentication, settings
reads and core write, the local data-source catalog and exact phase-four
custom-source actions, the Phase 14 native knowledge/parser/hybrid-retrieval/
advanced-memory slice, the Phase 8 controlled fixture MCP facade, and the Phase 9
visible SellerSprite/Listing read-only slice. It cannot provide setup status,
user-management approval, settings probes/actions, Hermes/IvyeaAgent/SIF/Feishu
settings side effects, data-source `autoconfig`/`remap`, the `/api/mcp` relay
handler, real SellerSprite/Amazon/ERP/Lingxing business operations, reports,
store data, agents, terminal, media, or other unmigrated business APIs by itself.
Settings side effects and backup/restore have an explicit Phase 12 facade,
described below. The default Node path never invokes Hermes, IvyeaAgent, SIF,
Feishu, Amazon, LingXing, SellerSprite, supplier, production MCP, network, or
process-start effects. When no fixture adapter is injected, each known settings
effect is persisted as `sidecar_required` and the FastAPI sidecar remains the
owner of the real operation. The Phase 5-12 `/v1/*` facade is a separate,
deliberately smaller native runtime surface; it does not replace
`/api/ivyea-agent/*` or claim complete IvyeaAgent parity.

## Node version and storage prerequisites

`node:sqlite` is available in the supported Node 22 runtime from Node 22.5.0
onward. The repository declares `engines.node >=22.5.0` and the Dockerfile uses
`node:22-bookworm-slim`; SKG must provide an equivalent Node 22.5+ runtime.
`bcryptjs` is installed as a locked production dependency and is copied into the
runtime image, so the production image does not need network access after its
build stage.

The Node process and any FastAPI sidecar must use the same persistent
`IVYEA_OPS_DATA_DIR` containing `users.sqlite3`, `hub_settings.json`,
`connections_state.json`, and the Node OAuth `mcp_oauth.json` when OAuth sources
are used, plus the same `IVYEA_OPS_SECRET`, `IVYEA_OPS_PASSWORD_HASH`, and
`IVYEA_OPS_USER`. Phase 12 also stores the settings effect ledger at
`ivyea_settings_effects.sqlite3` and includes it in generic data collection.
`hub_settings.json` nested custom-source credentials and `mcp_oauth.json`
token/client secrets are encrypted with the data directory's 0600 `.master.key`;
backups must include all of these files together. Set `IVYEA_OPS_BACKUP_DIR` to
choose an archive directory; otherwise Node uses the external sibling
`<data-basename>-backups` and refuses a directory inside `IVYEA_OPS_DATA_DIR`.
`users.sqlite3` uses WAL mode
and both runtimes must access it on a filesystem that supports SQLite locking.
The checked-in SKG metadata still declares `storage.mode=ephemeral` because it
matches the platform deployment contract. Ephemeral storage is suitable for a
health/static smoke deployment only; real users, settings, reports, and later
business state need a persistent volume or a reachable stateful sidecar.

The shared Node SQLite boundary sets `journal_mode=WAL` and
`busy_timeout=10000`, and the phase-two transaction helper uses
`BEGIN IMMEDIATE`. This boundary is shared by authentication and is the required
entry point for later migrations and backup work.

## Settings compatibility and core write

`GET /api/settings` keeps the Python response shape `{settings, secret_keys}`.
The Node settings module copies the Python `hub_settings` contract: 127 known
default keys, 36 environment fallbacks, known-key filtering, and stored value →
env value → default precedence. `models_migrated` and `lingxing_accounts` remain
excluded. Settings/data-source GET routes and `PATCH /api/settings` require an
admin session; missing sessions return `401` and an authenticated non-admin
returns `403` with `需要管理员权限`. `GET /api/connections/sources` requires
only a valid login.

Node implements the Python `data/.master.key` AES-256-GCM contract. The key is a
32-byte URL-safe base64 value at `data/.master.key`, created with mode `0600`;
`enc:v1:` stores a 12-byte random nonce, ciphertext, and 16-byte GCM tag in
padded URL-safe base64. Empty strings stay empty, already encrypted values stay
unchanged, legacy plaintext remains readable, and decryption failures fail
closed to an empty string. A legacy secret is upgraded to `enc:v1:` on the next
save. Backups must include `.master.key` together with `hub_settings.json`.

`PATCH /api/settings` validates the `{settings: object}` shape, filters unknown
keys, preserves retired settings for rollback, and writes
`hub_settings.json.tmp` before an atomic rename. Its response keeps
`{settings, secret_keys}` and adds `settings_saved`, a monotonic `version`,
redacted `side_effects`, and `replayed`. Changes are mapped to the five known
actions `hermes.sync_config`, `ivyea_agent.sync_model`, `sif.schedule_sync`,
`feishu.sync_settings`, and `data_sources.sync_relay`; each reports dependencies,
status, attempt, error code and whether it is `node_fixture` or
`fastapi_sidecar`. Without an explicitly injected fixture adapter, all real
external effects are persisted as `sidecar_required`/501. Unknown actions fail
closed; fixture adapters are the only path allowed to apply or rollback an
effect in tests.

The independent `ivyea_settings_effects.sqlite3` ledger records request hashes,
owner/idempotency keys, base/target versions, actions and redacted events. An
O_EXCL lock rejects concurrent mutation, a reused key replays only the same
request, and changed values under that key return `idempotency_conflict`.
Settings save happens before plan creation; save failure creates no side effect,
while effect failure or sidecar delegation is explicit and never reported as a
full success. Protected plan/apply/status/rollback endpoints require admin and
Origin for unsafe requests. Real Hermes/IvyeaAgent model or Feishu config,
SIF scheduling, relay/MCP config, probes/actions, `autoconfig` and `remap` remain
FastAPI compatibility paths; local custom-source save/delete still update the
Node registry but record relay synchronization as `sidecar_required` by default.

Node-native admin backup routes are `/api/admin/backup`, `/api/admin/backups`,
and `/api/admin/restore`. Create writes an atomic ZIP outside the data directory
with `manifest.json` format 1, SHA-256, file mode, sensitive/kind markers and
SQLite schema versions. It covers users, settings, connections, runtime,
knowledge, memory, MCP, business and settings-effect stores, snapshots SQLite
without WAL/SHM, skips plaintext `.master.key`, and protects secret-shaped
settings. With a passphrase it can include a PBKDF2/AES-GCM sealed master key;
otherwise the manifest warns that the key is not included and no secret is
returned in the response or logs.

Restore defaults to dry-run; a real restore requires both `dry_run=false` and
`confirm=true`. The archive is checked first for format/version, manifest,
checksums, paths, schemas, missing/extra entries, target directory and sealed
key/passphrase. A valid restore copies the current target into a sibling staging
directory, overlays archive entries, creates a pre-restore archive, atomically
swaps directories, and runs hash, JSON and SQLite integrity health checks. A
failed health check attempts rollback to the previous directory. Backup and
restore share a 0600 O_EXCL lock, and HTTP restore accepts only archives inside
the configured backup directory.

## IvyeaAgent relay configuration

The Node edge does not implement `/api/mcp`; that JSON-RPC endpoint and its
managed relay configuration remain FastAPI sidecar capabilities. Phase 12 keeps
the lower-level relay module available for direct fixture/compatibility tests,
but the default HTTP settings and custom-source save/delete paths do not invoke
it, do not write `IVYEA_HOME/mcp.json`, do not create `mcp_tokens.sqlite3`, and
do not send a relay request. They persist `data_sources.sync_relay` as an
explicit `sidecar_required` effect with `fastapi_sidecar` boundary metadata.

A deployment that needs the real managed relay must run the FastAPI sidecar and
use its own configuration/ownership path. The Node Phase 12 facade never copies
relay URLs, Authorization headers, bearer tokens, or filesystem diagnostics into
browser responses, events, audit records, or logs. Malformed existing MCP/token
files remain fail-closed and are not replaced by the Node settings/data-source
routes. This preserves the earlier `ivmcp_`/`read`/0600 security contract without
claiming that a sidecar relay operation completed locally.

## Phase 5/6 durable native runtime foundation

The Node process can expose a provider-backed compatibility facade under
`/v1/*` when its provider is configured. `IVYEA_AGENT_PROVIDER` accepts
`deepseek`, `openai`, `openai-compatible`, or the in-process test aliases
`fixture`/`mock`; DeepSeek defaults to `https://api.deepseek.com/v1` and
`deepseek-chat`, while OpenAI defaults to `https://api.openai.com/v1` and
`gpt-4o-mini`. `IVYEA_AGENT_BASE_URL` is required for an OpenAI-compatible
provider, and `IVYEA_AGENT_API_KEY` (or the server-only `DEEPSEEK_API_KEY` /
`OPENAI_API_KEY` fallback) is never returned to clients. Settings values in
`hub_settings.json` take precedence over these environment fallbacks.

Real external providers also require the explicit server-side opt-in
`IVYEA_AGENT_EXTERNAL_ENABLED=1` (accepted values are `1`, `true`, `yes`, and
`on`) or the equivalent stored setting. Without it, health reports
`reason=external_disabled`, chat/stream return 503, and no provider fetch is
started. `fixture`/`mock` does not need a key, URL, or opt-in and never opens a
network connection; it is the default shape used by the contract tests.

`GET /v1/health` reports `runtime=node-native`, provider configured/available
state and explicit boundaries. With a missing or invalid provider, chat routes
return 503 and do not return fake text. The implemented compatibility facade is:

- `POST /v1/chat` for a provider completion;
- `POST /v1/chat/stream` for `start`, `token`, `final`, `error`, `cancelled` and
  related core SSE events;
- `GET/POST /v1/chat/sessions`, session detail/delete/import, checkpoint
  read/write, turn pagination, `GET /v1/chat/live-sessions`, live replay,
  cancel, inject and resume status;
- `GET /v1/chat/permissions/pending` and `/questions/pending`, plus permission
  and question resolution; timeout/resolved events remain explicit;
- `POST /v1/chat/rewind` creates a messages-only non-destructive branch with explicit `restore.files=false`; file snapshots remain on the
  FastAPI sidecar; `POST /v1/chat/branch` and `POST /v1/chat/sessions/{id}/branch` create a durable lineage branch, while `dry_run` only returns the plan;
- `GET /v1/mcp/tools` and `POST /v1/mcp/tools/call` for the Phase 8 catalog;
  explicitly registered Node fixture/native handlers can execute through the
  controlled facade and tool-loop, while unknown, sidecar-owned and real business
  tool calls remain explicit `tool_execution_not_migrated`/`sidecar_required`
  failures.

Runtime state is stored in the separate
`IVYEA_OPS_DATA_DIR/ivyea_runtime.sqlite3`, schema version 3, WAL, `busy_timeout=10000`, `BEGIN IMMEDIATE` transactions, strict JSON parsing and startup `PRAGMA integrity_check` through
the shared Node SQLite helper. It is not the Python
`agent_sessions.sqlite3`, is not double-written, and keeps durable non-terminal task records for explicit cross-process recovery; malformed JSON, integrity failure or unsupported future schema fails closed
rather than returning a fake final. `persist=true` records original messages, checkpoints and runtime events; a
`persist=false` returns `persisted=false` and cleans up a new
temporary session without changing an existing session. An SSE client
disconnect removes only its subscriber; `POST /v1/chat/cancel` is the explicit
abort boundary. `resume` validates the request, lease and checkpoint, creates a recovery child with `parent_task_id`, and returns explicit busy/duplicate/expired/terminal errors when recovery is not allowed;
cross-process live replay polls durable `runtime_events`.

The Node MCP registry never reads `mcp.json`, starts stdio/commands, or invokes
production Amazon, Lingxing, supplier, ERP, or MCP write tools. Tool metadata
includes an input schema, read/write scopes and fixture status; write scope
requires administrator or explicit runtime tool-write permission. Unknown,
expired, duplicate, mismatched or unauthorized interrupt requests return
explicit 404/409/403 responses. A provider tool-call approval currently returns
`tool_execution_not_migrated` rather than claiming an external operation ran.

事项 140 的 Node safety contract 仍 fail-closed：`SELLERSPRITE_BROWSER_ENABLED`
默认关闭；显式开启只允许用户主动提交 SellerSprite 可见 DOM 或选择的 CSV/JSON/XLSX
文件，不能读取 Cookie、localStorage、sessionStorage、token，不能启动插件/后台浏览器，
也不能代理 SellerSprite API。pairing、ingest、upload、imports 和 revoke 路由保留
Origin/schema/文件大小/行数/速率/一次性 token/audit/provenance/owner-session 隔离；
限制为 2 MiB ingest body、20 MiB 文件、1000 行、200000 字符、每用户每 60 秒 10 次，
关闭时明确返回 `BRIDGE_DISABLED`/403。

Listing `/v1/listing/publish/capability`、`products/search`、`product-type`、
`erp-evidence`、`stores` 和 `preview` 只使用本地 fixture，失败保留 `data_gap`、
`error`、`provenance` 和空 query ID；ERP 证据只能 `candidate_only_preview`，不进入
Amazon attributes 或 publish body。`LISTING_PUBLISH_EXECUTION_ENABLED` 始终由 Node
fail-closed，`product/publish`、真实 SellerSprite API、Amazon/ERP/领星写操作和复杂
Listing 业务仍由 FastAPI sidecar 提供；其它 `/v1/sellersprite/*`、未迁移
`/v1/listing/publish*` 和 `/v1/erp/*` 返回明确的 501 未迁移响应。

This is a Phase 5-9 compatibility slice, not a full IvyeaAgent replacement.
Knowledge governance, vision T1/T2/T3, real Amazon/Lingxing/SellerSprite/ERP business tools,
reports, CLI/PTY, media/exports, background business workflows, file-restore rewind and all
existing `/api/ivyea-agent/*` routes remain FastAPI sidecar capabilities; see ADR-0094,
ADR-0095, ADR-0096, ADR-0098 and ADR-0099.

## Phase 7 local knowledge/retrieval/memory compatibility

Phase 7 adds a separate `ivyea_knowledge.sqlite3` under the persistent
`IVYEA_OPS_DATA_DIR`; it does not double-write Python's
`agent_sessions.sqlite3`. Schema version 1 uses the shared SQLite helper's WAL,
`busy_timeout=10000`, `BEGIN IMMEDIATE` and startup `PRAGMA integrity_check`.
The store keeps knowledge entries, source/license/confidence metadata, review and
publication fields, versions and a migration marker, plus owner/session-scoped
memory entries, history and core blocks. The file is mode `0600`; knowledge is
limited to 10,000 entries and 50,000-character bodies, memory to 5,000 entries
and 20,000-character bodies, and paths are safe non-empty relative paths only.
Malformed tags JSON, corrupted SQLite, future schema versions, traversal and size
violations fail closed rather than being silently repaired or truncated.

The local retrieval capability is intentionally explicit:
`backend=node-sqlite-lexical`, `ranking=deterministic_lexical`,
`semantic=false`, `embeddings=false`, `vector_index=false`, `explainable=true`.
`/v1/retrieval/status`, `/v1/retrieval/embeddings` and
`/v1/retrieval/search` return capability metadata and every result carries
`source`, `provenance`, `score` and `capability`. Local knowledge files/cards,
versions and draft/apply routes match the frontend's response shapes. Memory
reads are filtered to the authenticated principal owner and optional same-owner
session; writes, confirm/reject/irrelevant and core writes remain admin-only.
`/v1/chat` only injects at most four redacted local lexical results when
`inject_retrieval=true`; the default fixture/mock provider remains offline.

Phase 7's sidecar-only statement is superseded for the explicit Phase 14 local
subset described below. Node now parses allowlisted text/Markdown/JSON/JSONL/CSV/
TSV/HTML/code/DOCX/XLSX/PPTX and provides local upload, directory import,
deterministic hybrid/vector indexing, reindex, governance review/rollback/delete,
and advanced memory episodes/reflect/prune. PDF, DOC/XLS/PPT, ODF, RTF and
unknown formats return explicit `unsupported` plus `fastapi_sidecar` delegation;
full remote/IvyeaAgent governance, watchlists/evidence, real embeddings/providers
and other unmigrated knowledge/memory APIs remain FastAPI-owned with
`501 sidecar_required`. Vision T1/T2/T3, Amazon/Lingxing business tools, real
production MCP, Listing/SellerSprite/ERP writes, PTY/CLI, media/exports and other
`/api/ivyea-agent/*` capabilities remain sidecar-owned as well.

事项 140 remains fail-closed: SellerSprite browser/plugins/cookie/
localStorage/sessionStorage/token/API proxy are disabled, listing publish never
runs, `product/publish` is not called, and ERP evidence is
`candidate_only_preview`.

`node/knowledge-process-probe.mjs` and `node/phase14-process-probe.mjs` run only
against temporary local SQLite stores and verify concurrent child-process writes,
restart reads, owner/tenant/session isolation, 0600 permissions, corrupt input
rejection and future schema rejection. They do not call real models, Amazon,
Lingxing, SellerSprite, ERP or production MCP.

## Phase 8 MCP catalog, controlled calls and tool-loop

Phase 8 adds a separate `IVYEA_OPS_DATA_DIR/ivyea_mcp.sqlite3` (schema version 1)
for the Node MCP catalog, persistent idempotency state and redacted audit. It uses
the shared SQLite helper's WAL, `busy_timeout=10000`, `BEGIN IMMEDIATE`, `0600`
permissions and startup integrity/schema checks. A future database schema, corrupt
JSON, expired tool schema or unsupported JSON Schema keyword/type fails closed.
The catalog records the tool name, schema version, input schema, source, ownership,
scope, risk/capability, read/write access, fixture marker, provenance and optional
sidecar route.

The Node registry executes only explicitly registered in-process fixture/native
handlers. `GET /v1/mcp/tools` and `POST /v1/mcp/tools/call` (with `/v1/tools` aliases)
provide discovery and controlled calls. The call gate checks authentication,
read/write scope and permissions, HTTP Origin, input schema, argument/result byte
limits, timeout, cancellation and idempotency before a handler runs. The default
limits are 64 KiB for arguments, 128 KiB for results and 10 seconds per call (each
tool can only lower its timeout/limits within the configured caps). A same-origin or
missing Origin is accepted; a cross-origin call requires an explicit
`allowedOrigins` entry. Write access requires an administrator or
`mcp:write`/`runtime:write`/`tools:write` permission.

The persistent call key is scoped to principal. A completed key replays its
redacted result without invoking the handler again; a running key returns
`duplicate_call`; a failed key can be retried only once with `retry=true` and
`attempt < 2`, otherwise it returns `retry_not_allowed`. Event and audit payloads
contain only tool identity, safe argument keys, redacted results and error codes.
They do not contain Authorization, Bearer tokens, Cookie, localStorage,
sessionStorage, secrets or the complete input payload.

When `use_tools=true`, `/v1/chat` and `/v1/chat/stream` pass the registered tool
definitions to the provider. `approval=remote` requires a permission interrupt for
every provider call; `approval=auto` only auto-runs R0 read tools; write or R1+
risk still waits for approval; `approval=none` denies write/risky tools. Tool metadata
can add a question interrupt. Each successful call publishes compatible
`tool_use`, `tool_result`, `audit` and checkpoint state, then returns a redacted
`assistant.tool_calls` plus `role=tool` message to the provider for another round,
up to eight rounds or `max_steps`. Rejection, unknown tool, schema mismatch,
sidecar ownership, timeout, cancellation or disallowed retry publishes an explicit
failure and never publishes a synthetic `final`. SSE disconnect still only removes
the subscriber; explicit cancel aborts the provider and the tool handler, and
runtime recovery reuses the existing durable task/checkpoint boundary.

This is a local fixture/tool-loop capability, not a migration of external MCP.
Node does not read `~/.claude.json` or `~/.ivyea/mcp.json` to execute servers, start
stdio, or invoke real MCP, Amazon, Lingxing, Feishu, SIF, SellerSprite or ERP
business tools. FastAPI remains the owner of `/api/mcp`,
`/ivyea-agent/mcp/servers`, `/ivyea-agent/ops-tools` and the bridge endpoints.
Node can list sidecar descriptors with `ownership=fastapi_sidecar` and
`status=sidecar_required`, but calling one returns `501 sidecar_required`.
事项 140 remains unchanged: SellerSprite browser/plugins/Cookie/localStorage/
sessionStorage/token/API proxy stay disabled, Listing publish and
`product/publish` never execute, and ERP evidence remains
`candidate_only_preview`.

`node/mcp-process-probe.mjs` uses two isolated child processes and a temporary
data directory to verify persistent catalog registration, idempotent result replay
and future-schema rejection. It does not call a real provider, MCP server, Amazon,
Lingxing, Feishu, SellerSprite, ERP or production write path.

## Phase 9 SellerSprite and Listing read-only facade

Phase 9 uses a separate `IVYEA_OPS_DATA_DIR/ivyea_business.sqlite3` (schema version 1)
for pairing, import history, Listing query provenance and business audit. It does not
reuse the runtime, knowledge or MCP databases. The store uses WAL, `busy_timeout=10000`,
`BEGIN IMMEDIATE`, mode `0600`, integrity/schema checks and owner plus optional
`x-ivyea-session` filters. Raw pairing tokens are never stored; only SHA-256 hashes are
persisted. `node/business-process-probe.mjs` exercises restart persistence, duplicate
pair/import rejection, owner/session isolation, 0600 permissions, corrupt JSON/SQLite
and future-schema rejection.

When `SELLERSPRITE_BROWSER_ENABLED` is true, Node handles the following authenticated
or token-only routes locally:

| Route | Node behavior |
|---|---|
| `GET /v1/sellersprite-browser/status` | Reports enabled/read-only/manual-trigger-only status and credential/storage/API flags |
| `POST /v1/sellersprite-browser/pair` | Creates a 5-minute, one-use pairing for `asin`, `category` or `keyword` |
| `OPTIONS, POST /v1/sellersprite-browser/ingest` | SellerSprite-origin visible `title`/`url`/`text`/`tables` only; token-only POST with CORS and 2 MiB body limit |
| `POST /v1/sellersprite-browser/upload` | In-memory user-selected CSV/JSON/XLSX parsing; 20 MiB file, 1000-row and bounded ZIP/XML limits |
| `GET /v1/sellersprite-browser/imports[/{id}]` | Owner/session-scoped normalized import history; original text is not persisted |
| `POST /v1/sellersprite-browser/pair/{id}/revoke` | Revokes an unused pairing with authenticated owner/session checks |
| `GET /v1/listing/publish/capability` | Reports verified official read/write contract while execution remains unavailable |
| `POST /v1/listing/publish/products/search` | Fixture-only opaque product attributes and stable summary; query ID only after identity match |
| `POST /v1/listing/publish/product-type` | Fixture-only validated JSON Schema and summary; invalid schema returns `invalid_schema` |
| `POST /v1/listing/publish/erp-evidence` | Fixture-only review-safe ERP projection; complete identity match only; candidate-only |
| `GET /v1/listing/publish/stores` | Fixture-only store read; no ERP transport |
| `POST /v1/listing/publish/preview` | Candidate mapping only; `official_request=null` and write gate remains false |

The bridge rejects non-SellerSprite Origin/URL, URL credentials/query/hash, unknown DOM
fields, sensitive field names, malformed schema, path traversal, over-size text/files,
more than 1000 rows, expired/revoked/used pairings and per-user rate-limit violations.
It never reads Downloads, cookies, browser storage or tokens, starts a plugin/background
browser, performs network API proxying, or calls SellerSprite/Amazon/Lingxing/ERP. Fixture
objects are injected through `createServer({listingFixtures})` only for local tests; no
production transport is implemented.

## Phase 11 Amazon, LingXing and operations read-only facade

Phase 11 adds a provider-neutral fixture-only read facade after reviewing the real FastAPI
routers/services, frontend API clients and capability registry. Node handles these `/v1`
paths locally when an explicitly scoped fixture is supplied:

| Capability | Node route | Original sidecar route | Scope |
|---|---|---|---|
| `lingxing.status` / `accounts` / `datasets` | `GET /v1/lingxing/status`, `/accounts`, `/datasets` | `GET /api/lingxing/status`, `/accounts`, `/datasets` | admin |
| `lingxing.read` | `POST /v1/lingxing/read/{dataset}` | `POST /api/lingxing/read/{dataset}` | admin |
| `store.inventory` / `store.profit` | `GET /v1/store/inventory`, `/profit` | `GET /api/store/inventory`, `/profit` | admin |
| `cockpit.promotions` / `ads` / `ads_hourly` / `status` | `GET /v1/cockpit/promotions`, `/ads`, `/ads/hourly`, `/status` | same `/api/cockpit/*` paths | admin |
| `asin.detail` | `GET /v1/asin/{asin}` | `GET /api/asin/{asin}` | authenticated |
| `asin.inspect` | `POST /v1/amazon/asin/inspect` | `POST /api/amazon/asin/inspect` | authenticated, R1 format stub |
| capability catalog | `GET /v1/business/capabilities` | Node metadata only | authenticated |

The LingXing read dataset allowlist is deliberately bounded to `sellers`, `fba_stock`,
`asin_profit`, `product_performance`, `sp_campaign_report`, `sp_campaign_hour`,
`promo_coupon`, `promo_seckill`, `promo_manage`, `promo_vip_discount` and `promo_listing`.
The adapter preserves the source response fields and adds `capability`, `surface=read`, an
opaque deterministic SHA-256 `query_id`, and provenance with runtime/source/fixture/sidecar
path/query/scope. Empty arrays remain valid results. A non-empty stale value or errors array/object
is returned as HTTP 200 with an explicit `data_gap`; it is not converted into fabricated success.

The default `FixtureReadonlyTransport` never makes network calls. Missing or foreign-scoped
fixtures return `503 sidecar_required`; a non-fixture transport is rejected. The facade reuses
Node auth, admin and Origin gates, owner/session isolation, redaction and business audit. Default
limits are a 256 KiB request body, 5000 recursive response rows, 512 KiB serialized response,
30-second timeout and 60 requests per owner/session/capability per 60 seconds. Failure mappings
are `504 upstream_timeout`, `429 upstream_rate_limited`, `403 upstream_forbidden`,
`502 incomplete_payload/upstream_failed` and `413` for body/row/response limits. The capability
catalog and `/v1/health` explicitly describe this as `fixture_only` and keep the FastAPI path as
the boundary when a fixture is absent.

This does not enable real Amazon, LingXing, ERP, supplier or production MCP traffic. LingXing
probe/account mutation/operate/optimizer/automation, cockpit adjustment/sync, Amazon audit/listing
jobs, inventory/order updates, Listing publish, ERP product publish and automation remain
sidecar-owned or unsupported. Phase 9 remains unchanged: SellerSprite is disabled by default and
only accepts user-triggered visible DOM/CSV/JSON/XLSX read-only import without cookies/browser
storage/tokens/API proxy; `LISTING_PUBLISH_EXECUTION_ENABLED` stays fail-closed and ERP evidence
remains candidate-only preview. See [ADR-0100](../decisions/0100-node-phase-ten-amazon-lingxing-erp-readonly-boundary.md).

## Phase 13 provider transport and model configuration

Phase 13 adds a bounded Node-native model surface after the Phase 5/6 runtime and Phase 12
settings-effect ledger. The Node catalog contains only `fixture`, `deepseek`, `openai`, and
`openai-compatible`; it does not claim full IvyeaAgent provider parity. The model surface is:

- `GET /v1/model/providers` and `GET /v1/model/providers/{provider_id}/models` require an
  authenticated session and return safe catalog metadata. The listed OpenRouter, SiliconFlow,
  DashScope, Zhipu, coding, Groq, Together, Xiaomi and Kimi providers remain explicit
  `501 sidecar_required` capabilities rather than fake Node implementations.
- `GET /v1/model/status` and `GET /v1/model/health` require an authenticated session and expose
  only provider/model availability, reason, external opt-in state, key status/source, header
  names, timeout/retry controls and boolean capabilities. They never expose an API key,
  `Authorization`, settings secret or upstream response body.
- `POST /v1/model/configure` requires an administrator session and an allowed Origin. It accepts
  controlled provider/model/base URL/key or `env:NAME` key reference, safe custom headers,
  external opt-in and bounded timeout/retry fields. It persists through the Phase 12 settings
  effect ledger and reports the `ivyea_agent.sync_model` result as `sidecar_required` unless an
  explicit fixture adapter was injected; it does not start a process or call IvyeaAgent.

DeepSeek, OpenAI and OpenAI-compatible adapters use Chat Completions JSON and SSE. JSON response
shape errors, malformed SSE frames, upstream SSE error payloads, HTTP auth/404/other 4xx,
429/5xx, network failures, timeout and caller cancellation have distinct safe classifications.
Only 429/5xx/network attempts can retry, with bounded backoff; cancellation aborts the attempt and
never enters a later retry. Streaming preserves token text, indexed tool-call aggregation,
`usage` and `finish_reason` as provider meta/runtime durable-live events. External transport is
disabled by default and requires `IVYEA_AGENT_EXTERNAL_ENABLED=1|true|yes|on`; fixture/mock is
always offline. All tests and the process probe use mock fetches or a localhost fixture server,
never a real model or business service.

This phase leaves `/api/ivyea-agent/*`, real IvyeaAgent catalog/auth/configuration and vision
flows, semantic knowledge, Amazon/LingXing/ERP transports and writes, production MCP, Feishu/SIF,
SellerSprite API/browser storage and Listing publish on the FastAPI sidecar boundary. The existing
safety contract is unchanged: `SELLERSPRITE_BROWSER_ENABLED` defaults to false and accepts only
user-triggered visible DOM/CSV/JSON/XLSX read-only import without Cookie/localStorage/
sessionStorage/token access or SellerSprite API proxy; `LISTING_PUBLISH_EXECUTION_ENABLED` stays
fail-closed, `product/publish` is never called, and ERP listing evidence remains
`candidate_only_preview`. See [ADR-0102](../decisions/0102-node-phase-thirteen-provider-transport-model-configuration.md).

## Phase 14 native knowledge parser, hybrid retrieval and advanced memory

Phase 14 adds a bounded Node-native knowledge boundary on the existing
`ivyea_knowledge.sqlite3`; it does not remove the FastAPI sidecar or claim full
IvyeaAgent parity. `node/knowledge-native.mjs` adds durable document/chunk/upload,
governance/audit and memory metadata tables through the existing KnowledgeStore
connection. The store keeps schema version 1, WAL, `busy_timeout=10000`,
`BEGIN IMMEDIATE`, integrity/future-schema guards and `0600` permissions.

The parser allowlist is deliberately explicit:

- Plain text, Markdown, JSON, JSONL, CSV, TSV, HTML and common code extensions are parsed by Node.
- DOCX, XLSX and PPTX use a bounded built-in ZIP local-entry reader and Node zlib; no model, network or new runtime dependency is needed.
- PDF, DOC, XLS, PPT, ODT, ODS, ODP, RTF and unknown formats return `status=unsupported`, `delegation=fastapi_sidecar` and warnings. They are never converted to empty content or reported as successfully indexed.
- Inputs over 25 MiB, malformed JSON/JSONL/CSV/office archives, unsafe paths and invalid metadata fail closed with an explicit parser error.

Native upload accepts the frontend multipart contract (`file`, `title`, `id`,
`source_url`, `source_type`, `license`, `tags`, `confirm`, `rebuild`) and a JSON/base64
fixture form. Original uploads are stored under `knowledge-uploads` with mode
`0600`. Confirmed ingest persists metadata, versions, approximately 1,200-character
chunks with overlap, review/publication state, index status, audit/governance events
and idempotency keys. Local routes cover retrieval status/embeddings/search/sync,
knowledge upload/uploads/apply/import-directory/files/file/search/reindex,
governance/changes/reviews/review/rollback/delete, and advanced memory episodes,
reflect and prune; unimplemented remote/full IvyeaAgent operations keep an explicit
`501 sidecar_required` boundary.

The default embedding backend is offline `node-local-deterministic`: token hashes
from SHA-256 form a normalized 32-dimensional vector persisted with each chunk.
Ranking is deterministic `0.65 * lexical + 0.35 * cosine semantic`, with filters,
top-k, scores and provenance. For compatibility, the legacy capability still reports
`backend=node-sqlite-lexical` and `ranking=deterministic_lexical`; native status and
provenance additionally identify the hybrid ranking mode, embedding backend,
parser/version, document/chunk/version and review/publication state. Real embedding
or provider calls require an explicit opt-in and are never used by tests or process
probes.

Memory keeps the existing frontend-compatible facts/preferences/summaries entries
and versions, while adding deterministic episodes, redacted audit metadata,
conflict markers and expiry. Contradictory writes in the same owner/tenant/session/
name/category retain the latest value but mark it uncertain with conflict provenance;
future `valid_from` values are inactive, expired `valid_until` values are excluded,
and prune supports dry-run. Native documents, legacy shadow cards, uploads and
memory are filtered by owner/tenant/session before retrieval or chat injection, and
snippets/episodes/audit/context redact bearer/key/token/password/secret/cookie/
session/JWT-shaped values. Unsafe `/v1` mutations use the same authenticated Origin
gate as other Node writes.

Phase 14 does not migrate real provider embeddings, full IvyeaAgent governance,
watchlists/evidence, vision, Amazon, LingXing, ERP, MCP, Feishu, SIF, SellerSprite or
production writes. Keep `Dockerfile.fastapi`, Python requirements and the IvyeaAgent
runtime for those paths. The unchanged safety contract requires
`SELLERSPRITE_BROWSER_ENABLED=false` by default with no Cookie/localStorage/
sessionStorage/token access or SellerSprite API proxy;
`LISTING_PUBLISH_EXECUTION_ENABLED=false` never calls `product/publish`; ERP listing
evidence remains `candidate_only_preview`.

Phase 14 verification uses `node/phase14.test.mjs`,
`node/phase14-process-probe.mjs`, `pnpm test`, `pnpm run lint` and
`pnpm run test:process`. Python pytest, Docker and browser/CDP checks remain
separate environment-dependent checks and are not represented as passed when the
host lacks those services.

## Phase 15 IvyeaAgent compatibility core

Phase 15 adds a deliberately bounded compatibility core to the Node edge. It does not replace the
FastAPI IvyeaAgent bridge and its bootstrap, manifest, skills, file extraction, service control,
authentication and Feishu/Amazon configuration implementations. The Node responses advertise
`api_version=v1`, `compatibility_version=15.0.0`, `schema_version=1`, `complete=false` and
`not_complete=true`; `provider` is `fixture-only`, `source` is `node_fixture`, and the manifest
lists the FastAPI sidecar delegation explicitly.

The Node-native surface is:

- `GET /v1/system/bootstrap` and `GET /v1/manifest` report local capabilities, safety metadata,
  version compatibility and the sidecar boundary.
- `GET /v1/skills`, `GET /v1/skills/search`, and skill selection/enable/disable routes use only the
  fixed repository fixture `node/fixtures/ivyea-agent-skills.json`. Records carry version,
  capabilities, source, trust and `trust_boundary=builtin_fixture_only`; they are never executed,
  installed, fetched or interpreted as commands.
- `/v1/files/*` uses generated UUID opaque ids and an independent
  `IVYEA_OPS_DATA_DIR/ivyea_compat.sqlite3`. It accepts controlled JSON/base64, multipart or raw
  uploads, caps files at 10 MiB and requests at 16 MiB, limits new uploads to 30 per owner/minute,
  rejects sensitive/path-like names and unsupported types, writes files atomically with mode `0600`
  under mode `0700` owner directories, and checks realpath containment plus every parent for
  symlinks on read/download/delete. Metadata never exposes a local path; owner/session filters,
  status, cleanup and idempotent replay are durable. Text files are locally readable; PDF, legacy
  Office, ODF, RTF, images and binary parsing return `501 sidecar_required` while controlled download
  remains available.
- `/v1/system/service/status|health|config|logs` reports only local Node checks. `start`, `stop`,
  `restart` and `autostart` return `501 sidecar_required` with `executed=false`, `plan_only=true`
  and `fail_closed=true`; Node never starts an agent, Hermes, child process, systemctl or production
  service.
- `/v1/auth/*`, `/v1/config/feishu*` and `/v1/config/amazon*` reuse RuntimeService's authenticated
  principal, administrator and Origin/CSRF gates. They return only fixed provider/delegation or
  redacted configured/value-set state, never OAuth tokens or raw settings secrets, and do not create
  a second auth/config encryption store.

Deployment must keep `Dockerfile.fastapi`, `server/requirements.txt` and the IvyeaAgent dependency
for the sidecar-owned real OAuth, remote skills, unsupported parsing, process control, Feishu/Amazon
actions, complete governance and other business routes. The existing safety contract remains in
force: `SELLERSPRITE_BROWSER_ENABLED=false`, no Cookie/localStorage/sessionStorage/token access or
SellerSprite API proxy, `LISTING_PUBLISH_EXECUTION_ENABLED=false`, no `product/publish`, and ERP
listing evidence only `candidate_only_preview`. Phase 15 tests and probes use temporary data and
fixtures only; they do not contact external networks or production services.

## Phase 16 native MCP transport and business tool registry

Phase 16 adds a bounded native MCP transport boundary to the existing Node runtime. `POST /v1/mcp/rpc` speaks MCP JSON-RPC `2025-06-18` (`initialize`, `ping`, notifications, `tools/list`, and `tools/call`) and reports `ivyea-ops` server info. Stdio is a stream adapter over caller-supplied readable/writable streams; Streamable HTTP uses only an injected fixture `fetchImpl`; the parser accepts JSON, chunked SSE, and line-delimited JSON with bounded frame size/count. Node never reads `mcp.json`, starts an arbitrary stdio command, or silently reuses the FastAPI production MCP client.

The default is fixture-only. Set `IVYEA_MCP_EXTERNAL_ENABLED=1` (or `true`, `yes`, `on`) only in a deliberately controlled deployment before registering an external transport; otherwise it returns `external_transport_disabled` and no network request is attempted. The registry extends the existing `ivyea_mcp.sqlite3` catalog with `builtin_fixture`/`trusted`/`untrusted` trust, `none`/`owner`/`owner_session` isolation, approval callbacks, schema validation, timeout, AbortSignal cancellation, bounded retry, global/per-principal concurrency limits, scoped idempotency replay and redacted durable audit.

The native business registry exposes only read adapters for Amazon ASIN inspect/detail, LingXing status/accounts/datasets/read, inventory/profit, cockpit, Listing stores/product/type/ERP evidence/preview/capability and SellerSprite visible-DOM evidence. Adapters reuse the Phase 9/11 facades and preserve `query_id`, `provenance`, `data_gap`, `identity_mismatches`, `sidecar_required` and `candidate_only_preview`; missing fixtures are not presented as production data. Listing publish is not registered and `LISTING_PUBLISH_EXECUTION_ENABLED=false` remains fail-closed. SellerSprite remains `SELLERSPRITE_BROWSER_ENABLED=false` by default, with no Cookie/localStorage/sessionStorage/token access and no SellerSprite API proxy; real `/api/mcp`, IvyeaAgent ops-tools, external business transports and all writes remain FastAPI sidecar-owned.

Phase 16 verification uses `node/phase16.test.mjs`, `node/phase16-process-probe.mjs`, `pnpm test`, `pnpm run lint`, `pnpm run test:process`, `pnpm run typecheck`, `pnpm build` and `python3 -m compileall -q server`. These tests use temporary data, injected fixtures and local child processes only; they do not contact real MCP, Amazon, LingXing, ERP, Feishu, SIF, SellerSprite or production services. This is not a complete IvyeaAgent or full Node migration; retain `Dockerfile.fastapi`, Python requirements, IvyeaAgent dependencies and the sidecar for all delegated routes.

## Phase 17 durable background jobs, automation and progress

Phase 17 adds a bounded Node-native background execution slice without removing the FastAPI sidecar. `IVYEA_OPS_DATA_DIR/background_jobs.sqlite3` is an independent schema-versioned SQLite database with WAL, transactions, integrity/schema checks and redacted audit. It stores job definitions, runs, attempts, durable events and retention metadata, including owner/tenant/session, idempotency key, status, progress, result/error, lease, retry/backoff, timeout and created/started/finished timestamps. It does not modify or double-write `ivyea_runtime.sqlite3`, Python `jobs.sqlite3`, `schedules.sqlite3` or the insight job directory.

The local Node surface is:

- `GET/POST /v1/jobs`, `GET /v1/jobs/{id}` and `GET /v1/jobs/{id}/events` for owner-scoped run listing, creation, detail and durable progress replay/live SSE;
- `POST /v1/jobs/{id}/cancel` and `POST /v1/jobs/{id}/resume` for explicit cancellation and recovery;
- `GET/POST /v1/automations`, `GET/PATCH/DELETE /v1/automations/{id}`, `GET /v1/automations/{id}/runs` and POST run/trigger/enable/disable/pause/resume routes for definition lifecycle;
- `POST /v1/reports` and `POST /v1/insight/jobs` as explicit delegation facades that create a data-gap/`sidecar_required` run instead of fabricating a report.

Definitions accept manual, interval, five-field local-time cron/scheduled, record, event and webhook trigger metadata. The scheduler records next-run and misfire policy (`fire_once`, `skip`, `catch_up`); the worker uses unref timers, transactional lease claims, definition concurrency policy (`queue`, `skip`, `allow`), bounded retry/backoff, AbortController timeout/cancel, startup stale-run recovery and redacted audit. SSE uses the existing runtime-compatible `event/data/seq/terminal` envelope and replays events written before publication. Owner/tenant/session scope is derived from the authenticated principal; non-admin mismatches return 404 rather than exposing another owner’s job.

The default adapter set is local-only: `fixture.echo`, `fixture.progress`, `fixture.fail`, `fixture.sleep`, `fixture.redact`, plus explicitly injected fixture handlers in tests. No shell or arbitrary child-process execution path is present. `IVYEA_BACKGROUND_JOBS_EXTERNAL_ENABLED=1|true|yes|on` is a required opt-in for a controlled external adapter, not a networking shortcut; a real adapter must also be explicitly registered, satisfy approval/policy and fail closed when unavailable. Amazon, LingXing, ERP, SellerSprite, Feishu, SIF, MCP, report and insight capabilities not owned by this Node slice finish as `delegated`/`sidecar_required`/data-gap. The old `/api/automation`, `/api/schedules` and `/api/insight` paths remain FastAPI-owned; without `IVYEA_OPS_BACKEND_URL` they return a clear `sidecar_required`/503 response.

The Phase 17 safety contract remains fail-closed: `SELLERSPRITE_BROWSER_ENABLED=false`, no Cookie/localStorage/sessionStorage/token access, no plugin and no SellerSprite API proxy; `LISTING_PUBLISH_EXECUTION_ENABLED=false`, no `product/publish`, and ERP listing evidence is `candidate_only_preview`. Verification uses temporary directories, deterministic clocks, fixture/mock adapters and local child processes only; it does not contact real agents, Hermes, MCP, Feishu, Amazon, LingXing, ERP, SellerSprite or production write APIs. This is not a complete IvyeaAgent or full Node migration, so retain `Dockerfile.fastapi`, `server/requirements.txt`, IvyeaAgent dependencies and a configured FastAPI sidecar for delegated capabilities.

## Phase 18 terminal, process and streaming boundary

Phase 18 adds an offline, fixture-only terminal/process slice without replacing the FastAPI terminal or agent-console ownership. The Node runtime persists `IVYEA_OPS_DATA_DIR/terminal_runtime.sqlite3` independently, with schema version 1, WAL/transaction checks, durable session/process/event/history/audit records, owner/tenant isolation, approval state, exit code/signal, timestamps, output preview and startup orphan recovery. The service defaults to four concurrent processes, 32 sessions per owner/tenant, a 60-second runtime limit, 256 KiB output per process and 30-minute idle cleanup; these are implementation defaults and request-level bounds, not new public environment variables.

The native routes are `/v1/terminal/sessions` and its history/events/process/audit/input/resize/approve/close operations, `/v1/processes` lifecycle operations, `POST /v1/cli/parse`, SSE at `/v1/terminal/sessions/:id/events`, and WebSocket upgrade at `/v1/terminal/sessions/:id/ws`. SSE emits named event/data frames, connection and heartbeat comments, `from=seq` replay and closes a subscriber that exceeds its bounded queue. WebSocket accepts masked client text frames, handles input/resize/ping/close, emits output/exit/error/system/pong messages and releases clients when the runtime closes. Durable rows are written before subscriber notification so reconnect/replay does not report a disconnected fixture as successful.

Only `fixture.echo`, `fixture.progress`, `fixture.sleep` and `fixture.fail` are executable. Node has no arbitrary shell, PTY or `child_process` path: cwd must be `fixture://workspace`, env must be empty, pid is fixed at zero and the CLI facade only parses controlled JSONL/event input with secret redaction. Approval, timeout, cancel, stop/kill/restart, output truncation, concurrency/session limits and idle/orphan cleanup are explicit state transitions. Real `/api/terminal/*`, `/api/agent-cli/*`, FastAPI PTY, IvyeaAgent/Hermes CLI and agent console remain sidecar-owned; real CLI routes return `503 sidecar_required` with `delegation=fastapi_sidecar` when they are not equivalently migrated.

Keep `Dockerfile.fastapi`, `server/requirements.txt`, IvyeaAgent dependencies and a configured sidecar in deployments that need the real terminal, PTY or CLI. Phase 18 verification is offline and fixture-based; it does not start Docker, browsers, agents, Hermes, MCP, Feishu, Amazon, LingXing, ERP, SellerSprite or production services. The SellerSprite and Listing contracts remain fail-closed: no browser credential/API access, no `product/publish`, and ERP listing evidence stays `candidate_only_preview`. This is not a complete IvyeaAgent or full Node migration.

## Phase 19 media, exports and desktop compatibility

Phase 19 adds a separate `media_exports.sqlite3` and `media-export-files/` root. Keep both on the same persistent, SQLite-locking volume as the Node data directory; do not place them in the client build or expose the root through nginx. `media_exports.sqlite3` is intentionally separate from Phase 15 `ivyea_compat.sqlite3`, Phase 17 `background_jobs.sqlite3`, Phase 18 `terminal_runtime.sqlite3` and FastAPI media/report stores. The Node image exposes only UUID opaque file/artifact IDs and safe API URLs, never a filesystem path.

The native media contract is bounded and offline: 10 MiB per file, 16 MiB request, 512 KiB text preview, 5,000 rows/100 columns for text tables, 30 uploads per owner per minute, 100 files/64 MiB per owner, 512 MiB total and seven-day TTL. Uploads use MIME/extension checks, safe basenames, `0600` O_EXCL temporary files, atomic rename, root/realpath/symlink confinement and owner/tenant/session scope. ZIP files are inspected in the central directory only; unsafe entries, more than 1,000 entries, more than 100 MiB uncompressed or a ratio above 1,000 are rejected without extraction. Range downloads set `Content-Range`, `Content-Length`, `Accept-Ranges`, `application/octet-stream`, `nosniff`, `no-store` and attachment disposition.

Node can natively provide text/JSON/CSV/Markdown/HTML metadata, image-header metadata and CSV/JSON/MD/Markdown/HTML exports with columns, pagination, UTF-8/BOM, escaping, recursive sensitive-field redaction and bounded output. Direct exports use `/v1/exports`; long exports use `/v1/exports/jobs` and the existing durable job/progress/cancel/resume machinery, then persist an opaque artifact in the media store. Cancellation and timeout are terminal failure states and cannot produce a successful artifact. XLSX, PDF, PPTX, PSD, deliverable/brief, complex Office parsing, ffmpeg audio/video processing, thumbnails and Chrome report rendering return explicit `503 sidecar_required`/unsupported responses; Node does not create fake Office/PDF files or silently discard the original.

`/v1/desktop/*` and status-only `/v1/windows/*` routes are compatibility probes only. Capabilities/status/plan return `complete=false`, `plan_only=true`, `executed=false`, `fail_closed=true`, `sidecar_required=true`, `platform_update_supported=false`, and `child_process/shell/powershell/browser/updater/external_network=false`; plan details redact token/secret/password/cookie/API-key/localStorage/sessionStorage/private-key fields. The Node image never launches a desktop app, Windows service, Shell, PowerShell, browser, updater, child process or production setup command. Real setup/update, Windows installer/updater, desktop control, ffmpeg, Chrome and Python Office/PSD/report builders remain FastAPI sidecar-owned.

The manifest and health boundary lists Amazon/LingXing/ERP as fixture-only read facades with real transport delegated to FastAPI, Feishu/SIF as status/delegated, SellerSprite as browser/credential/API-proxy disabled, and Listing publish as disabled with `candidate_only_preview` ERP evidence. Deployments that need those real operations must retain `Dockerfile.fastapi`, `server/requirements.txt`, IvyeaAgent dependencies and a private `IVYEA_OPS_BACKEND_URL`; a Node-only SKG instance remains a partial compatibility slice with `complete=false`.

Phase 19 verification is offline: `pnpm run test:phase19`, `pnpm test`, `pnpm run lint`, `pnpm run test:process`, `pnpm run typecheck`, `pnpm build`, `python3 -m compileall -q server` and `git diff --check`. Tests use temporary directories, deterministic fixtures/mocks and localhost child-process probes; they do not log in to or call real IvyeaAgent, Hermes, MCP, Feishu, Amazon, LingXing, ERP, SellerSprite or production write APIs.

## Phase 20 settings effects, relay and data-source delegation

Phase 20 keeps the settings effect ledger on the persistent `IVYEA_OPS_DATA_DIR` volume. `ivyea_settings_effects.sqlite3` is schema version 2 and is separate from `hub_settings.json`, `connections_state.json`, runtime stores and the FastAPI settings store. The runtime performs an integrity check, migrates a legacy version 1 ledger by adding only the redacted `settings_json` column, and rejects a future schema. Backups must recognize schema 2; keep the ledger and `.ivyea-settings-effects.lock` on a filesystem that supports SQLite WAL and atomic exclusive lock creation.

The action registry contains `hermes.sync_config`, `ivyea_agent.sync_model`, `sif.schedule_sync`, `feishu.sync_settings`, `data_sources.sync_relay`, `amazon.sync_config` and `lingxing.sync_config`. Every action defaults to `status=sidecar_required`, `boundary=fastapi_sidecar`, and `real_side_effects=false`. Node does not write Hermes or IvyeaAgent files, register external MCP/relay entries, call Feishu/Amazon/LingXing services, launch agents, or start child processes. The plan/apply/status/rollback endpoints remain admin-only and unsafe mutations require the configured Origin/CSRF guard; owner, expected version, idempotency, audit, redaction and the O_EXCL mutation lock are shared across settings and relay operations.

A deployment may inject `settingsEffectAdapters` only through an explicit server/test construction path for a controlled local fixture. Fixture adapters receive redacted values and metadata, never raw API keys, tokens, OAuth values, webhook secrets or custom-source header credentials. Pure sidecar plans remain `sidecar_required`; completed fixture plans are `completed`; mixed fixture/sidecar plans are `partial`; a fixture failure in a mixed plan is `partial_failed`. Rollback reports the actual adapter result and returns `rollback_failed` or `rollback_unsupported` when a safe rollback is not available. `GET /api/settings/effects/capabilities`, `/v1/health` and `/v1/manifest` expose the schema and boundary; public manifest views omit dependency names and continue to report `complete=false`.

Custom data-source save/delete still updates the encrypted local registry, then records `data_sources.sync_relay`. The default relay is an explicit FastAPI delegation with `writes_external_config=false`; it does not invoke `mcp-relay`, create a token, modify `~/.ivyea/mcp.json` or overwrite a user-owned entry. `POST /api/data-sources/autoconfig` and `/api/data-sources/remap` are offline by default: with no backend and no injected `dataSourceAdapters` fixture they return HTTP `503` with `error=sidecar_required`, `delegation=fastapi_sidecar`, `external_network=false` and a configuration hint. When `IVYEA_OPS_BACKEND_URL` is configured, the existing proxy forwards these routes to FastAPI. Only an explicitly injected fixture adapter runs locally, and its source/spec/report output is validated and redacted again before it reaches the client.

Do not treat the Phase 20 injection hooks as production transport configuration or add them as public environment variables. A real deployment that needs Hermes reload, IvyeaAgent service/auth/configuration, Feishu bridge actions, Amazon credentials/profiles, LingXing OpenAPI/MCP, connections deep health, or custom-source autoconfiguration/remapping must retain `Dockerfile.fastapi`, `server/requirements.txt`, IvyeaAgent dependencies, the original credentials boundary and a private, authenticated `IVYEA_OPS_BACKEND_URL`. Node still exposes only the compatibility status/delegation surface for those operations; it does not claim the sidecar work as native.

The safety limits remain fixed: Amazon/LingXing/ERP are read-only fixture/provenance/query/data-gap surfaces; `SELLERSPRITE_BROWSER_ENABLED=false` means no browser storage, Cookie, token, plugin or SellerSprite API proxy; `LISTING_PUBLISH_EXECUTION_ENABLED=false` means no `product/publish`, and ERP listing evidence remains `candidate_only_preview`. Phase 20 verification uses temporary data directories, SQLite fixtures, mock adapters and localhost-only probes. It does not contact real Hermes, IvyeaAgent, MCP, Feishu, Amazon, LingXing, ERP or SellerSprite services, and it does not perform production writes. This is a partial compatibility slice, not a complete IvyeaAgent or full Node migration; keep `complete=false`.

## What the Node process serves locally

With no sidecar, these routes are handled locally after authentication:

| Route | Node behavior |
|---|---|
| `POST /api/auth/login` | Admin or active registered-user login; sets the compatible session cookie |
| `POST /api/auth/register` | Creates a pending registered user in `users.sqlite3` |
| `POST /api/auth/logout` | Clears the session cookie |
| `GET /api/auth/me` | Revalidates the cookie and active registered-user row |
| `GET /api/auth/verify` | Returns `204` for a valid session |
| `GET /api/health` | Returns the local SKG readiness response |
| `GET /api/settings` | Admin-only redacted settings response and secret-key names |
| `PATCH /api/settings` | Admin-only settings persistence with AES-GCM/atomic rename plus versioned, redacted side-effect plan metadata; real effects default to explicit `sidecar_required` |
| `POST /api/settings/effects/plan` | Admin-only known-action planner; unknown action fails closed; no external effect |
| `POST /api/settings/effects/apply` | Admin-only fixture adapter apply or explicit sidecar delegation; no default network/process side effect |
| `GET /api/settings/effects/status` | Admin-only redacted durable plan/event status |
| `POST /api/settings/effects/rollback` | Admin-only fixture rollback or explicit unsupported result |
| `POST /api/admin/backup` | Admin-only atomic Node-native ZIP backup outside the data directory |
| `GET /api/admin/backups` | Admin-only backup listing with manifest validity summary and no secrets |
| `POST /api/admin/restore` | Admin-only dry-run or confirmed staging/atomic restore with health-check rollback |
| `GET /v1/model/providers` | Authenticated Node-native model catalog with safe active metadata and explicit FastAPI sidecar provider list |
| `GET /v1/model/providers/{provider_id}/models` | Authenticated Node model list; unsupported IvyeaAgent providers return `501 sidecar_required` |
| `GET /v1/model/status` / `GET /v1/model/health` | Authenticated safe model health/status; key values and upstream bodies are never returned |
| `POST /v1/model/configure` | Admin + Origin guarded model settings write through the Phase 12 effect ledger; default sync result is `sidecar_required` |
| `GET /api/connections/sources` | Login-only built-in/custom source catalog from local cache files; `checking` is always `[]` |
| `GET /api/data-sources` | Returns redacted custom-source registrations, capabilities, surfaces, and requirements |
| `GET /api/data-sources/configured` | Returns configured Sorftime/SellerSprite and capability-matching custom sources; invalid surface is `400` |
| `POST /api/data-sources` | Admin-only local custom-source save/update; nested auth/header credentials are encrypted, blank updates retain stored values, response is redacted |
| `DELETE /api/data-sources/{slug}` | Admin-only local custom-source delete; missing slug is `404`, success is `{ok:true}` |
| `POST /api/data-sources/probe` | Admin-only local MCP `tools/list`; JSON/SSE/session/auth compatible; network or JSON-RPC failures are HTTP 200 business failures |
| `POST /api/data-sources/test` | Admin-only provider-neutral fixture-compatible test; validation is `400`, supplier/network failure is `{ok:false,errors,result:null}` |
| `POST /api/data-sources/oauth/start` | Admin-only HTTPS OAuth discovery, dynamic registration and PKCE start; callback origin must be a safe root |
| `GET /api/data-sources/oauth/status` | Admin-only redacted OAuth status; never returns access/refresh tokens or client secrets |
| `GET /api/data-sources/oauth/callback` | Admin-only escaped callback HTML and same-origin `postMessage`; pending state is single-use and user-bound |
| `POST /api/data-sources/oauth/logout` | Admin-only local deletion of the encrypted OAuth token record |

The phase-two read routes only read local `hub_settings.json`,
`connections_state.json`, and optional `IVYEA_HOME/mcp.json` server names. They do
not execute MCP commands, return MCP URL/Authorization/env secrets, make external
HTTP calls, or start the FastAPI stale-cache refresh. The phase-four probe/test
routes are the deliberate exception: they call the configured custom MCP endpoint
with the submitted credentials and must be treated as an admin-only outbound
network capability.

## Explicit FastAPI compatibility boundary

The following remain FastAPI paths in this phase:

- the real Python side effects that follow a settings patch (Hermes, IvyeaAgent,
  SIF and Feishu synchronization), relay/MCP configuration, settings probes and
  actions, and any effect not explicitly supplied as a Node fixture adapter; the
  Node effect facade records `sidecar_required` rather than claiming success;
- `/api/setup/status`, admin user-management and approval paths, and any backup
  behavior outside the Node-native admin facade;
- `GET /api/connections`, source-health, and connection checks;
- `POST /api/data-sources/autoconfig` and `/api/data-sources/remap`, the
  `/api/mcp` JSON-RPC handler, all other settings probes/actions and all other
  data-source actions; Node's data-source relay effect is a persisted
  `sidecar_required` delegation by default and does not replace these FastAPI
  capabilities;
- all other REST endpoints, SSE streams, business WebSockets, reports, store and
  Amazon/ERP paths, agents, terminal, media, background jobs, admin-management,
  desktop, and Windows entry points.

Non-GET requests to the four local read paths are deliberately not turned into a
local 405. They continue to the FastAPI proxy when configured, or return the
explicit no-sidecar 503. This preserves the existing write boundary and avoids
silently deleting a Python capability.

## Build and run locally

```bash
pnpm install --frozen-lockfile --ignore-workspace
pnpm build
IVYEA_OPS_SECRET=local-secret \
IVYEA_OPS_PASSWORD_HASH='$2b$...' \
HOST=127.0.0.1 PORT=3000 \
pnpm start
curl -fsS http://127.0.0.1:3000/api/health
```

The admin password hash must be a bcrypt hash. A stored
`data/hub_settings.json` `password_hash` takes precedence over
`IVYEA_OPS_PASSWORD_HASH`, matching the Python runtime. Set `IVYEA_OPS_DATA_DIR`
to the persistent data directory when using a real installation; migration tests
use temporary fixture data.

The Node server can be deployed as a same-origin entry when a reachable FastAPI
service is provided:

```bash
IVYEA_OPS_BACKEND_URL=http://ivyea-ops-api:8001 \
IVYEA_OPS_SECRET='the-same-stable-secret' \
IVYEA_OPS_PASSWORD_HASH='$2b$...' \
IVYEA_OPS_DATA_DIR=/persistent/ivyea-data \
HOST=0.0.0.0 PORT=3000 pnpm start
```

For every unmigrated `/api/*` request, the Node server preserves the method, path,
query string, request body, cookies, authorization headers, and response
streaming. WebSocket upgrade requests under `/api/*` are tunneled to the same
sidecar URL. The local auth and phase-two GET routes stay local even when the
sidecar is configured, so the Node and Python implementations must share the
compatibility inputs above.

The FastAPI sidecar must run with `IVYEA_OPS_HOST=0.0.0.0` and expose its own
port, data directory, credentials, IvyeaAgent installation, Python dependencies,
CLI tools, and external API credentials. Keep the sidecar on a private network;
`IVYEA_OPS_BACKEND_URL` is a server-only environment variable and must not be put
in client-side build variables.

Without `IVYEA_OPS_BACKEND_URL`, the UI and health endpoint still start, the four
local Node slices remain usable with local fixture/configuration state, and
unmigrated business API calls return HTTP 503 with a diagnostic hint. The exact
phase-four probe/test routes can call a configured custom MCP endpoint, but
`autoconfig`/`remap`, the `/api/mcp` handler and all other business operations
still require the sidecar. An enabled custom source also does not create a relay config or token
without an explicit fixture adapter; the default HTTP route records
`data_sources.sync_relay` as `sidecar_required`. This prevents a Node-only
installation from publishing a dead MCP endpoint.

## Validation and safety

The current Phase 9 Node suite has fixture/integration tests for Phase 5-9 and uses
only temporary SQLite/data directories, bcrypt fixture hashes, redacted JSON, a
temporary MCP home, local HTTP sidecars, fake providers, explicit in-process fixture
tools and local MCP/OAuth fixtures or fetch mocks. `pnpm test` covers the HTTP
contract suite; `pnpm run test:process` runs runtime, knowledge, MCP and business
cross-process probes, including the Phase 9 business-store persistence, duplicate
pair/import, owner/session, 0600 and corruption/schema assertions;
`pnpm run lint` passes `node --check` for the runtime modules (`runtime-mcp-store`,
`runtime-mcp`, `runtime-provider`, `runtime-safety`, `runtime-store`,
`runtime-stream`, `runtime`), the settings-effect/backup facades and the existing
edge modules. The tests verify
provider JSON/SSE parsing and secret redaction, external-disabled no-fetch, streamed
tool-call delta aggregation, MCP schema/origin/auth/scope/read-write gates,
approval/question interrupts, multi-round tool-loop, durable tool events and
checkpoints, idempotent replay/retry boundaries, timeout/cancel behavior,
`/v1/health`/chat/stream/session/checkpoint contracts, ChatBody
attachments/continuation/persist behavior, disconnect background completion,
explicit cancel/abort, permission/question 404/409/resume state, fail-closed
sidecar/unknown tool execution, SellerSprite visible DOM/upload limits and one-use
pairing, Listing query/evidence/preview data-gap and candidate-only boundaries,
blocked publish/ERP routes, and the unchanged no-sidecar/autoconfig boundary.

A fresh isolated Node process probe uses a temporary `IVYEA_OPS_DATA_DIR`,
explicitly empty provider keys, and no `IVYEA_OPS_BACKEND_URL`: `/api/health`
returns 200, `/v1/health` returns 200 with `status=unavailable` and an explicit
provider-disabled/missing-key reason, local admin login returns 200, `/v1/chat`
returns 503 without text, real publish/ERP and legacy SellerSprite routes remain
501, and `/api/ivyea-agent/chat` returns the expected no-sidecar 503. The Phase 6
probe seeds a running task, exits without a final event, and recovers it from a
second Node process; the Phase 7 probe verifies concurrent knowledge writes,
owner/session isolation, 0600 and corruption/schema rejection; the Phase 9
business probe verifies persistent pairing/import/query data, duplicate one-use
consumption, owner/session filters, 0600, corrupt JSON/SQLite and future schema
fail-closed. The probes touch only localhost/temp files and do not log in to
Amazon, call a real store, write production data, invoke an external model/ERP
service, or contact a real supplier/MCP endpoint.

`python3 -m compileall -q server`, frontend typecheck, and production build
passed. The full Python test suite remains blocked here because Python 3.14 has
no installed `pytest` module. The Docker image build remains blocked because
the local Docker daemon's `/_ping` at
`/Users/lijiashuo/.docker/run/docker.sock` returns HTTP 500. The browser E2E
command cannot complete in this environment: `google-chrome` is absent from
PATH, and retrying with the installed macOS Google Chrome on
`HARNESS_PORT=5299` ends with `CDP socket closed`; neither limitation is treated
as a product failure.

## Phase 21 business readonly aliases and compatibility boundary

Phase 21 adds a bounded, fixture-only business read/catalog layer. A Node runtime intercepts the `/api` aliases only when its constructor receives an explicit `businessFixtures` or `businessTransport` injection; production environment variables do not turn this on. The aliases share the `/v1` route registry and `BusinessReadonlyAdapter` contract for normalization, required shapes, owner/tenant/session fixture scope, admin and Origin/CSRF gates, rate/timeout/AbortSignal and byte limits, redaction, audit, `query_id`, provenance and partial `data_gap` responses.

The covered aliases are LingXing audit/dashboard, insight kinds/options, market and playbook history, home watch/watch-snapshots/alerts, Amazon audit runners/sources and listing demo, plus the existing store/cockpit/ASIN readonly routes. History and home arrays remain raw HTTP arrays for the React clients. Query/provenance metadata is carried in `x-ivyea-query-id`, `x-ivyea-runtime=node-native` and JSON `x-ivyea-provenance` headers; MCP tools expose array results as an explicit `items/count/response_kind` wrapper. When no fixture transport is injected, the aliases are not intercepted: an authenticated FastAPI sidecar can proxy them, otherwise Node returns an explicit `503 sidecar_required`/`fastapi_sidecar` data gap.

The API client does not currently send `x-ivyea-session` by default. For these aliases only, Node derives a stable `api-<sha256>` session key from the authenticated principal tenant and owner, while an explicit header still wins. This keeps fixture scope and rate limiting stable without changing strict `/v1` session semantics. Admin-only LingXing audit/dashboard routes retain the existing administrator gate.

Reports/insight generation and download, market research and playbook generate SSE, home pulses/backfills/keyword collection, Amazon audit execution, LingXing probe/optimizer/automation/operate, Feishu/SIF adapters, real Amazon/LingXing/ERP/SellerSprite transports and all writes remain delegated, unsupported or `sidecar_required`. Listing publish remains disabled (`LISTING_PUBLISH_EXECUTION_ENABLED=false`), ERP listing evidence remains `candidate_only_preview`, SellerSprite browser/storage/cookie/token/API proxy remains disabled, and health/bootstrap/manifest continue to report `complete=false`. Keep `Dockerfile.fastapi`, `server/requirements.txt`, IvyeaAgent dependencies and the authenticated sidecar path for those operations; fixture injection is not a production transport configuration.

Phase 21 verification is offline/fixture-only. It uses temporary SQLite/data directories, mock fixtures, localhost-only backends and isolated Node child processes; it does not start real IvyeaAgent, Hermes, providers, Amazon, LingXing, ERP, Feishu, SIF, MCP, SellerSprite, browser, shell or production services.

## Phase 22 Insight fixture job facade

Phase 22 adds a bounded Insight lifecycle only when the Node server is constructed with an explicit `insightFixtures` object. This is a test/server-construction injection, not a production environment setting, and no environment variable enables it. Without the injection, Node does not intercept `/api/insight/*` or `/v1/insight/*`: a configured `IVYEA_OPS_BACKEND_URL` continues to proxy FastAPI, while a Node-only process returns the established `503 sidecar_required` response.

The injected facade preserves the FastAPI consumer shapes for kinds, options, estimate, job create/list/detail, cancel, delete, resume, `jobs/:id/events?from=N`, and `download?fmt=html|md|xlsx|json`. Create returns a bare job meta object, history remains a raw array, internal `succeeded` maps to client-visible `done`, and durable events are replayed from `background_jobs.sqlite3` after a restart. Origin/CSRF, owner/tenant/session scope, idempotency, redaction, audit, bounded request/result/download sizes, cancellation and terminal deletion rules remain active.

The local result is intentionally labeled `source=node_insight_fixture`, `fixture=true`, `external_transport=false`, and `data_gap.code=fixture_only`. HTML, Markdown and JSON are rendered only from a validated fixture document. XLSX is served only when the fixture supplies explicit bytes; otherwise the route returns `503 sidecar_required` and never creates a synthetic Office file. Real report/provider generation, market research and playbook generate SSE, Amazon/LingXing/ERP/Feishu/SIF transports, business writes and unmigrated IvyeaAgent routes remain FastAPI-sidecar/delegated/unsupported capabilities, and bootstrap/manifest continue to report `complete=false`. See [ADR-0111](../decisions/0111-node-phase-twenty-two-insight-fixture-job-lifecycle-boundary.md).

## Phase 23 market, playbook and Home fixture boundary

Phase 23 adds explicit `createServer`/`RuntimeService` construction hooks for `marketFixtures`, `playbookFixtures` and `homeFixtures`; no environment variable enables them and the default image remains offline. With matching fixtures, Node preserves the reviewed FastAPI/React contracts for market history/research/pulse/jobs/events/cancel/resume/download, playbook history/generate/jobs/events/cancel/resume/download, and bounded Home `pulse`, `category`, `category-result`, `market-series` and `keyword-pulse` reads. Direct market/playbook POST streams remain data-only SSE (`data: JSON` only) with the original `phase`, `progress`, `attempt`, `source`, `crosscheck`, `token`, `warn`, `error`, and `done` union; they do not emit generic named-event frames.

These jobs reuse `background_jobs.sqlite3` for durable definitions/runs/events/audit, progress, replay from `from=seq`, resume, cancel, timeout/error classification, idempotency and owner/tenant/session isolation. Fixture results and event metadata expose `provenance.fixture=true`, `external_transport=false`, `source=node_phase23_fixture` and `data_gap.code=fixture_only`; raw history arrays stay arrays and query/provenance/session metadata stays in the existing headers. Home watch mutations, backfills, live provider pulls and keyword extensions remain sidecar-owned. Generic report export/status/result-index routes, XLSX/PDF/PPTX without explicit sidecar artifacts, real providers/data sources, Amazon/LingXing/ERP/Feishu/SIF, business writes, SellerSprite, Listing publish, CLI/PTY/media/desktop and incomplete IvyeaAgent `/v1/*` paths remain delegated, unsupported or `503 sidecar_required`; `complete=false` remains required. See [ADR-0112](../decisions/0112-node-phase-twenty-three-market-playbook-home-fixture-boundary.md).

## Phase 24 result archive/index/read/native export boundary

Phase 24 adds an offline, fixture-only result lifecycle. The Node server takes ownership only when `resultFixtures` is explicitly passed to `createServer` or `RuntimeService`; there is no environment variable that silently enables it. The same persistent `IVYEA_OPS_DATA_DIR` is used for `result_archive.sqlite3` and `background_jobs.sqlite3`, so result metadata/value storage and job events survive close/restart together. Values are recursively redacted before persistence, result IDs are 24-character lowercase hex, retention is three days, and result values are bounded to 20 MiB.

The native routes are `/v1/results`, `/v1/result-index`, result detail/status/read/events/cancel/resume/delete/download, and the local `/api/ivyea-agent-bridge/result` compatibility bridge. The read contract follows the Python results service: dotted paths, 16,000-character inline/page limits, row pagination, text character pagination, case-insensitive JSON query and bounded object overview. `background_jobs.sqlite3` supplies durable queued/running/succeeded/failed/cancelled/timed_out states, progress/error/final events, replay from `from=N`, timeout/retry/cancel/resume and audit. Owner, tenant and exact session scope are enforced; foreign scope returns 404 rather than revealing existence. Every fixture response/download is marked `provenance.fixture=true`, `external_transport=false`, `source=node_phase24_fixture` and `data_gap.code=fixture_only`.

CSV, JSON, Markdown/MD and HTML use the existing controlled local media artifact path. XLSX, PDF, PPTX, PSD, deliverable and brief are delegated only when an explicit FastAPI artifact is supplied; Node never fabricates Office/PDF files. With no explicit `resultFixtures`, direct `/v1` result routes return `503 sidecar_required` and the bridge falls through to the authenticated FastAPI proxy or an explicit 503. Real report/provider generation, external data transports, Feishu/SIF, Amazon/LingXing/ERP writes, Listing publish, SellerSprite, CLI/PTY/media/desktop and unmigrated IvyeaAgent paths remain sidecar-owned, unsupported or fail-closed. Keep `Dockerfile.fastapi`, `server/requirements.txt`, IvyeaAgent compatibility dependencies and `IVYEA_OPS_BACKEND_URL`; bootstrap/manifest must continue to report `complete=false`.

## Phase 25 opaque-file processing boundary

Phase 25 adds a local, fixture-only media processing slice to the Node edge. The server accepts only an opaque file ID that was already created by the scoped `/v1/media/files` upload flow. `POST /v1/media/files/:id/process` and `POST /v1/media/process/jobs` accept `operation=inspect` plus bounded job controls; they reject filesystem paths, `file://` or remote URLs, shell/command fields, and raw content/base64. File and job reads are owner/tenant/exact-session scoped, and the existing realpath, root, symlink, MIME, extension, quota, rate, TTL, audit and redaction checks remain in force.

Native processing is deliberately small. Text inspection reads at most 512 KiB and returns a redacted preview capped at 64 KiB. Image inspection returns only validated magic/header metadata and dimensions with `raw_available=false`. The durable `background_jobs.sqlite3` lifecycle supplies queued/running/progress/events/replay, cancel, timeout, retry, recovery, idempotency and audit. When explicit `resultFixtures` are injected, the bounded native result is archived through `result_archive.sqlite3`; without that injection the processing job can still succeed locally but has no result archive ID.

Office ZIP/DOCX/XLSX/PPTX, PDF, PSD, audio and video are not parsed or rendered by Node. They finish as explicit `delegated` jobs with `error=sidecar_required`, `delegation=fastapi_sidecar`, provenance and `data_gap.code=sidecar_required`. Phase 25 does not start ffmpeg, Chrome, a shell or any child process, and it does not generate synthetic Office/PDF/PSD files. Existing `backup.mjs` already includes `media_exports.sqlite3`, `media-export-files/`, `background_jobs.sqlite3` and `result_archive.sqlite3` under the persistent data directory, so backup/restore ownership is unchanged.

This slice does not replace IvyeaAgent console files, real `/v1/files/*` semantics, ad-audit/provider/report pipelines, video frame/transcript processing, Feishu/SIF, Amazon/LingXing/ERP, SellerSprite, Listing publish, CLI/PTY, desktop execution or other external transports. Keep `Dockerfile.fastapi`, `server/requirements.txt`, IvyeaAgent compatibility dependencies and the authenticated FastAPI sidecar. `SELLERSPRITE_BROWSER_ENABLED=false`, `sellersprite_browser_enabled=false`, `LISTING_PUBLISH_EXECUTION_ENABLED=false`, ERP listing evidence `candidate_only_preview`, and bootstrap/manifest `complete=false` remain required.

## Phase 26 console/agent file lifecycle

The Node edge owns a bounded opaque-file compatibility slice for the reviewed
console and agent consumers. It reuses `IVYEA_OPS_DATA_DIR/ivyea_compat.sqlite3`
and `ivyea-compat-files/`; it does not expose the Python path-based
`agent_files` API and does not create a second file root. Native routes include
`/v1/files/*`, `/v1/files/import`, `/v1/console/*`, opaque `/v1/agent/*`
aliases, `/v1/chat/sessions/:session_id/files`, and fixture-only workspace
labels. Responses use UUID file IDs and `session://` display paths, while
foreign owner/tenant/session access is hidden as 404.

Only controlled local bytes are accepted: same-scope opaque file clones, the
built-in `readme.txt`/`sample.md`/`sample.csv` fixtures, or bounded JSON text /
base64 content. Recursive path, URL, command, shell, cwd, root and directory
fields are rejected. The edge enforces 10 MiB file, 16 MiB request, 30 uploads
per owner per minute, 100 files/64 MiB per owner, 512 MiB total compat storage,
512 KiB console preview, 0600 atomic persistence, MIME/extension checks,
symlink/root containment, idempotency, audit redaction and seven-day cleanup.

Text previews are capped and redact bearer/password/token/secret/cookie/
authorization/api-key/private-key values. Raw responses default to attachment;
only controlled images, PDF, audio and video may be inline with `download=0`,
using `nosniff`, CSP `sandbox`, bounded Range support and no physical paths;
HTML is never inline. Office/PDF/PSD/audio/video parsing, ffmpeg, physical
workspace paths, real provider/report transport and external business writes
remain `501 sidecar_required`, delegated or unsupported. Workspace create/list/
delete only persists fixture labels and refuses physical paths.

The existing backup implementation recursively includes `ivyea_compat.sqlite3`,
`ivyea-compat-files/`, `background_jobs.sqlite3` and `result_archive.sqlite3`
when present. Keep the external sibling backup directory, dry-run/confirm and
integrity checks. `Dockerfile.fastapi`, `server/requirements.txt`, IvyeaAgent
dependencies and the authenticated sidecar path remain required; bootstrap and
manifest continue to report `complete=false`, and SellerSprite/Listing/ERP
write boundaries remain disabled or candidate-only.

## Phase 27 bounded business-read contract

Phase 27 extends the existing fixture-only business facade; it does not add a real supplier/API client. `createServer`/`RuntimeService` must receive explicit `businessFixtures` or a transport with `fixture=true` and `read()`. The native routes are the reviewed LingXing optimizer and automation read contracts (`optimizer/runs`, run detail/findings, `auto/config`, `auto/runs`, run detail, `help`, `review/providers`, `operate/op-types`) and Amazon audit catalog/detail (`audit/list`, `audit/{job_id}`). Dynamic IDs are decoded and bounded as single path components, reserved audit action/download IDs are excluded from detail matching, and all routes reuse the existing owner/session fixture scope, admin gate, schema, redaction, audit, timeout, rate, row/response-byte and query/provenance handling.

Responses keep the Python consumer fields. Object responses include `surface=read`, deterministic `query_id`, `runtime=node-native`, source/fixture/sidecar path and owner/session provenance; raw array responses retain their array body and use `x-ivyea-query-id`, `x-ivyea-runtime` and `x-ivyea-provenance` headers. Missing fixtures remain `503 sidecar_required`; timeout, rate-limited, forbidden, incomplete and oversized responses remain `504`, `429`, `403`, `502` and `413`. The MCP business registry exposes only read/R0 `node-fixture` tools with owner-session isolation and URL-encoded dynamic arguments.

Feishu and SIF have status-only compatibility metadata. `GET /v1/config/feishu` and `GET /v1/config/sif` report only local configured booleans with empty credential values and `status_only=true`, `redacted=true`, `external_network=false`, `oauth=false`, `writes=false`, `probe=false`, and `sidecar_required=true`; POST/action requests remain `501 sidecar_required`. No Feishu/SIF transport, OAuth, credential probe, report/knowledge/file access or write operation is enabled. Amazon audit execution/download, LingXing optimizer/automation/operate mutations, ERP, inventory/order changes, Listing publish and SellerSprite API remain disabled, delegated or fail-closed. Keep `SELLERSPRITE_BROWSER_ENABLED=false`, `sellersprite_browser_enabled=false`, `LISTING_PUBLISH_EXECUTION_ENABLED=false`, ERP listing evidence `candidate_only_preview`, `Dockerfile.fastapi`, `server/requirements.txt`, IvyeaAgent compatibility dependencies and the authenticated FastAPI sidecar; bootstrap/manifest continue to report `complete=false`.

Phase 27 verification is offline/fixture-only: temporary data directories, local mock responses, localhost HTTP and isolated child processes with provider/MCP/network flags disabled. It does not start IvyeaAgent, Hermes, DeepSeek/OpenAI, Amazon, LingXing, ERP, Feishu, SIF, MCP, SellerSprite, a browser, shell or production service.

## Phase 28 runtime lifecycle compatibility

Phase 28 is an offline, fixture-verifiable runtime overlay on the existing Node service. It reuses `RuntimeStore`, `LiveStreamRegistry` and `RuntimeService`; it does not create a second persistence or streaming implementation. The health, `/v1/system/bootstrap` and `/v1/manifest` responses expose shared `runtime_compatibility` metadata with `complete=false`, `not_complete=true`, a fixture-only default provider boundary, the normalized event types, and explicit native/fixture-only/sidecar-required route families.

The built-in FixtureProvider is deterministic and does not use a key or network. It is suitable for focused tests and controlled fixture deployments only. Chat stream normalization accepts IvyeaAgent-compatible `token` chunks and fixture `text` chunks, plus `vision_tier`, `tool_use`, `tool_result` and classified provider errors. Durable events are written before live notification, so `from` cursor replay, reconnect/resume, cross-process request recovery, cancellation, permission/question approval resume, messages-only rewind/branch, and MCP tool-loop idempotency/retry/audit can be verified without a real model. External providers and external MCP remain disabled unless separately and explicitly enabled, and an unavailable provider returns an honest 503.

Keep `Dockerfile.fastapi`, `server/requirements.txt`, IvyeaAgent compatibility dependencies and the authenticated FastAPI sidecar for real IvyeaAgent transport, OAuth/subscription auth, model synchronization, service process control, PTY/CLI/media/desktop, remote knowledge, Feishu/SIF/Amazon/LingXing/ERP transports and all business writes. SellerSprite browser/API/storage/token access remains disabled, `SELLERSPRITE_BROWSER_ENABLED=false`, `sellersprite_browser_enabled=false`, `LISTING_PUBLISH_EXECUTION_ENABLED=false`, and ERP listing evidence remains `candidate_only_preview`. This phase is not a complete IvyeaAgent or full Node migration; bootstrap and manifest must continue to report `complete=false`.

Phase 28 verification uses temporary data directories, localhost HTTP and isolated child processes with `IVYEA_AGENT_EXTERNAL_ENABLED=0`, `IVYEA_MCP_EXTERNAL_ENABLED=0`, `SELLERSPRITE_BROWSER_ENABLED=false` and `LISTING_PUBLISH_EXECUTION_ENABLED=false`. It must not contact real agents, providers, MCP endpoints, Amazon, LingXing, ERP, Feishu, SIF, SellerSprite, browsers, shells or production services.

## Phase 29 media/export/background and desktop compatibility

Phase 29 registers the already implemented bounded surfaces in one shared compatibility registry. Health, bootstrap and manifest now agree on the native route families `/v1/jobs`, `/v1/media/*`, `/v1/exports*`, `/v1/desktop/*` and `/v1/windows/*`, the fixture-only media/export/background routes, and the sidecar-required execution routes. The Node server reuses `BackgroundJobService`, `MediaExportService`, `ResultArchiveService` and `DesktopCompatibilityService`; it does not add a second store, worker, stream registry or process execution layer.

The offline deployment contract is deliberately narrow. Background jobs use `background_jobs.sqlite3` for scoped definitions/runs/attempts/events/audit, lease recovery, progress, cancel/resume, idempotency and `events?from=N` SSE replay. Media processing accepts only an existing owner/tenant/session-scoped opaque `file_id` and `operation=inspect`; native text/image inspection remains bounded and redacted. Native exports produce artifacts only for `csv`, `json`, `md`, `markdown` and `html`, with artifact metadata/download scope and redaction enforced by the existing media export store. The Phase 29 focused tests and isolated child-process probe use temporary data directories and verify job/artifact/event replay across fresh processes.

XLSX, PDF, PPTX, PSD, `deliverable`, `brief`, Office/PDF/PSD parsing, ffmpeg audio/video, thumbnail/Chrome rendering, desktop execution, shell, PowerShell, browser, updater and child-process actions remain delegated or `503 sidecar_required`. `/v1/desktop/*` and `/v1/windows/*` are plan-only metadata routes with `plan_only=true`, `executed=false`, `fail_closed=true`, and all execution/network flags false. A real deployment must retain `Dockerfile.fastapi`, `docker-compose.yml`, `server/requirements.txt`, IvyeaAgent compatibility dependencies and the authenticated FastAPI sidecar for these paths and for real provider/data-source/business operations. `complete=false`, `not_complete=true`, SellerSprite disabled, Listing publish disabled and ERP `candidate_only_preview` remain mandatory.

Phase 29 verification is fixture/offline/no-network only. It sets `IVYEA_AGENT_EXTERNAL_ENABLED=0`, `IVYEA_MCP_EXTERNAL_ENABLED=0`, `IVYEA_BACKGROUND_JOBS_EXTERNAL_ENABLED=0`, `SELLERSPRITE_BROWSER_ENABLED=false` and `LISTING_PUBLISH_EXECUTION_ENABLED=false`; it does not start IvyeaAgent, Hermes, DeepSeek/OpenAI, Amazon, LingXing, ERP, Feishu, SIF, MCP, SellerSprite, browsers, shells, desktop services or production endpoints.

## Phase 30 local service diagnostics

Phase 30 adds a read-only local diagnostics facade at
`GET /v1/system/service/logs`. It reuses the existing Node
`ivyea_mcp.sqlite3` `mcp_audit` table through `RuntimeMcpRegistry.auditLog`; it does
not create a log database, tail a file, contact the FastAPI sidecar, probe a port,
or execute a process. The response is scoped to the exact authenticated principal,
with an optional same-principal `session_id` filter. `lines` defaults to `80` and is
bounded to `1..500`; the response retains `logs.lines`/`logs.limit` for the Python
consumer and adds bounded, redacted `logs.entries`.

This is a Node compatibility diagnostic, not the IvyeAgent/FastAPI service log. Its
metadata says `source=node_compat_audit`, `sidecar_logs_available=false`,
`sidecar_probe=false`, `plan_only=true` and `fail_closed=true`; the public entries
never include the principal and details are redacted and capped before returning.
`/v1/system/service/status` reports only `node_runtime` health and keeps
`sidecar_health=not_probed`. `POST` service `start`, `stop`, `restart` and
`autostart` remain `501 sidecar_required` with `executed=false`, and no shell,
systemd, PowerShell, child process, browser or external network operation is
introduced by this phase.

No new environment variable is required. Deployments must still preserve the
FastAPI sidecar path, `Dockerfile.fastapi`, `docker-compose.yml`,
`server/requirements.txt`, IvyeaAgent compatibility dependencies and a persistent
`IVYEA_OPS_DATA_DIR` if local diagnostics should survive restart. The phase remains
fixture/offline/no-network with `IVYEA_AGENT_EXTERNAL_ENABLED=0`,
`IVYEA_MCP_EXTERNAL_ENABLED=0`, `SELLERSPRITE_BROWSER_ENABLED=false` and
`LISTING_PUBLISH_EXECUTION_ENABLED=false`; it does not claim real sidecar logs or
complete IvyeaAgent parity.

## Phase 31 Node-local console metadata

Phase 31 adds a bounded offline console compatibility facade without reading or copying the Python `console_sessions.sqlite3` index. The Node runtime reuses schema version 3 of `IVYEA_OPS_DATA_DIR/ivyea_runtime.sqlite3`: `runtime_sessions.meta_json` stores console metadata, `runtime_messages` stores validated imports, `runtime_interrupts` maps permission approvals, and the new owner-scoped `runtime_console_presets` table stores presets with `(name, owner)` upsert semantics. No second console database, indexer, worker, stream registry, process controller, shell bridge or sidecar probe is added.

Node handles `GET /v1/console/agent`, session list/create/import/patch/delete, approval pending/history and preset list/save/delete. Session list supports bounded owner/workspace/source/search/pagination filters; import IDs and messages are validated and repeated deterministic imports replace the existing local session. Workspace values are display-only labels and never bind filesystem paths. Pending approvals use `status=pending` and exact principal scope, while per-session history retains resolved and expired/timeout records. Millisecond RuntimeStore timestamps are converted to seconds for the Python/frontend contract.

Successful responses explicitly carry `runtime=node-native`, `source=node_fixture`, `provenance.source=runtime_store`, `fixture_only=true` and `external_transport=false`; console title/preview, approval payload fields and preset text are redacted and bounded. The fixture agent brief's `ready` means only that the local fixture provider is healthy. The real IvyeaAgent registry, Python console index, agent auth/transport, filesystem workspace binding and external approvals remain delegated or `503 sidecar_required`; `complete=false` and `not_complete=true` remain unchanged.

Phase 31 is fixture/mock/offline/no-network only. Keep `Dockerfile.fastapi`, `docker-compose.yml`, `server/requirements.txt`, IvyeaAgent compatibility dependencies and the authenticated sidecar. `SELLERSPRITE_BROWSER_ENABLED=false`, `sellersprite_browser_enabled=false`, `LISTING_PUBLISH_EXECUTION_ENABLED=false`, `lingxing_operate_enabled=false`, ERP listing evidence `candidate_only_preview`, and no real provider/Feishu/SIF/Amazon/LingXing/ERP/MCP/SellerSprite/Shell/desktop transport are required.

## Phase 36 IvyeaAgent model provider aliases

Phase 36 exposes the real frontend model-provider reads as bounded Node aliases: `GET /api/ivyea-agent/model/providers` and `GET /api/ivyea-agent/model/providers/{provider_id}/models`. In Node-only mode they reuse the existing local model catalog and return only sanitized metadata. The provider list and model detail are marked `source=node_model_catalog`, `fixture_only=true` and `external_transport=false`; detail uses the frontend-compatible `{ok, catalog}` envelope. Keys, authorization headers and custom provider secrets are never returned.

The catalog is static and offline. `refresh=1` for the local fixture provider returns the same metadata with `refresh_requested=true` and `refresh_executed=false`; refresh for a non-fixture provider, live provider discovery, provider probe, OAuth/subscription auth and real model transport return `501 sidecar_required`. Unknown or malformed provider IDs fail closed, and a missing local runtime returns `503 sidecar_required`. When `IVYEA_OPS_BACKEND_URL` is configured, the alias handler falls through and the original path/query are handled once by the authenticated FastAPI sidecar.

This is not a full IvyeAgent provider migration. Retain `Dockerfile.fastapi`, `docker-compose.yml`, `server/requirements.txt`, IvyeaAgent compatibility dependencies and the authenticated sidecar for live catalog, provider auth/probe, model calls and all other delegated routes. The default checks are fixture/mock/offline/no-network; no IvyeaAgent, Hermes, DeepSeek/OpenAI, Amazon, LingXing, ERP, Feishu, SIF, MCP, SellerSprite, browser, shell, desktop or production service is contacted. `SELLERSPRITE_BROWSER_ENABLED=false`, `sellersprite_browser_enabled=false`, `LISTING_PUBLISH_EXECUTION_ENABLED=false`, `lingxing_operate_enabled=false`, ERP listing evidence remains `candidate_only_preview`, and health/bootstrap/manifest continue to report `complete=false` / `not_complete=true`.

IvyeOps is an independent server-side Node runtime. Verified sunward-desktop evidence is an Electron Main-launched stdio/NDJSON runtime daemon and an Electron Main embedded Creative Space runtime, using private `@sunward/*` client assembly packages. Those packages and desktop lifecycle are not a server harness: IvyeOps shares only versioned protocol/schema, never imports private packages or uses Electron Main/renderer/preload, desktop Shell, local credentials or browser automation as server dependencies. A future desktop-only integration must use a narrow allowlisted Desktop Adapter; IvyeOps remains authoritative for sessions, approvals, policy, audit and recovery, and desktop clients connect over HTTPS/SSE/WebSocket. See [ADR-0125](../decisions/0125-node-phase-thirty-six-ivyea-agent-model-provider-alias-boundary.md).

## Phase 37 IvyeaAgent ops-tools metadata alias

Phase 37 adds the authenticated `GET /api/ivyea-agent/ops-tools` alias used by the console catalog and step-label consumer. Node-only deployment serves a bounded static fixture catalog with the real `module` and `query` query parameters, deterministic module/board and case-insensitive text filtering, and no network or process use. Rows are metadata-only frontend labels: `source=node_fixture`, `fixture_only=true`, `metadata_only=true`, `executable=false`, `sidecar_required=true`, and `execution=fastapi_sidecar`; the response states `execution_available=false`, `execution_delegation=fastapi_sidecar`, `permission_filtering=fastapi_sidecar`, `dynamic_catalog=fastapi_sidecar`, `external_transport=false` and a redacted metadata-only principal.

The fixture deliberately omits destructive tools, publish operations, SellerSprite browser/API/storage access, LingXing operate writes and other external capabilities. Node does not import the live Python registry, return tool parameters or credentials, implement `POST /api/ivyea-agent/ops-tools/call`, execute operations, start child processes or probe transports. `SELLERSPRITE_BROWSER_ENABLED=false`, `sellersprite_browser_enabled=false`, `LISTING_PUBLISH_EXECUTION_ENABLED=false`, `lingxing_operate_enabled=false`, ERP evidence `candidate_only_preview` and no-network behavior remain required.

With `IVYEA_OPS_BACKEND_URL`, Node falls through before local handling and FastAPI receives the original path/query once. Without a local runtime the route returns `503 sidecar_required`; non-GET methods return `405` with `Allow: GET`. A fresh-process probe covers shared and isolated data roots, deterministic filtering, secret absence, compatibility boundaries and injected fetch implementations that throw if used; the probe reports zero network calls. Retain `Dockerfile.fastapi`, `docker-compose.yml`, `server/requirements.txt`, IvyeaAgent compatibility dependencies and the authenticated FastAPI sidecar for dynamic permission-aware discovery and all tool execution. Health/bootstrap/manifest continue to report `complete=false` / `not_complete=true`, and IvyeOps remains an independent server runtime sharing only versioned protocol/schema with sunward-desktop. See [ADR-0126](../decisions/0126-node-phase-thirty-seven-ivyea-agent-ops-tools-alias-boundary.md).

## Phase 38 IvyeaAgent console workspaces alias

Phase 38 adds the authenticated `GET /api/ivyea-agent/console/workspaces` alias used by the preset editor through `consoleWorkspaces()`. Node-only deployment reuses the local compatibility workspace fixture store and returns the built-in workspace plus owner/tenant-scoped fixture names in the real `{ok, workspaces}` envelope. The response is explicitly `fixture_only=true`, `external_transport=false`, `owner_scoped=true`, `tenant_scoped=true`, `session_scoped=false` and `redacted=true`; every returned `path` is the empty string, so a host filesystem path never crosses the Node boundary.

Node does not claim live workspace indexing, administrator-wide views, filesystem binding or workspace writes. `POST /api/ivyea-agent/console/workspaces` and named `DELETE` return `501 sidecar_required` with `executed=false` when no backend is configured; unsupported methods return bounded `405` responses. With `IVYEA_OPS_BACKEND_URL`, all methods fall through before local auth and FastAPI receives the original path, query and body once. Missing local runtime returns `503 sidecar_required` instead of a fake empty success.

The Phase 38 focused contract suite and fresh-process probe use temporary shared/isolated roots and an injected fetch implementation that throws on network use. They verify owner/tenant isolation, session-header non-escalation, sensitive path redaction, write delegation, zero network calls and retained safety flags. Keep `Dockerfile.fastapi`, `docker-compose.yml`, `server/requirements.txt`, IvyeaAgent compatibility dependencies and the authenticated FastAPI sidecar for live indexing and filesystem-bound operations. `SELLERSPRITE_BROWSER_ENABLED=false`, `sellersprite_browser_enabled=false`, `LISTING_PUBLISH_EXECUTION_ENABLED=false`, `lingxing_operate_enabled=false`, ERP listing evidence `candidate_only_preview`, and health/bootstrap/manifest `complete=false` / `not_complete=true` remain required. See [ADR-0127](../decisions/0127-node-phase-thirty-eight-console-workspaces-alias-boundary.md).

## Phase 39 IvyeaAgent console file aliases

Phase 39 adds the authenticated, GET-only console artifact aliases consumed by `consoleSessionFiles()`, `consoleFileText()` and `consoleFileRawUrl()`: `/api/ivyea-agent/console/sessions/{session_id}/files`, `/api/ivyea-agent/console/files/{file_id}/text` and `/api/ivyea-agent/console/files/{file_id}/raw`. In Node-only deployment they map to the existing opaque `/v1/console` compatibility lifecycle backed by the Node data root. Owner, tenant and requested session scope are enforced; IDs remain opaque UUIDs; list/text responses expose only `session://` display paths; previews are bounded and redacted.

Raw downloads retain attachment defaults, controlled `download=0` inline behavior, Range responses, `nosniff` and CSP `sandbox`. HTML is never inline, and Office/PDF/audio/video text parsing returns explicit `501 sidecar_required`; the Node process does not read the live FastAPI console index, expose physical paths or execute upload/write/parser operations through these aliases. `POST`, `PUT` and `DELETE` return `405 Allow: GET`; missing local runtime returns `503 sidecar_required`.

When `IVYEA_OPS_BACKEND_URL` is configured, alias dispatch returns before local authentication and preserves the original method, path, query and body for one authenticated FastAPI request. This remains fixture/mock/offline/no-network compatibility only. Keep `Dockerfile.fastapi`, `docker-compose.yml`, `server/requirements.txt` and IvyeaAgent compatibility dependencies for live console indexing, filesystem binding, uploads and parsing. `complete=false`, `not_complete=true`, `SELLERSPRITE_BROWSER_ENABLED=false`, `sellersprite_browser_enabled=false`, `LISTING_PUBLISH_EXECUTION_ENABLED=false`, `lingxing_operate_enabled=false` and ERP `candidate_only_preview` remain required. See [ADR-0128](../decisions/0128-node-phase-thirty-nine-console-file-alias-boundary.md).

## Phase 40 IvyeAgent console session list alias

Phase 40 adds the authenticated, GET-only `/api/ivyea-agent/console/sessions` alias used by the real session rail and console catalog. The Node-only path maps the request into the existing `RuntimeStore` console session list and preserves the frontend/FastAPI response fields: `sessions`, `workspaces`, `agent_available`, `total`, `offset` and `has_more`. It supports `workspace`, `source`, `q`, `offset` and `limit`, with FastAPI-compatible bounds of 120, 20, 120, `0..5000` and `1..200`; invalid values return `422`, wrong methods return `405 Allow: GET`, and a missing local runtime returns `503 sidecar_required`.

The local list is owner-scoped by the authenticated principal, supports admin visibility, redacts title/preview values and reports `tenant_scoped=false` / `not_applicable` because the Python console index uses principal email/ID ownership rather than a tenant column. Node does not read or copy `console_sessions.sqlite3`, native `chat_sessions`, external bridge rows or filesystem paths, and a foreign `x-ivyea-session` header cannot escalate scope. `IVYEA_OPS_BACKEND_URL` keeps the original request on the authenticated FastAPI sidecar exactly once; FastAPI remains authoritative for the live index and its sidecar-only semantics.

Keep `Dockerfile.fastapi`, `docker-compose.yml`, `server/requirements.txt` and IvyeAgent compatibility dependencies in deployments that need the live console index. Phase 40 remains fixture/mock/offline/no-network, with fresh-process and isolated-root probes enforcing zero network calls. `SELLERSPRITE_BROWSER_ENABLED=false`, `sellersprite_browser_enabled=false`, `LISTING_PUBLISH_EXECUTION_ENABLED=false`, `lingxing_operate_enabled=false`, ERP evidence `candidate_only_preview`, and health/bootstrap/manifest `complete=false` / `not_complete=true` remain required. See [ADR-0129](../decisions/0129-node-phase-forty-console-session-list-alias-boundary.md).

## Phase 41 IvyeAgent console agent brief alias

Phase 41 adds the authenticated, GET-only `/api/ivyea-agent/console/agent` alias used by the task console model slot and IvyeAgent Dock. `session_id` is optional and bounded to 200 Unicode code points, with structured `422` for invalid input, `405 Allow: GET` for unsafe methods and `503 sidecar_required` when the local RuntimeStore compatibility runtime is unavailable.

Node-only deployment reuses the existing `/v1/console/agent` brief and FixtureProvider health. It preserves `agent`, `label`, `chip`, `display`, `per_turn_model` and `ready`, adds fixture/provenance and redacted owner/session scope, and checks requested sessions against the authenticated RuntimeStore owner. It does not read the Python global-agent registry, external console bridge or live IvyeAgent state; those, including session-to-agent resolution and external transport, remain FastAPI sidecar responsibilities. A foreign `x-ivyea-session` header is never an authorization shortcut.

When `IVYEA_OPS_BACKEND_URL` is set, the alias returns before local authentication and the original method/path/query/body is proxied once to FastAPI. Keep `Dockerfile.fastapi`, `docker-compose.yml`, `server/requirements.txt` and IvyeAgent compatibility dependencies for live registry and bridge behavior. Phase 41 focused tests and the fresh-process/isolated probe use temporary roots, FixtureProvider and a throwing fetch implementation; no external network or child process is used, and `complete=false`, `not_complete=true`, `SELLERSPRITE_BROWSER_ENABLED=false`, `sellersprite_browser_enabled=false`, `LISTING_PUBLISH_EXECUTION_ENABLED=false`, `lingxing_operate_enabled=false` and ERP `candidate_only_preview` remain required. See [ADR-0130](../decisions/0130-node-phase-forty-one-console-agent-brief-alias-boundary.md).

## Original deployment path

```bash
bash scripts/install.sh
bash scripts/build.sh
bash scripts/start.sh
```

The original Python image is preserved as `Dockerfile.fastapi`;
`docker-compose.yml` explicitly uses it and keeps the existing `/app/data`
volume. Use that path when the full application must run in one container. Use
the root `Dockerfile` for SKG's Node server contract and the two completed local
slices while the remaining migration stages proceed.
