# SKG AI / Coolify deployment

This repository uses the SKG `node-server-dockerfile-v1` contract. The production
process is the Node server in `node/server.mjs`, started with
`node node/server.mjs` by this repository's Dockerfile. The checked-in
`skg.deploy.json` is the source-of-truth readiness and runtime metadata.

The Node 22 image currently provides the phase-one authentication slice:
`/api/auth/login`, `/api/auth/register`, `/api/auth/logout`, `/api/auth/me`, and
`/api/auth/verify`. It uses `node:sqlite`, `bcryptjs`, the existing users
SQLite schema, and a Python-compatible session cookie. A persistent data volume,
stable `IVYEA_OPS_SECRET`, and a matching admin bcrypt hash are required for
real use; the SKG metadata's ephemeral storage setting is appropriate only for
health/static smoke deployments.

All other business routes remain in the staged migration. Configure
`IVYEA_OPS_BACKEND_URL` for the FastAPI sidecar and share its
`IVYEA_OPS_DATA_DIR`, `users.sqlite3`, `hub_settings.json`, `IVYEA_OPS_SECRET`,
`IVYEA_OPS_PASSWORD_HASH`, and `IVYEA_OPS_USER` with the Node process. The
five local auth routes take precedence over the proxy; unmigrated REST, SSE,
WebSocket, setup, report, store, agent, terminal, media, and admin-management
routes still require the sidecar.

For the exact deployment steps, migration stages, sidecar configuration, and
capability limits, see [`docs/deploy/skg-ai.md`](docs/deploy/skg-ai.md) and
[`docs/decisions/0089-node-migration-roadmap-and-auth-slice.md`](docs/decisions/0089-node-migration-roadmap-and-auth-slice.md).
