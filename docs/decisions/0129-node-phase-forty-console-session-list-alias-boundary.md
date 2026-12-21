# ADR-0129 · Node Phase 40 console session list alias boundary

- **日期**：2026-12-20
- **状态**：已采纳
- **依据**：Phase 40 implementation in PR #187

## 背景

FastAPI exposes an authenticated console session list at
`GET /api/ivyea-agent/console/sessions`. The real frontend calls it from
`client/src/api/consoleSessions.ts::consoleSessions()`, while `SessionRail.tsx`
uses rows, filters and pagination and `useConsoleCatalog.ts` uses workspace
metadata. The Python service scans native IvyeaAgent sessions and external
console bridge rows through `console_sessions.sqlite3`, with principal email/ID
ownership and administrator visibility. Node already has a durable, fixture-only
RuntimeStore console lifecycle but must not copy the Python live index or claim
its native scan and workspace filesystem semantics.

## 决策

Add an authenticated, GET-only `/api/ivyea-agent/console/sessions` alias that
maps into the existing `/v1/console/sessions` lifecycle through a public
RuntimeService adapter. Preserve the `{ok,sessions,workspaces,agent_available,
total,offset,has_more}` response, owner/admin filtering, workspace/source/search
filters, pagination and redaction. Enforce the FastAPI bounds of `workspace<=120`,
`source<=20`, `q<=120`, `offset=0..5000` and `limit=1..200` only at the `/api`
alias; keep the older `/v1` compatibility bounds unchanged.

## 理由

Reusing RuntimeStore keeps session durability, owner isolation, fixture
redaction and no-network behavior in one implementation and gives the real
frontend a stable local response. A second Node index would drift from the
existing lifecycle, while reading `console_sessions.sqlite3` would duplicate a
FastAPI-owned sidecar truth and weaken deployment boundaries. The Python index
has no tenant column, so the alias reports `tenant_scoped=false` /
`not_applicable` rather than inventing tenant filtering; a session header is not
an authorization shortcut. Configured `IVYEA_OPS_BACKEND_URL` remains the
authoritative FastAPI path and receives the original request once.

## 后果

Node-only deployments can render an owner-scoped, searchable and paginated
fixture session list without network or provider access. Runtime errors are
structured, invalid FastAPI-compatible parameters return `422`, wrong methods
return `405 Allow: GET`, and a missing local runtime returns `503
sidecar_required`. The live Python index, native `chat_sessions` scan, external
bridge rows, physical workspace paths and any semantics not represented by
RuntimeStore remain FastAPI-owned; this phase does not claim full IvyeAgent
parity. Focused HTTP/security tests and a fresh-process/isolated no-network probe
cover authentication, owner/admin isolation, redaction, bounds, backend
fallthrough, persistence and network call count.
