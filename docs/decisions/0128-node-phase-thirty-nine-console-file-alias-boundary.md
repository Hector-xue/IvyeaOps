# ADR-0128 · Node Phase 39 console file alias boundary

- **日期**：2026-12-20
- **状态**：已采纳
- **依据**：Phase 39 implementation in PR #187

## 背景

FastAPI exposes authenticated console file reads consumed by the real frontend:
`GET /api/ivyea-agent/console/sessions/{session_id}/files`,
`GET /api/ivyea-agent/console/files/{file_id}/text` and
`GET /api/ivyea-agent/console/files/{file_id}/raw`. The frontend uses these routes
for session artifacts, text previews and raw downloads. Node already owns a tested
opaque `/v1` compatibility file lifecycle, but it must not copy the Python live
console index, expose physical paths or invent Office/PDF parsing.

## 决策

Add authenticated, GET-only Phase 39 aliases that map the three `/api` paths into
the existing in-process `/v1/console` file lifecycle. The aliases preserve query
parameters, use opaque UUID file IDs, enforce owner/tenant/session scope, redact
text previews and display paths, retain Range and safe raw response headers, and
return explicit `501 sidecar_required` for unsupported parsers. `POST`, `PUT` and
`DELETE` return `405 Allow: GET`; a missing local runtime returns `503`; with
`IVYEA_OPS_BACKEND_URL`, the request falls through once to FastAPI before local
authentication.

## 理由

Reusing the existing lifecycle keeps storage confinement, 0600 files, symlink
protection, authorization, redaction, bounded previews and raw download behavior
in one implementation. A second store would create inconsistent ownership and
retention semantics. Parser delegation and the live FastAPI index remain explicit
so a local fixture response cannot be mistaken for full IvyeaAgent parity.

## 后果

Node-only deployments can render and download compatible local fixture artifacts
without network access. The local list exposes `session://` display paths only;
physical filesystem paths, live agent files, uploads through the `/api` aliases,
workspace binding and Office/PDF/audio/video parsing remain FastAPI-owned or
unsupported. Bootstrap and manifest continue to report `complete=false` and
`not_complete=true`; SellerSprite browser/storage/token access, Listing publish,
LingXing operation writes and ERP evidence remain disabled or candidate-only.
Focused HTTP/security tests and a fresh-process probe cover authentication,
owner/tenant/session isolation, redaction, Range/inline behavior, delegation,
backend fallthrough and isolated data roots.
