"""Generate the isolated amd64 Ubuntu LTS comparison from the same Dockerfile.

For CI only. Ubuntu packages and USNs apply to the distro interpreter. Do not
substitute this for the upstream CPython release or claim patch parity.
"""
from pathlib import Path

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
    if text.count("FROM ubuntu:24.04") == 3 and KEY in text:
        return text  # The default image now uses the reviewed Noble recipe.
    start = "FROM python:3.12-slim-trixie"
    if text.count(start) != 2:
        raise ValueError("review base changes")
    frontend, builder, runtime = text.split(start)
    builder = builder.replace("git ca-certificates", "git ca-certificates python3.12-venv")
    check = builder.index("RUN python -IB -c")
    builder = builder[:check] + "RUN python3.12 -IB " + builder[builder.index("-m venv --without-pip"):]
    return (frontend + KEY_STAGE.replace("SIGNER", KEY) + "FROM ubuntu:24.04" + builder
            + RUNTIME + runtime[runtime.index("COPY --from=python-build"):])


def separate_installer(recipe):
    """QA only. Install into a clean target from another environment.

    Preserve the verified toolchain in the builder. Mount it read-only for the
    same final-stage checks without shipping it to the unprivileged server.
    """
    if ("--install /opt/build-tools" in recipe and "source=/opt/build-tools,target=/opt/build-tools,ro" in recipe
            and "--install /opt/ivyea" not in recipe):
        return recipe
    command = "/opt/build-tools/bin/python -IB -m pip --python /opt/ivyea/bin/python"
    mount = "RUN --mount=type=bind,from=python-build,source=/opt/build-tools,target=/opt/build-tools,ro "
    for before, after, count in (
        ("/opt/ivyea/bin/python -IB scripts/windows_pip.py --install /opt/ivyea",
         "python3.12 -IB -m venv --without-pip /opt/build-tools && "
         "/opt/build-tools/bin/python -IB scripts/windows_pip.py --install /opt/build-tools", 1),
        ("RUN pip install", "RUN " + command + " install", 2),
        ("&& pip check", "&& " + command + " check", 1),
        ("RUN python -IB -m pip check", mount + command + " check", 1),
        ("RUN python scripts/dependency_contract.py --installed linux --container",
         mount + "PYTHONPATH=/opt/build-tools/lib/python3.12/site-packages "
         "python -B scripts/dependency_contract.py --installed linux --container\n"
         "RUN python -IB -c 'import importlib.util as u; assert all(u.find_spec(n) is None "
         "for n in (\"pip\",\"setuptools\",\"wheel\"))' && "
         "python -IB scripts/dependency_contract.py --installed linux", 1),
    ):
        if recipe.count(before) != count:
            raise ValueError("review changed installation recipe")
        recipe = recipe.replace(before, after)
    return recipe


if __name__ == "__main__":
    import argparse
    cli = argparse.ArgumentParser()
    cli.add_argument("dockerfile", type=Path)
    cli.add_argument("--separate-installer", action="store_true")
    args = cli.parse_args()
    result = generate(args.dockerfile.read_text(encoding="utf-8"))
    print(separate_installer(result) if args.separate_installer else result, end="")
