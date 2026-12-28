# ═══════════════════════════════════════════════════════════════════
# IvyeaOps Dockerfile — with IvyeaAgent built-in
# ═══════════════════════════════════════════════════════════════════

# ── Stage 1: Frontend build ────────────────────────────────────────
FROM node:22-alpine AS frontend-build

WORKDIR /build
COPY client/package.json client/package-lock.json ./
RUN npm ci --ignore-scripts
COPY client/ ./
RUN npm run build

# Build the service in an isolated environment at its final absolute path.
FROM python:3.12-slim-trixie AS python-build
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates
COPY scripts/windows_pip.py scripts/stage_runtime.py ./scripts/
RUN python -IB -c 'import sys; assert sys.version_info[:3] >= (3, 12, 16) and sys.version_info[:2] == (3, 12)' && \
    python -IB -m venv --without-pip /opt/ivyea && \
    /opt/ivyea/bin/python -IB scripts/windows_pip.py --install /opt/ivyea
ENV PATH="/opt/ivyea/bin:${PATH}"
# Python dependencies for IvyeaOps
COPY server/requirements.txt ./server/requirements.txt
COPY server/locks/ ./server/locks/
RUN pip install --no-cache-dir -r server/requirements.txt -c server/locks/linux-312.txt

# Built-in IvyeaAgent runtime (Agent + knowledge base + local retrieval).
ARG IVYEA_AGENT_REPO=https://github.com/Hector-xue/ivyea-agent.git
ARG IVYEA_AGENT_REF
ARG IVYEA_AGENT_SHA
RUN python -c 'import re,sys; sys.exit(not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", sys.argv[1]))' "$IVYEA_AGENT_REF"
RUN test -z "$IVYEA_AGENT_SHA" || python -IB -c 'import re,sys; sys.exit(not re.fullmatch("[0-9a-f]{40}", sys.argv[1]))' "$IVYEA_AGENT_SHA"
RUN pip install --no-cache-dir -c server/locks/linux-312.txt "git+${IVYEA_AGENT_REPO}@${IVYEA_AGENT_SHA:-${IVYEA_AGENT_REF}}" && pip check
RUN test -z "$IVYEA_AGENT_SHA" || python -IB -c 'import importlib.metadata as md,json,sys; d=json.loads(md.distribution("ivyea-agent").read_text("direct_url.json")); sys.exit(not (d["url"]==sys.argv[1] and d["vcs_info"]["commit_id"]==sys.argv[2]))' "$IVYEA_AGENT_REPO" "$IVYEA_AGENT_SHA"

# Git remains a runtime feature for user workspaces and CLI operations.
FROM python:3.12-slim-trixie
# Keep the reviewed Debian line. Refresh these specific libraries even when
# inherited from an older base. Floors prevent regressions, not open CVEs.
RUN set -eu; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
        nginx curl procps git chromium fonts-noto-cjk util-linux libatomic1 libgl1 \
        libxml2 libsqlite3-0 libexpat1; \
    check_floor() { \
        actual="$(dpkg-query -W -f='${Version}' "$1")"; \
        echo "$1 $actual"; \
        dpkg --compare-versions "$actual" ge "$2"; \
    }; \
    check_floor libxml2 2.12.7+dfsg+really2.9.14-2.1+deb13u3; \
    check_floor libsqlite3-0 3.46.1-7+deb13u2; \
    check_floor libexpat1 2.9.0-1~deb13u1; \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY --from=python-build /opt/ivyea /opt/ivyea
ENV PATH="/opt/ivyea/bin:${PATH}"
ARG IVYEA_AGENT_REF
COPY server/requirements.txt ./server/requirements.txt
COPY server/locks/ ./server/locks/
RUN python -IB -m pip check
COPY server/app/core/browser_driver.py ./server/app/core/browser_driver.py
RUN python -c 'import importlib.metadata as md,ivyea_agent,sys; sys.exit(not ("v"+md.version("ivyea-agent")=="v"+ivyea_agent.__version__==sys.argv[1]))' "$IVYEA_AGENT_REF"
COPY scripts/dependency_contract.py ./scripts/dependency_contract.py
RUN python scripts/dependency_contract.py --installed linux --container

# Copy backend source
COPY server/ ./server/

# Copy built frontend from stage 1
COPY --from=frontend-build /build/dist /app/client/dist

# Copy nginx config
COPY deploy/docker/nginx.conf /etc/nginx/nginx.conf

# Default environment
ENV IVYEA_OPS_DATA_DIR=/app/data
ENV IVYEA_OPS_HOST=0.0.0.0
ENV IVYEA_OPS_PORT=8001
ENV PYTHONUNBUFFERED=1
ENV PYTHONPATH=/app/server
ENV HOME=/home/ivyea
ENV IVYEA_HOME=/home/ivyea/.ivyea
ENV IVYEA_OPS_CONTROL_DIR=/app/control

# Create data directory
RUN groupadd -g 21073 ivyea && useradd -m -u 21073 -g ivyea ivyea && \
    install -d -o ivyea -g ivyea -m 0700 /app/data /app/control /home/ivyea/.ivyea /home/ivyea/.ivyea/knowledge /home/ivyea/.ivyea/models

# Expose ports
EXPOSE 80

# Entrypoint script
COPY deploy/docker/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

USER 21073:21073
ENTRYPOINT ["/entrypoint.sh"]
