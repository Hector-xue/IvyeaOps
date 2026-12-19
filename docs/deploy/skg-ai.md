# SKG AI Node deployment

## Runtime contract

The checked-in `Dockerfile` starts the Node HTTP server from `node/server.mjs`. It
binds `HOST=0.0.0.0` and reads the platform-injected `PORT` (default `3000`).
`GET /api/health` is answered locally with `{ "status": "ok" }`, without opening
SQLite, invoking IvyeaAgent, contacting an external API, or touching a store.
`skg.deploy.json` declares the same host, dynamic port, readiness path, one
ephemeral replica, and the `node-server-dockerfile-v1` profile.

This is a staged full Node.js migration. The Node image now contains four local
business slices:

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
  fixtures never call real suppliers, stores, models, or ERP services.

The remaining business runtime still depends on the FastAPI sidecar described
below. A Node-only image can serve the SPA, health, authentication, settings
reads and core write, the local data-source catalog and exact phase-four
custom-source actions. It cannot provide setup status, user-management approval,
settings probes/actions, Hermes/IvyeaAgent/SIF/Feishu settings side effects,
data-source `autoconfig`/`remap`, the `/api/mcp` relay handler, reports, store
data, agents, terminal, media, or other unmigrated business APIs by itself.
When a sidecar URL is explicitly configured, Node can synchronize the managed
IvyeaAgent relay configuration as a best-effort local file side effect; this is
configuration synchronization only and does not move the MCP handler into Node.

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
`IVYEA_OPS_USER`. `hub_settings.json` nested custom-source credentials and
`mcp_oauth.json` token/client secrets are encrypted with the data directory's
0600 `.master.key`; backups must include all of these files together.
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
`hub_settings.json.tmp` before an atomic rename. Its response is the same
`{settings, secret_keys}` shape and never exposes `password_hash`; custom source
credentials remain redacted. This local route replaces only core persistence.
Hermes/IvyeaAgent model sync, SIF autoconfiguration, Feishu synchronization,
settings probes/actions, admin user management, backup/restore, and the
`/api/mcp` handler remain FastAPI compatibility paths. When a sidecar URL is
available, the local route also best-effort synchronizes the Node-owned
IvyeaAgent relay config; this does not claim that any Hermes, model, SIF or
Feishu side effect ran. Exact custom-source save/delete/probe/test and OAuth
status/start/callback/logout are local Node routes; `autoconfig` and `remap`
remain sidecar paths.

## IvyeaAgent relay configuration

The Node edge does not implement `/api/mcp`; that JSON-RPC endpoint remains a
FastAPI sidecar capability. Relay synchronization is therefore enabled only when
one of these server-side settings resolves to a real endpoint:

- `IVYEA_OPS_SHARED_MCP_URL` is used first. It must be an absolute `http://` or
  `https://` URL without username, password, query, or fragment.
- When it is unset, `IVYEA_OPS_BACKEND_URL` is used to derive
  `<backend>/api/mcp`. `IVYEA_OPS_BACKEND_URL` has the same no-credentials and
  no-query restriction as the proxy setting.

Node and FastAPI must use the same persistent data directory, and the Node
process must be able to access `IVYEA_HOME/mcp.json` (or its default
`~/.ivyea/mcp.json`). With an enabled custom source and a resolved relay URL,
Node writes only the `managedBy=ivyea-ops` entry with `trusted=true`,
`readOnly=true`, and a read-scoped `ivmcp_` Bearer token. The token hash lives in
`mcp_tokens.sqlite3`; the shared copy in `shared_layer_tokens.json` is encrypted
with the data directory `.master.key`. `mcp.json`, the shared token file, their
temporary files, `.master.key`, and the token database are kept at mode `0600`.
Neither the token, Authorization header, relay URL, nor filesystem diagnostics
are returned to the browser.

If no sidecar/shared relay URL is available, an enabled source does not create a
relay config, token store, or token database. If the last enabled source is
removed, Node removes and revokes only its own managed entry/token; a user-owned
same-name entry is never overwritten. Malformed existing MCP or token JSON is
handled fail-closed and is not replaced. The save/delete/settings response
still reports only the local operation, so a `200` does not claim that the
sidecar is reachable or that an MCP command was executed.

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
| `PATCH /api/settings` | Admin-only core settings persistence with AES-GCM and atomic rename; Node-owned relay config sync is best-effort when a sidecar URL exists, other Python side effects remain sidecar paths |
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

- all other `/api/settings/*` probes and actions, `/api/setup/status`, and the
  Python side effects that follow a settings patch (Hermes, IvyeaAgent, SIF, and
  Feishu synchronization);
- `GET /api/connections`, source-health, and connection checks;
- `POST /api/data-sources/autoconfig` and `/api/data-sources/remap`, the
  `/api/mcp` JSON-RPC handler, all other settings probes/actions and all other
  data-source actions; Node's managed relay config sync is only a sidecar-gated
  file update and does not replace these FastAPI capabilities;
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
still require the sidecar. An enabled custom source also does not create a
relay config without an explicit shared relay URL; this prevents a Node-only
installation from publishing a dead MCP endpoint.

## Validation and safety

The Node tests use temporary SQLite/data directories, bcrypt fixture hashes,
redacted JSON, a temporary MCP home, local HTTP sidecars, and local MCP/OAuth
fixtures or fetch mocks. They verify the Python session token vectors, auth
closure, users schema/WAL/transaction boundary, settings defaults/redaction,
custom-source save/update/delete and nested AES-GCM credentials, admin/Origin
boundaries, JSON/SSE probe, query/header auth, provider-neutral test success and
business errors, OAuth PKCE/state/user binding/token redaction/callback XSS,
sidecar-gated relay URL resolution, read-token/hash/encryption/0600 ownership,
settings relay effects, malformed-config fail-closed behavior, and explicit
no-sidecar autoconfig/remap diagnostics. They do not log in to Amazon, call a
real store, write production data, invoke external model/ERP services, or
contact a real supplier/MCP endpoint.

The full Python test suite still requires the source project's Python virtual
environment. Docker image builds require a working local Docker daemon. Those
checks must be rerun in an environment that provides the missing tools before
release.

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
