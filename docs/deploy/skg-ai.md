# SKG AI Node deployment

## Runtime contract

The checked-in `Dockerfile` starts the Node HTTP server from `node/server.mjs`. It
binds `HOST=0.0.0.0` and reads the platform-injected `PORT` (default `3000`).
`GET /api/health` is answered locally with `{ "status": "ok" }`, without opening
SQLite, invoking IvyeaAgent, contacting an external API, or touching a store.
`skg.deploy.json` declares the same host, dynamic port, readiness path, one
ephemeral replica, and the `node-server-dockerfile-v1` profile.

This is a staged full Node.js migration. The Node image now contains two local
business slices:

- phase one: `POST /api/auth/login`, `POST /api/auth/register`,
  `POST /api/auth/logout`, `GET /api/auth/me`, and `GET /api/auth/verify`;
- phase two read slice: `GET /api/settings`, `GET /api/connections/sources`,
  `GET /api/data-sources`, and `GET /api/data-sources/configured`.

The remaining business runtime still depends on the FastAPI sidecar described
below. A Node-only image can serve the SPA, health, authentication, settings
reads, and local data-source catalog reads. It cannot provide setup status,
user-management approval, settings writes, active source probing, reports, store
data, agents, terminal, media, or other unmigrated business APIs by itself.

## Node version and storage prerequisites

`node:sqlite` is available in the supported Node 22 runtime from Node 22.5.0
onward. The repository declares `engines.node >=22.5.0` and the Dockerfile uses
`node:22-bookworm-slim`; SKG must provide an equivalent Node 22.5+ runtime.
`bcryptjs` is installed as a locked production dependency and is copied into the
runtime image, so the production image does not need network access after its
build stage.

The Node process and any FastAPI sidecar must use the same persistent
`IVYEA_OPS_DATA_DIR` containing `users.sqlite3`, `hub_settings.json`, and
`connections_state.json`, plus the same `IVYEA_OPS_SECRET`,
`IVYEA_OPS_PASSWORD_HASH`, and `IVYEA_OPS_USER`. `users.sqlite3` uses WAL mode
and both runtimes must access it on a filesystem that supports SQLite locking.
The checked-in SKG metadata still declares `storage.mode=ephemeral` because it
matches the platform deployment contract. Ephemeral storage is suitable for a
health/static smoke deployment only; real users, settings, reports, and later
business state need a persistent volume or a reachable stateful sidecar.

The shared Node SQLite boundary sets `journal_mode=WAL` and
`busy_timeout=10000`, and the phase-two transaction helper uses
`BEGIN IMMEDIATE`. This boundary is shared by authentication and is the required
entry point for later migrations and backup work.

## Settings read compatibility

`GET /api/settings` keeps the Python response shape `{settings, secret_keys}`.
The Node read module copies the Python `hub_settings` contract: 127 known default
keys, 36 environment fallbacks, known-key filtering, and stored value → env value
→ default precedence. `models_migrated` and `lingxing_accounts` remain excluded.

Node does not yet implement the Python `data/.master.key` AES-256-GCM decryptor.
An `enc:v1:` value is therefore returned as an empty value rather than ciphertext;
`password_hash` is always empty in the UI response. Legacy non-encrypted values
remain readable for compatibility. `custom_data_sources` is returned with
`auth.value` and header values cleared and `value_set` / `headers_set` markers.
Configured detection uses raw presence for encrypted values so a stored credential
is not silently treated as absent. This can differ from Python when its master
key is missing and is a documented phase-two boundary until key migration lands.

## What the Node process serves in phase two

With no sidecar, these routes are handled locally after authentication:

| Route | Node behavior |
|---|---|
| `POST /api/auth/login` | Admin or active registered-user login; sets the compatible session cookie |
| `POST /api/auth/register` | Creates a pending registered user in `users.sqlite3` |
| `POST /api/auth/logout` | Clears the session cookie |
| `GET /api/auth/me` | Revalidates the cookie and active registered-user row |
| `GET /api/auth/verify` | Returns `204` for a valid session |
| `GET /api/health` | Returns the local SKG readiness response |
| `GET /api/settings` | Returns the redacted settings response and secret-key names |
| `GET /api/connections/sources` | Returns the built-in/custom source catalog from local cache files; `checking` is always `[]` |
| `GET /api/data-sources` | Returns redacted custom-source registrations, capabilities, surfaces, and requirements |
| `GET /api/data-sources/configured` | Returns configured Sorftime/SellerSprite and capability-matching custom sources; invalid surface is `400` |

The read slice only reads local `hub_settings.json`, `connections_state.json`, and
optional `IVYEA_HOME/mcp.json` server names. It does not execute MCP commands,
read or return MCP URL/Authorization/env secrets, make external HTTP calls, or
start the FastAPI stale-cache refresh.

## Explicit FastAPI compatibility boundary

The following remain FastAPI paths in this phase:

- `PATCH /api/settings`, all other `/api/settings/*` probes and actions, and
  `/api/setup/status`;
- `GET /api/connections`, source-health, and connection checks;
- `POST`/`DELETE /api/data-sources/*`, including save, delete, probe, autoconfig,
  remap, test, and OAuth;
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

Without `IVYEA_OPS_BACKEND_URL`, the UI and health endpoint still start, the two
local Node slices remain usable with local fixture/configuration state, and
unmigrated business API calls return HTTP 503 with a diagnostic hint. This is
deliberate: it prevents a Node-only deployment from claiming to provide database-
backed, store-connected, or actively probing operations that are not present in
the image.

## Validation and safety

The phase-two tests use temporary SQLite directories, bcrypt fixture hashes,
redacted JSON, a temporary MCP home, and a local HTTP sidecar. They verify the
Python session token vectors, auth closure, users schema/WAL/transaction boundary,
settings defaults and redaction, catalog cache/status/agent shape, custom source
capability filtering, invalid surfaces, and the explicit write/probe sidecar
boundary. They do not log in to Amazon, call a real store, write production data,
invoke external model/ERP services, execute MCP commands, or probe a supplier.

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
