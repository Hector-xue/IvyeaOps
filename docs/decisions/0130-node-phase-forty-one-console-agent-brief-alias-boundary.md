# ADR-0130 · Node Phase 41 console agent brief alias boundary

- **日期**：2026-12-21
- **状态**：已采纳
- **依据**：Phase 41 implementation in PR #187

## 背景

FastAPI exposes an authenticated `GET /api/ivyea-agent/console/agent` route. The
real frontend calls it through `client/src/api/globalAgent.ts::getConsoleAgent`,
while `useConsoleModel.ts` uses the result to select the task-console model slot
and `IvyeaAgentDock.tsx` uses it for the new-task dock. The Python route delegates
to `global_agent.console_brief(session_id)`, which resolves the live registry,
external console bridge and native-console capability. Node already has a local
fixture-only `/v1/console/agent` brief based on `FixtureProvider` health, but it
must not copy or pretend to own the live registry.

## 决策

Add an authenticated, GET-only `/api/ivyea-agent/console/agent` alias that maps
to the existing RuntimeService brief through a public `consoleAgent()` adapter.
Preserve `agent`, `label`, `chip`, `display`, `per_turn_model` and `ready`, add
explicit fixture/provenance and scope metadata, and enforce the FastAPI
`session_id` maximum of 200 Unicode code points only at the public alias.

A requested local session is checked against the authenticated RuntimeStore
owner. Empty `session_id` returns the current fixture brief; a foreign session
returns `403 session_forbidden`, an unknown session returns `404
session_not_found`, and `x-ivyea-session` is never an authorization shortcut.
The Python live registry, external bridge session-to-agent resolution, native
agent capabilities and external transports remain FastAPI-owned. Missing local
runtime returns structured `503 sidecar_required`, and a configured
`IVYEA_OPS_BACKEND_URL` receives the original request once before local auth.

## 理由

Reusing `_consoleAgent()` keeps the new frontend consumer on the same
provider-neutral fixture contract as the existing Node runtime and avoids a
second agent registry or a hidden transport. RuntimeStore owner checks preserve
the safer local session boundary without claiming that Node has migrated
Python's live registry semantics. The explicit `tenant_scoped=false` /
`not_applicable` marker records that the local RuntimeStore and Python
`console_brief` contract do not provide a tenant column for this route.

The alias validates Unicode code points rather than UTF-16 code units so its
200-character bound is predictable for non-BMP input. GET-only dispatch,
structured errors, redacted brief fields, no-network fixture health and exact
backend fallthrough keep the compatibility surface safe for Node-only
installations while retaining the FastAPI sidecar for live behavior.

## 后果

Task-console model consumers and the IvyeAgent Dock can read a stable local
brief in fixture/offline mode, with authentication, owner/session isolation,
redaction, provenance and explicit data gaps. Focused HTTP/security tests and a
fresh-process/isolated probe cover authentication, foreign-session rejection,
header non-escalation, bound/method errors, missing runtime, exact backend
fallthrough, persistence and `network_calls=0`.

This is a bounded compatibility slice, not full IvyeAgent parity or full Node
migration. The live registry, external bridge, real provider state, external
transport and production operations remain `sidecar_required`; health and
manifest continue to report `complete=false` and `not_complete=true`. The
existing offline safety contract remains mandatory:
`sellersprite_browser_enabled=false`, `LISTING_PUBLISH_EXECUTION_ENABLED=false`,
`lingxing_operate_enabled=false`, ERP evidence `candidate_only_preview`, no
browser storage/token access, no child process and no external network.
