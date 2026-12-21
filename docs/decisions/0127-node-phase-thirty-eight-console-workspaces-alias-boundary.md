# ADR-0127 · Node Phase 38 console workspaces alias boundary

- **日期**：2026-12-20
- **状态**：已采纳
- **依据**：Phase 38 implementation in PR #187

## 背景

真实 FastAPI route inventory contains authenticated `GET /api/ivyea-agent/console/workspaces`, implemented by `agent_console.console_workspace_list()` and backed by `console_sessions.list_workspaces()`. The frontend consumer `client/src/api/consoleSessions.ts::consoleWorkspaces()` uses the `{ok, workspaces}` envelope, and `client/src/pages/workbench/Capabilities.tsx` uses the rows to populate the preset editor. The existing Node compatibility runtime already has an owner/tenant-scoped `compat_workspaces` fixture table and a `consoleWorkspaces(principal)` reader, but filesystem-bound workspace paths and workspace writes are privileged FastAPI behavior.

## 决策

Implement only the authenticated, read-only `GET /api/ivyea-agent/console/workspaces` alias in Node. Reuse `IvyeaCompatibilityService.consoleWorkspaces(principal)`, preserve the `{ok, workspaces}` response shape, always redact local paths to `""`, and advertise explicit owner/tenant and fixture/offline/no-network metadata. Do not use `x-ivyea-session` as a scope key for this route.

Keep `POST /api/ivyea-agent/console/workspaces` and `DELETE /api/ivyea-agent/console/workspaces/{name}` on the FastAPI sidecar. Node-only requests receive explicit `501 sidecar_required` with `executed=false`; unsupported methods receive `405` with the route-specific `Allow` header. When `IVYEA_OPS_BACKEND_URL` is configured, every method falls through before local authentication so FastAPI receives the original request once.

## 理由

The selected route is evidenced by both the Python route inventory and a real frontend consumer. Existing Node fixture storage makes the read safe to serve without copying the live Python index or contacting IvyeAgent. Owner and tenant filtering is enforced by the compatibility store, while empty paths prevent Node from becoming a filesystem bridge or leaking host layout. Session headers are deliberately ignored because the Python list contract is principal/admin based rather than session based.

A local POST or DELETE would falsely claim parity with path validation, administrator visibility, physical directories and session migration semantics. Explicit delegation preserves the sidecar contract and makes the boundary observable. The configured-backend early return preserves exact method/path/query/body behavior and avoids a duplicate request or local auth decision.

## 后果

The preset editor can read deterministic workspace names in offline Node-only development and deployments with the fixture runtime. It cannot see live FastAPI-created workspace rows, physical paths or administrator-wide views unless the request falls through to the configured sidecar. Workspace creation, deletion and filesystem binding remain FastAPI-owned. The compatibility metadata remains `complete=false` and `not_complete=true`; this ADR does not claim full IvyeAgent parity or full Node migration.

Focused tests and a fresh-process probe cover authentication, owner/tenant isolation, session-header non-escalation, path/secret redaction, method and write boundaries, missing-runtime `503`, exact FastAPI fallthrough, shared/isolated data roots and injected no-network behavior. The global safety contract remains fail-closed: SellerSprite browser/storage/token/API proxy access is disabled, Listing publish execution is disabled, LingXing operation writes are disabled, and ERP evidence is `candidate_only_preview`.
