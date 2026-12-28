"""Generate the isolated amd64 Ubuntu LTS comparison from the same Dockerfile.

For CI only. Ubuntu packages and USNs apply to the distro interpreter. Do not
substitute this for the upstream CPython release or claim patch parity.
"""
from pathlib import Path
import sys

KEY = "EB4C1BFD4F042F6DDDCCEC917721F63BD38B4796"
KEY_STAGE = r"""
FROM ubuntu:24.04 AS browser-key
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates gpg gpg-agent curl && \
    curl -fsSL https://dl.google.com/linux/linux_signing_key.pub -o /tmp/signer && \
    gpg --batch --import /tmp/signer && gpg --batch --export SIGNER > /google.gpg && test -s /google.gpg

"""
RUNTIME = r"""FROM ubuntu:24.04
COPY --from=browser-key /google.gpg /etc/apt/keyrings/browser.gpg
RUN set -eu; \
    apt-get update; \
    apt-get install -y --no-install-recommends ca-certificates python3.12 nginx curl procps git \
        fonts-noto-cjk util-linux libatomic1 libgl1 libxml2 libsqlite3-0 libexpat1; \
    apt-get install -y --only-upgrade --no-install-recommends login passwd; \
    for pkg in login passwd; do \
        actual="$(dpkg-query -W -f='${Version}' "$pkg")"; \
        dpkg --compare-versions "$actual" ge 1:4.13+dfsg1-4ubuntu3.4; \
        echo "USN-9867-1 $pkg $actual"; \
    done; \
    dpkg --compare-versions "$(dpkg-query -W -f='${Version}' libxml2)" ge 2.9.14+dfsg-1.3ubuntu3.8; \
    echo 'deb [arch=amd64 signed-by=/etc/apt/keyrings/browser.gpg] https://dl.google.com/linux/chrome/deb/ stable main' >/etc/apt/sources.list.d/browser.list; \
    apt-get update; apt-get install -y --no-install-recommends google-chrome-stable; \
    ln -s /usr/bin/google-chrome-stable /usr/bin/chromium; \
    dpkg-query -W python3.12 libxml2 libsqlite3-0 libexpat1 google-chrome-stable; \
    rm -rf /var/lib/apt/lists/*
WORKDIR /app
"""


def generate(text):
    start = "FROM python:3.12-slim-trixie"
    if text.count(start) != 2:
        raise ValueError("review base changes")
    frontend, builder, runtime = text.split(start)
    builder = builder.replace("git ca-certificates", "git ca-certificates python3.12-venv")
    check = builder.index("RUN python -IB -c")
    builder = builder[:check] + "RUN python3.12 -IB " + builder[builder.index("-m venv --without-pip"):]
    return (frontend + KEY_STAGE.replace("SIGNER", KEY) + "FROM ubuntu:24.04" + builder
            + RUNTIME + runtime[runtime.index("COPY --from=python-build"):])


if __name__ == "__main__":
    print(generate(Path(sys.argv[1]).read_text(encoding="utf-8")), end="")
