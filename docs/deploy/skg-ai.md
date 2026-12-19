# SKG AI Node deployment

## Runtime contract

The checked-in `Dockerfile` starts a Node HTTP server from `node/server.mjs`.
It binds `HOST=0.0.0.0` and reads the platform-injected `PORT` (default
`3000`). `GET /api/health` is answered locally with `{ "status": "ok" }`,
without opening SQLite, invoking IvyeaAgent, contacting an external API, or
touching a store. `skg.deploy.json` declares the same host, dynamic port,
readiness path, one ephemeral replica, and the `node-server-dockerfile-v1`
profile.

The Node runtime now contains the first complete migration slice: the basic
authentication paths `/api/auth/login`, `/api/auth/register`,
`/api/auth/logout`, `/api/auth/me`, and `/api/auth/verify`. They use Node 22.5+
`node:sqlite`, `bcryptjs`, the existing `users.sqlite3` schema, and a session
cookie compatible with Python `itsdangerous.URLSafeTimedSerializer`.

This is a staged full Node.js migration, not a claim that all IvyeaOps business
logic has moved. The remaining business runtime still depends on the FastAPI
sidecar described below. The Node-only image can authenticate an administrator
or register a pending user, but it cannot provide setup status, user-management
approval, reports, store data, agents, terminal, media, or other unmigrated
business APIs by itself.

The SKG build should use the repository Dockerfile. The image runs:

```text
node node/server.mjs
```

The official SKG React/Vite/Nitro template uses `node .output/server/index.mjs`.
That command applies to a Nitro-generated project; this project has a small
built-in Node server, so its Dockerfile command is the equivalent direct Node
entry point.

## Node version and storage prerequisites

`node:sqlite` is available in the supported Node 22 runtime from Node 22.5.0
onward. The repository declares `engines.node >=22.5.0` and the Dockerfile uses
`node:22-bookworm-slim`; SKG must provide an equivalent Node 22.5+ runtime.
`bcryptjs` is installed as a locked production dependency and is copied into
the runtime image, so the production image does not need network access after
its build stage.

The phase-one auth slice reads and writes `IVYEA_OPS_DATA_DIR/users.sqlite3`
and may read `IVYEA_OPS_DATA_DIR/hub_settings.json`. For a persistent
installation, the Node process and any FastAPI sidecar must use the same
persistent data directory or a shared volume containing those files, the same
`IVYEA_OPS_SECRET`, the same `IVYEA_OPS_PASSWORD_HASH`, and the same
`IVYEA_OPS_USER`. `users.sqlite3` uses WAL mode and both runtimes must access it
on a filesystem that supports SQLite locking. Do not run two separate copies
with different data directories and expect approvals or sessions to agree.

The checked-in SKG metadata still declares `storage.mode=ephemeral` because it
matches the platform deployment contract. Ephemeral storage is suitable for a
health/static smoke deployment only. Login registrations, approvals, session
compatibility, and all later business state require a persistent volume or a
reachable stateful sidecar before production use.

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
`IVYEA_OPS_PASSWORD_HASH`, matching the Python runtime. Set
`IVYEA_OPS_DATA_DIR` to the persistent data directory when using a real
installation; fixture data was used for migration tests.

`pnpm build` installs the existing locked React dependencies from
`client/package-lock.json` and runs the existing Vite build. It does not install
Python packages or start any service.

## What the Node process serves in phase one

With no sidecar, these routes are handled locally:

| Route | Node behavior |
|---|---|
| `POST /api/auth/login` | Admin or active registered-user login; sets the compatible session cookie |
| `POST /api/auth/register` | Creates a pending registered user in `users.sqlite3` |
| `POST /api/auth/logout` | Clears the session cookie |
| `GET /api/auth/me` | Revalidates the cookie and active registered-user row |
| `GET /api/auth/verify` | Returns `204` for a valid session |
| `GET /api/health` | Returns the local SKG readiness response |

The following remain FastAPI paths in this phase: `/api/auth/change-password`,
all `/api/auth/admin/*` user/status/password/permission routes,
`/api/setup/status`, every other REST endpoint, every SSE stream, and every
business WebSocket. If a sidecar is absent, those routes return a diagnostic
503. This boundary is tested by checking local `/api/auth/me` and unmigrated
`/api/home`/admin paths separately.

## Full IvyeaOps business APIs during the migration

The original FastAPI application remains the business runtime for all routes
outside the phase-one list. The Node server can be deployed as a same-origin
entry when a reachable FastAPI service is provided:

```bash
IVYEA_OPS_BACKEND_URL=http://ivyea-ops-api:8001 \
IVYEA_OPS_SECRET='the-same-stable-secret' \
IVYEA_OPS_PASSWORD_HASH='$2b$...' \
IVYEA_OPS_DATA_DIR=/persistent/ivyea-data \
HOST=0.0.0.0 PORT=3000 pnpm start
```

For every unmigrated `/api/*` request, the Node server preserves the method,
path, query string, request body, cookies, authorization headers, and response
streaming. WebSocket upgrade requests under `/api/*` are tunneled to the same
sidecar URL. The five phase-one auth routes stay local even when the sidecar is
configured, so the Node and Python implementations must share the compatibility
inputs listed above while the migration is in progress.

The FastAPI sidecar must run with `IVYEA_OPS_HOST=0.0.0.0` and expose its own
port, data directory, credentials, IvyeaAgent installation, Python
dependencies, CLI tools, and external API credentials. Keep the sidecar on a
private network; `IVYEA_OPS_BACKEND_URL` is a server-only environment variable
and must not be put in client-side build variables.

Without `IVYEA_OPS_BACKEND_URL`, the UI and health endpoint still start, phase-
one auth remains usable with its local configuration, and unmigrated business
API calls return HTTP 503 with a diagnostic hint. This is deliberate: it
prevents a Node-only deployment from claiming to provide database-backed or
store-connected operations that are not present in the image.

## Validation and safety

The migration tests use temporary SQLite directories, bcrypt fixture hashes,
and a local HTTP server. They verify the Python session token vector, admin
login/me/verify/logout, pending-to-active approval, suspended-user rejection,
CSRF origins, failure throttling, tampered/expired cookies, sidecar proxying,
and the explicit 503 boundary. They do not log in to Amazon, call a real store,
write production data, or invoke external model/ERP services.

The full Python test suite still requires the source project's Python virtual
environment. Docker image builds require a working local Docker daemon. Those
checks must be rerun in an environment that provides the missing tools before
release.

## Original deployment path

The traditional local and server path remains available:

```bash
bash scripts/install.sh
bash scripts/build.sh
bash scripts/start.sh
```

The original Python image is preserved as `Dockerfile.fastapi`;
`docker-compose.yml` explicitly uses it and keeps the existing `/app/data`
volume. Use that path when the full application must run in one container. Use
the root `Dockerfile` for SKG's Node server contract and the phase-one local
auth slice.
