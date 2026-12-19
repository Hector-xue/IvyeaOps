# SKG AI / Coolify deployment

This repository uses the SKG `node-server-dockerfile-v1` contract. The production
process is the Node server in `node/server.mjs`, started with `node node/server.mjs`
by the repository Dockerfile. The checked-in `skg.deploy.json` is the source of
truth for readiness and runtime metadata.

The Node 22 image currently provides two local migration slices:

- phase-one authentication: `/api/auth/login`, `/api/auth/register`,
  `/api/auth/logout`, `/api/auth/me`, and `/api/auth/verify`;
- phase-two reads: `/api/settings`, `/api/connections/sources`,
  `/api/data-sources`, and `/api/data-sources/configured`.

The read slice uses the shared Node SQLite boundary, redacts settings and custom
source credentials, reads the local connection cache, and never performs supplier
probes or MCP commands. `checking` is empty because the Node path does not start
the FastAPI background refresh. `enc:v1:` settings remain masked until the
AES-GCM/key migration is implemented.

All other business routes remain in the staged migration. Configure
`IVYEA_OPS_BACKEND_URL` for the FastAPI sidecar and share its
`IVYEA_OPS_DATA_DIR`, `users.sqlite3`, `hub_settings.json`,
`connections_state.json`, `IVYEA_OPS_SECRET`, `IVYEA_OPS_PASSWORD_HASH`, and
`IVYEA_OPS_USER` with the Node process. Local auth and the four phase-two GET
routes take precedence over the proxy; settings writes, setup, source writes and
probes, `connections` refresh, reports, store, agent, terminal, media, admin
management, SSE, WebSocket, desktop, and Windows paths still require the
sidecar or the original Python deployment.

The SKG metadata still declares ephemeral storage to match the platform contract.
Use a persistent volume for real state. For exact deployment steps, migration
stages, sidecar configuration, and capability limits, see
[`docs/deploy/skg-ai.md`](docs/deploy/skg-ai.md),
[`docs/decisions/0089-node-migration-roadmap-and-auth-slice.md`](docs/decisions/0089-node-migration-roadmap-and-auth-slice.md),
and [`docs/decisions/0090-node-phase-two-read-slice.md`](docs/decisions/0090-node-phase-two-read-slice.md).
