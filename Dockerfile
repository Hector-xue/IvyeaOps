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

# Export only the reviewed key into the browser repository's own keyring.
FROM ubuntu:24.04 AS browser-key
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates gpg gpg-agent curl && \
    curl -fsSL https://dl.google.com/linux/linux_signing_key.pub -o /tmp/signer && \
    gpg --batch --import /tmp/signer && \
    gpg --batch --export EB4C1BFD4F042F6DDDCCEC917721F63BD38B4796 > /google.gpg && test -s /google.gpg

# Use the same distro interpreter and the final absolute venv path in both stages.
FROM ubuntu:24.04 AS python-build
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates python3.12-venv
COPY scripts/windows_pip.py scripts/stage_runtime.py ./scripts/
RUN python3.12 -IB -m venv --without-pip /opt/ivyea && \
    python3.12 -IB -m venv --without-pip /opt/build-tools && \
    /opt/build-tools/bin/python -IB scripts/windows_pip.py --install /opt/build-tools
ENV PATH="/opt/ivyea/bin:${PATH}"
# Python dependencies for IvyeaOps
COPY server/requirements.txt ./server/requirements.txt
COPY server/locks/ ./server/locks/
RUN /opt/build-tools/bin/python -IB -m pip --python /opt/ivyea/bin/python install --no-cache-dir -r server/requirements.txt -c server/locks/linux-312.txt

# Built-in IvyeaAgent runtime (Agent + knowledge base + local retrieval).
ARG IVYEA_AGENT_REPO=https://github.com/Hector-xue/ivyea-agent.git
ARG IVYEA_AGENT_REF
ARG IVYEA_AGENT_SHA
COPY .github/agent-release.json ./agent-release.json
# Caller-provided release coordinates must agree with the reviewed pair.
RUN python -IB - "$IVYEA_AGENT_REPO" "$IVYEA_AGENT_REF" "$IVYEA_AGENT_SHA" <<'PY'
import json, re, sys
from pathlib import Path
repo, tag, sha = sys.argv[1:]
lock = json.loads(Path("agent-release.json").read_bytes())
if (repo != "https://github.com/Hector-xue/ivyea-agent.git"
        or not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag) or tag != lock["tag"]
        or not re.fullmatch("[0-9a-f]{40}", lock["sha"]) or (sha and sha != lock["sha"])):
    raise SystemExit("IvyeaAgent source or version differs from the release lock")
Path("agent.sha").write_text(lock["sha"])
PY
# Lock the extra dependencies of the bundled Agent on the scanned architecture.
RUN set -eu; IVYEA_AGENT_SHA="$(cat agent.sha)"; \
    set --; if [ "$(dpkg --print-architecture)" = amd64 ]; then set -- -c server/locks/agent-linux-amd64-312.txt; fi; \
    /opt/build-tools/bin/python -IB -m pip --python /opt/ivyea/bin/python install --no-cache-dir --no-compile -c server/locks/linux-312.txt "$@" "git+${IVYEA_AGENT_REPO}@${IVYEA_AGENT_SHA}" && \
    /opt/build-tools/bin/python -IB -m pip --python /opt/ivyea/bin/python check && \
    python -IB -c 'import importlib.metadata as md,json,sys; d=json.loads(md.distribution("ivyea-agent").read_text("direct_url.json")); sys.exit(not (d["url"]==sys.argv[1] and d["vcs_info"]["commit_id"]==d["vcs_info"]["requested_revision"]==sys.argv[2]))' "$IVYEA_AGENT_REPO" "$IVYEA_AGENT_SHA"

# Ubuntu backports security updates. Compare Noble package revisions, not CPython micro versions.
FROM ubuntu:24.04
COPY --from=browser-key /google.gpg /etc/apt/keyrings/browser.gpg
RUN set -eu; \
    export DEBIAN_FRONTEND=noninteractive; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
        ca-certificates python3.12 nginx curl procps git fonts-noto-cjk tzdata \
        util-linux libatomic1 libgl1 libxml2 libsqlite3-0 libcryptsetup12 libexpat1 login passwd \
        dpkg perl-base libc6 libc-bin; \
    check_floor() { \
        actual="$(dpkg-query -W -f='${Version}' "$1")"; \
        echo "$1 $actual"; \
        dpkg --compare-versions "$actual" ge "$2"; \
    }; \
    check_floor dpkg 1.22.6ubuntu6.7; \
    check_floor perl-base 5.38.2-3.2ubuntu0.9; \
    check_floor libc6 2.39-0ubuntu8.14; \
    check_floor libc-bin 2.39-0ubuntu8.14; \
    check_floor python3.12 3.12.3-1ubuntu0.19; \
    check_floor libxml2 2.9.14+dfsg-1.3ubuntu3.10; \
    check_floor libsqlite3-0 3.45.1-1ubuntu2.15; \
    check_floor libcryptsetup12 2:2.7.0-1ubuntu4.4; \
    check_floor libexpat1 2.6.1-2ubuntu0.10; \
    check_floor login 1:4.13+dfsg1-4ubuntu3.4; \
    check_floor passwd 1:4.13+dfsg1-4ubuntu3.4; \
    if [ "$(dpkg --print-architecture)" = amd64 ]; then \
        echo 'deb [arch=amd64 signed-by=/etc/apt/keyrings/browser.gpg] https://dl.google.com/linux/chrome/deb/ stable main' > /etc/apt/sources.list.d/browser.list; \
        apt-get update; apt-get install -y --no-install-recommends google-chrome-stable; \
        check_floor google-chrome-stable 159.0.8154.112; \
        ln -s /usr/bin/google-chrome-stable /usr/bin/chromium; \
    fi; \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY --from=python-build /opt/ivyea /opt/ivyea
ENV PATH="/opt/ivyea/bin:${PATH}"
ARG IVYEA_AGENT_REF
COPY server/requirements.txt ./server/requirements.txt
COPY server/locks/ ./server/locks/
RUN --mount=type=bind,from=python-build,source=/opt/build-tools,target=/opt/build-tools,ro \
    /opt/build-tools/bin/python -IB -m pip --python /opt/ivyea/bin/python check
COPY server/app/core/browser_driver.py ./server/app/core/browser_driver.py
RUN python -IB -c 'import importlib.metadata as md,ivyea_agent,sys; sys.exit(not ("v"+md.version("ivyea-agent")=="v"+ivyea_agent.__version__==sys.argv[1]))' "$IVYEA_AGENT_REF"
COPY scripts/dependency_contract.py ./scripts/dependency_contract.py
RUN --mount=type=bind,from=python-build,source=/opt/build-tools,target=/opt/build-tools,ro \
    PYTHONPATH=/opt/build-tools/lib/python3.12/site-packages python -B scripts/dependency_contract.py --installed linux --container
RUN python -IB -c 'import importlib.util as u; assert all(u.find_spec(n) is None for n in ("pip","setuptools","wheel"))'
RUN python scripts/dependency_contract.py --installed linux

# Retain Chromium on architectures without an official Chrome Debian package.
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/ivyea-browsers
RUN set -eu; if [ "$(dpkg --print-architecture)" != amd64 ]; then \
        python -IB -m playwright install --with-deps --no-shell chromium; \
        browser="$(python -IB -c 'from playwright.sync_api import sync_playwright; p = sync_playwright().start(); print(p.chromium.executable_path); p.stop()')"; \
        test -x "$browser"; ln -s "$browser" /usr/bin/chromium; \
        rm -rf /var/lib/apt/lists/*; \
    fi

# CVE-2026-137940. Keep the entire Pillow distribution for inspection. Restrict
# the arithmetic modules and cached copies to root until a fixed wheel is locked.
RUN set -eu; pil=/opt/ivyea/lib/python3.12/site-packages/PIL; \
    chmod 0600 "$pil"/ImageMath.py "$pil"/_imagingmath*.so; \
    find "$pil" -name 'ImageMath*.pyc' -exec chmod 0600 '{}' +
ENV IVYEA_OPS_IMMUTABLE_IMAGE=1

# Copy backend source
COPY server/ ./server/
COPY VERSION ./VERSION
COPY skills/ ./skills/
COPY docs/*.md ./docs/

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
