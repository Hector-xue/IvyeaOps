"""Probe the actual Playwright Node. Optional private libatomic for minimal Linux x86_64.

For offline EL9: verify the signature on CentOS Stream libatomic-11.5.0-17.el9.x86_64,
extract usr/lib64/libatomic.so.1.2.0 and point IVYEA_OPS_LIBATOMIC_FILE at that file
during scripts/install.sh. Never alter host libraries, PATH or the wheel's executable.
"""
from __future__ import annotations

from hashlib import sha256
from importlib.metadata import version
import os
from pathlib import Path
import platform
import shlex
import subprocess
import sys


LIB_SHA = "c75174b3f123e97a38581eb7ee0594b22ab1aaa25a785e590b7d0c9c766ab1ec"
LOADER = "/lib64/ld-linux-x86-64.so.2"


def _node():
    import playwright
    return Path(playwright.__file__).resolve().parent / "driver" / ("node.exe" if os.name == "nt" else "node")


def _private_dir():
    return Path(sys.prefix).resolve() / "ivyea-playwright"


def _compatible():
    return (sys.platform == "linux" and platform.machine() == "x86_64" and sys.prefix != sys.base_prefix
            and Path(LOADER).is_file())


def _wrapper(folder):
    args = shlex.join([LOADER, "--library-path", str(folder), str(_node())])
    return f'#!/bin/sh\nexec {args} "$@"\n'.encode()


def _library(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 128 * 1024:
        raise ValueError("expected a regular libatomic file")
    data = path.read_bytes()
    if sha256(data).hexdigest() != LIB_SHA:
        raise ValueError("libatomic checksum mismatch")
    return data


def stage_library(source):
    if not _compatible():
        raise ValueError("unsupported private libatomic platform")
    data = _library(source)
    folder = _private_dir()
    if sys.platform == "linux" and any(char in str(folder) for char in ":;$"):
        raise ValueError("invalid loader path")
    folder.mkdir(mode=0o700)
    with (folder / "libatomic.so.1").open("xb") as target:
        target.write(data)
    script = folder / "node"
    with script.open("xb") as target:
        target.write(_wrapper(folder))
    script.chmod(0o700)


def activate_driver():
    """Use the wheel's Node with a private loader only for an explicitly staged venv."""
    folder = _private_dir()
    if not _compatible() or not (folder.exists() or folder.is_symlink()):
        return
    script = folder / "node"
    if (folder.is_symlink() or not folder.is_dir() or set(folder.iterdir()) != {script, folder / "libatomic.so.1"}
            or script.is_symlink() or not script.is_file() or script.read_bytes() != _wrapper(folder)):
        raise ValueError("invalid private Playwright loader")
    _library(folder / "libatomic.so.1")
    os.environ["PLAYWRIGHT_NODEJS_PATH"] = str(script)


def verify_node(expected):
    node = os.environ.get("PLAYWRIGHT_NODEJS_PATH", str(_node()))
    actual = subprocess.check_output([node, "--version"], text=True, timeout=10).strip()
    if expected == "1.66.1" and actual != "v26.15.1":
        raise ValueError(f"unexpected embedded Node {actual}")
    sys.stderr.write(f"Playwright {expected}, embedded Node {actual}\n")


def check():
    from playwright.sync_api import sync_playwright
    expected = "1.60.0" if sys.version_info < (3, 10) else "1.66.1"
    if version("playwright") != expected:
        raise ValueError(f"expected Playwright {expected}")
    os.environ.pop("PLAYWRIGHT_NODEJS_PATH", None)
    source = os.environ.get("IVYEA_OPS_LIBATOMIC_FILE")
    if sys.argv[1:] == ["--prepare"] and source and not _private_dir().exists():
        stage_library(Path(source))
    activate_driver()
    verify_node(expected)
    with sync_playwright() as api:
        if api.chromium.name != "chromium":
            raise ValueError("Chromium driver failed")
    if sys.argv[1:] == ["--prepare"]:
        sys.stdout.write(os.environ.get("PLAYWRIGHT_NODEJS_PATH", ""))


if __name__ == "__main__":
    check()
