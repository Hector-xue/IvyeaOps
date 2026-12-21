# ADR-0126 · Node Phase 37 IvyeaAgent ops-tools metadata alias boundary

- **日期**：2026-12-20
- **状态**：已采纳
- **依据**：Issue 138 Phase 37、PR #187

## 背景

The real FastAPI contract is authenticated `GET /api/ivyea-agent/ops-tools` with `module` and `query` query parameters. `server/app/routers/ivyea_agent.py` delegates to `agent_console.py`, which calls the dynamic, permission-aware `ivyea_ops_tools.list_tools()` catalog and strips `parameters` from public rows. The real frontend consumer is `client/src/api/ivyeaAgentAdmin.ts::ivyeaOpsTools()`, called by `useConsoleCatalog.ts`; `primeOpsToolLabels()` indexes returned names, modules, titles and risk metadata for structured console steps.

Phase 35 already owns skills list/search aliases and Phase 36 already owns model-provider list/detail aliases. Phase 37 therefore selects ops-tools as the next real frontend-consumed IvyeAgent contract, while excluding the separate `POST /api/ivyea-agent/ops-tools/call` execution route.

## Decision

Implement only a static, auditable Node fixture catalog in `node/fixtures/ivyea-agent-ops-tools.json` and `node/ivyea-ops-tools.mjs`. The authenticated alias preserves the exact GET path and `module`/`query` query shape, supports exact module/board filtering and case-insensitive text filtering, and returns deterministic metadata across principals, sessions and data roots.

The fixture contains only read-only or candidate-preview labels. Every returned row is marked `source=node_fixture`, `fixture_only=true`, `metadata_only=true`, `executable=false`, `sidecar_required=true` and `execution=fastapi_sidecar`; the top-level response declares `source=node_ivyea_ops_tools_fixture`, `fixture_only=true`, `external_transport=false`, `sidecar_required=false` for the metadata GET itself, `execution_available=false`, `execution_delegation=fastapi_sidecar`, `permission_filtering=fastapi_sidecar`, `dynamic_catalog=fastapi_sidecar` and a fixed redacted `metadata_only` principal.

Do not import the Python dynamic registry, duplicate its permission model, expose parameters/secrets, implement `POST /api/ivyea-agent/ops-tools/call`, execute tools, start child processes or contact external transports. Destructive tools, Listing publish, SellerSprite browser/API/storage access, LingXing operate writes and other unsafe/external capabilities are omitted and named in the response data gap. The FastAPI sidecar remains authoritative for dynamic discovery, permission filtering and all execution.

## Compatibility and security

- The route is authenticated and GET-only. Unsafe methods return `405` with `Allow: GET`.
- When `IVYEA_OPS_BACKEND_URL` is configured, local handling returns before authentication/response and the original path/query falls through once to FastAPI.
- Without a usable local runtime, the alias returns `503 sidecar_required` with an explicit empty unavailable catalog, not a fake success.
- The local route and fresh-process probe use fixture/mock/offline/no-network wiring. Injected fetch implementations throw if called; the catalog is deterministic across shared and isolated data roots, and no network or process execution is introduced.
- `SELLERSPRITE_BROWSER_ENABLED=false`, `sellersprite_browser_enabled=false`, `LISTING_PUBLISH_EXECUTION_ENABLED=false`, `lingxing_operate_enabled=false`, ERP listing evidence `candidate_only_preview`, and `external_writes=false` remain enforced by runtime safety metadata.
- `Dockerfile.fastapi`, `docker-compose.yml`, `server/requirements.txt` and IvyeaAgent compatibility dependencies remain retained. IvyeOps is an independent server-side Node runtime and shares only versioned protocol/schema with sunward-desktop; private `@sunward/*`, Electron Main/renderer/preload, desktop Shell, local credentials and browser automation are not server harnesses.

## Consequences

The console can render stable human-readable labels in Node-only offline mode, but the catalog is intentionally not a live permission-aware inventory and none of its rows are executable locally. A configured FastAPI sidecar remains necessary for real discovery, principal-aware filtering, tool parameters and all tool calls. Health/bootstrap/manifest continue to advertise `complete=false` and `not_complete=true`; this ADR does not claim full Node.js migration or full IvyeAgent parity.
