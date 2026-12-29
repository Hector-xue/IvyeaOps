"""Use the same verified pip as offline staging before accessing package indexes.

The release bundle keeps installation tools separate from application wheels.
Only a source installation may fetch the exact wheel from the selected CDN.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata as metadata
import os
from pathlib import Path
import runpy
import subprocess
import sys
import sysconfig
import tempfile
from urllib.request import urlopen

STAGING = runpy.run_path(str(Path(__file__).with_name("stage_runtime.py")))
VERSION, HASHES = STAGING["TOOLS"]["pip"]
WHEEL = f"pip-{VERSION}-py3-none-any.whl"
CDN_PATH = "/packages/81/58/267b69da183283de67d6f1567dca30b7725f556a5a96451a096e426097e4/"
LIMIT = 4 * 1024 * 1024


def read_wheel(offline: Path | None, mirror: bool) -> bytes:
    if offline is not None:
        with (offline / WHEEL).open("rb") as stream:
            data = stream.read(LIMIT + 1)
    else:
        origin = "https://pypi.tuna.tsinghua.edu.cn" if mirror else "https://files.pythonhosted.org"
        with urlopen(origin + CDN_PATH + WHEEL, timeout=45) as response:
            data = response.read(LIMIT + 1)
    if len(data) > LIMIT or hashlib.sha256(data).hexdigest() not in HASHES:
        raise ValueError("Unexpected pip wheel checksum")
    return data


def install(venv: Path, offline: Path | None, mirror: bool) -> None:
    if sys.prefix == sys.base_prefix or not os.path.samefile(venv, sys.prefix):
        raise ValueError("Expected the application virtual environment")
    data = read_wheel(offline, mirror)
    with tempfile.TemporaryDirectory(dir=venv) as scratch:
        wheel = Path(scratch).resolve() / WHEEL
        wheel.write_bytes(data)
        env = dict(os.environ, PIP_CONFIG_FILE=os.devnull)
        subprocess.run([
            sys.executable, "-IB", "-c", STAGING["BOOTSTRAP"], str(venv.resolve()), str(wheel),
            "--isolated", "--no-input", "--no-cache-dir", "--disable-pip-version-check",
            "install", "--no-index", "--no-deps", "--force-reinstall", str(wheel),
        ], env=env, check=True, timeout=120)
    subprocess.run([
        sys.executable, "-IB", "-c",
        'import importlib.metadata as md, pip, sys; '
        'sys.exit(not (md.version("pip") == pip.__version__ == sys.argv[1]))', VERSION,
    ], check=True, timeout=30)
    print(f"Verified pip {VERSION}")


def current_enough(version: str) -> bool:
    parts = version.split(".")
    return all(p.isdecimal() for p in parts) and tuple(map(int, parts)) >= tuple(map(int, VERSION.split(".")))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--bundle", type=Path)
    mode.add_argument("--install", type=Path)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--offline", type=Path)
    source.add_argument("--mirror", action="store_true")
    parser.add_argument("--component", action="store_true")
    args = parser.parse_args()
    if args.component:
        if args.install is None:
            parser.error("--component requires --install")
        if sys.version_info[:2] != (3, 12) or sysconfig.get_platform() != "win-amd64":
            return
        try:
            if current_enough(metadata.version("pip")):
                return
        except metadata.PackageNotFoundError:
            pass
    if args.bundle is not None:
        data = read_wheel(args.offline, args.mirror)
        args.bundle.mkdir(parents=True, exist_ok=False)
        (args.bundle / WHEEL).write_bytes(data)
    else:
        install(args.install, args.offline, args.mirror)


if __name__ == "__main__":
    main()
