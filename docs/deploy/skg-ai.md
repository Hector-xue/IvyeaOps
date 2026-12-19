# SKG AI Node deployment

## Runtime contract

The checked-in `Dockerfile` starts a Node HTTP server from `node/server.mjs`.
It binds `HOST=0.0.0.0` and reads the platform-injected `PORT` (default `3000`).
`GET /api/health` is answered locally with `{ "status": "ok" }`, without
opening SQLite, invoking IvyeaAgent, contacting an external API, or touching a
store. `skg.deploy.json` declares the same host, dynamic port, readiness path,
one ephemeral replica, and the `node-server-dockerfile-v1` profile.

This is a Node edge deployment, not a full Node.js rewrite of IvyeaOps. The
business runtime still depends on the FastAPI sidecar described below; the
Node-only image cannot provide login, reports, store data, agents, terminal,
media, or other stateful business APIs by itself.

The SKG build should use the repository Dockerfile. The image runs:

```text
node node/server.mjs
```

The official SKG React/Vite/Nitro template uses `node .output/server/index.mjs`.
That command applies to a Nitro-generated project; this project has a small
built-in Node server, so its Dockerfile command is the equivalent direct Node
entry point.

## Build and run locally

```bash
npm run build
HOST=127.0.0.1 PORT=3000 npm start
curl -fsS http://127.0.0.1:3000/api/health
```

`npm run build` installs the existing locked React dependencies from
`client/package-lock.json` and runs the existing Vite build. It does not install
Python packages or start any service.

## Full IvyeaOps business APIs

The original FastAPI application remains the complete business runtime. The Node
server can be deployed as a same-origin edge when a reachable FastAPI service is
provided:

```bash
IVYEA_OPS_BACKEND_URL=http://ivyea-ops-api:8001 \
HOST=0.0.0.0 PORT=3000 npm start
```

For every `/api/*` request except `/api/health`, the Node server preserves the
method, path, query string, request body, cookies, authorization headers, and
response streaming. WebSocket upgrade requests under `/api/*` are tunneled to
the same sidecar URL. This covers the existing REST, SSE, and WebSocket client
boundary without duplicating the 70 FastAPI router modules.

The FastAPI sidecar must run with `IVYEA_OPS_HOST=0.0.0.0` and expose its own
port, data directory, credentials, IvyeaAgent installation, Python dependencies,
CLI tools, and external API credentials. Keep the sidecar on a private network;
`IVYEA_OPS_BACKEND_URL` is a server-only environment variable and must not be
put in client-side build variables.

Without `IVYEA_OPS_BACKEND_URL`, the UI and health endpoint still start, while
business API calls return HTTP 503 with a diagnostic hint. This is deliberate:
it prevents a Node-only deployment from claiming to provide database-backed or
store-connected operations that are not present in the container.

## Storage and safety

SKG's declared storage mode is ephemeral. The Node edge writes no application
state. Full stateful operation requires the FastAPI sidecar's persistent
`IVYEA_OPS_DATA_DIR` and its normal secret/password environment. Configure a
persistent volume for that sidecar before enabling any business API.

The Node health check and all migration validation commands use fixture data or
read-only source inspection. They do not log in to Amazon, call a real store,
write production data, or invoke external model/ERP services.

## Original deployment path

The traditional local and server path remains available:

```bash
bash scripts/install.sh
bash scripts/build.sh
bash scripts/start.sh
```

The original Python image is preserved as `Dockerfile.fastapi`; `docker-compose.yml`
explicitly uses it and keeps the existing `/app/data` volume. Use that path when
the full application must run in one container. Use the root `Dockerfile` for
SKG's Node server contract.
