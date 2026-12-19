# SKG AI / Coolify deployment

This repository uses the SKG `node-server-dockerfile-v1` contract. The production
process is the Node server in `node/server.mjs`, started with
`node .output/server/index.mjs` by the official Nitro template or with
`node node/server.mjs` by this repository's Dockerfile. The checked-in
`skg.deploy.json` is the source-of-truth readiness and runtime metadata.

For the exact deployment steps, sidecar configuration, and capability limits,
see [`docs/deploy/skg-ai.md`](docs/deploy/skg-ai.md).
