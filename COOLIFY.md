# SKG AI / Coolify deployment

This repository uses the SKG `node-server-dockerfile-v1` contract. The production
process is the Node server in `node/server.mjs`, started with `node node/server.mjs`
by the repository Dockerfile. The checked-in `skg.deploy.json` is the source of
truth for readiness and runtime metadata.

The Node 22 image currently provides three local migration slices:

- phase-one authentication: `/api/auth/login`, `/api/auth/register`,
  `/api/auth/logout`, `/api/auth/me`, and `/api/auth/verify`;
- phase-two reads: `/api/settings`, `/api/connections/sources`,
  `/api/data-sources`, and `/api/data-sources/configured`;
- phase-three settings core: admin-only `PATCH /api/settings`, Python-compatible
  AES-256-GCM encryption/decryption, atomic settings persistence, retired-slot
  preservation, and the one-time `models_migrated` migration.

The local settings/data-source GET routes and `PATCH /api/settings` require an
admin session (401 without a session, 403 for a non-admin active user).
`GET /api/connections/sources` only requires login. The Node path uses the shared
SQLite boundary, decrypts `enc:v1:` values with `data/.master.key`, preserves
legacy plaintext until the next save, and never performs supplier probes or MCP
commands. `data/.master.key` is created with mode `0600` and must be backed up
with `hub_settings.json`.

The core PATCH only persists the settings file. Hermes, IvyeaAgent, SIF
autoconfiguration, Feishu synchronization, settings probes/actions, data-source
writes/OAuth, setup, and all other business routes remain in the staged
migration. Configure `IVYEA_OPS_BACKEND_URL` for the FastAPI sidecar and share
its `IVYEA_OPS_DATA_DIR`, `users.sqlite3`, `hub_settings.json`,
`connections_state.json`, `.master.key`, `IVYEA_OPS_SECRET`,
`IVYEA_OPS_PASSWORD_HASH`, and `IVYEA_OPS_USER` with the Node process. Local
routes take precedence over the proxy; the remaining paths still require the
sidecar or the original Python deployment.

The SKG metadata still declares ephemeral storage to match the platform contract.
Use a persistent volume for real state. For exact deployment steps, migration
stages, sidecar configuration, and capability limits, see
[`docs/deploy/skg-ai.md`](docs/deploy/skg-ai.md),
[`docs/decisions/0089-node-migration-roadmap-and-auth-slice.md`](docs/decisions/0089-node-migration-roadmap-and-auth-slice.md),
and [`docs/decisions/0090-node-phase-two-read-slice.md`](docs/decisions/0090-node-phase-two-read-slice.md).
