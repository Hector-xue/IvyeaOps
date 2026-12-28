"""Offline release dependency checks. Use --wheels on the downloaded Windows directory."""
from __future__ import annotations

import argparse
from hashlib import sha256
from pathlib import Path
import re

from packaging.requirements import Requirement
from packaging.tags import compatible_tags, cpython_tags
from packaging.utils import canonicalize_name, parse_wheel_filename
from packaging.version import Version

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "server"


def check(condition, message):
    if not condition:
        raise ValueError(message)


def lock(platform):
    rows = {}
    for line in (SERVER / "locks" / (platform + "-312.txt")).read_text().splitlines():
        spec, *hashes = line.split()
        name, version = spec.split("==")
        key = canonicalize_name(name)
        check(key not in rows, f"duplicate {key}")
        check(all(re.fullmatch(r"--hash=sha256:[0-9a-f]{64}", h) for h in hashes), spec)
        check(bool(hashes) == (platform == "windows"), spec)
        rows[key] = (Version(version), set(hashes))
    return rows


def requirements(platform, minor):
    result = {}
    env = {"sys_platform": platform, "python_version": f"3.{minor}", "python_full_version": f"3.{minor}.16"}
    for row in (SERVER / "requirements.txt").read_text(encoding="utf-8").splitlines():
        if not row or row.startswith("#"):
            continue
        req = Requirement(row)
        if req.marker and not req.marker.evaluate(env):
            continue
        key = canonicalize_name(req.name)
        check(key not in result, f"ambiguous {platform}: {row}")
        result[key] = req.specifier
    return result


def matrix():
    for platform, target in (("windows", "win32"), ("linux", "linux"), ("macos", "darwin")):
        rows = lock(platform)
        for name, spec in requirements(target, 12).items():
            check(name in rows and rows[name][0] in spec, f"{platform}: {name} {spec}")
        for key in ("tzdata", "pywinpty", "colorama"):
            check((key in rows) == (target == "win32"), f"{platform}: {key}")
        check(("uvloop" in rows) == (target != "win32"), f"{platform}: uvloop")
        check("psd-tools" not in rows, "obsolete PSD parser reintroduced")
        for minor in (9, 10, 11, 12, 13, 14, 15):
            deps = requirements(target, minor)
            legacy = minor == 9
            for name, version in (
                ("fastapi", "0.128.8" if legacy else "0.135.4"),
                ("starlette", "0.49.3" if legacy else "1.3.1"),
                ("playwright", "1.60.0" if legacy else "1.66.1"),
            ):
                check(Version(version) in deps[name], f"{target} 3.{minor}: {name}")
            check(("eval-type-backport" in deps) == legacy, "Python 3.9 annotation support")
            for name, old in (("idna", "2.10"), ("certifi", "2026.2.25"), ("cryptography", "49.0.0")):
                check(Version(old) not in deps[name], f"unsafe floor: {name}")
            if not legacy:
                for name, old in (("starlette", "0.52.1"), ("python-multipart", "0.0.20"), ("anyio", "4.12.1"),
                                  ("imageio-ffmpeg", "0.6.0")):
                    check(Version(old) not in deps[name], f"unsafe floor: {name}")
        print(platform, len(rows), "locked release packages")


def closure(platform, rows, dependencies):
    """Resolve only active runtime edges, including the declared uvicorn extra."""
    target = {"windows": "win32", "macos": "darwin", "linux": "linux"}[platform]
    env = {"sys_platform": target, "python_version": "3.12", "python_full_version": "3.12.16",
           "os_name": "nt" if platform == "windows" else "posix",
           "platform_system": {"win32": "Windows", "darwin": "Darwin", "linux": "Linux"}[target],
           "platform_machine": {"win32": "AMD64", "darwin": "arm64", "linux": "x86_64"}[target]}
    todo = [(n, "") for n in requirements(target, 12)]
    todo.append(("uvicorn", "standard"))
    seen = set()
    while todo:
        name, extra = todo.pop()
        if (name, extra) in seen:
            continue
        seen.add((name, extra))
        for raw in dependencies[name]:
            req = Requirement(raw)
            if req.marker and not req.marker.evaluate({**env, "extra": extra}):
                continue
            child = canonicalize_name(req.name)
            check(not req.url and child in rows and rows[child][0] in req.specifier,
                  f"{platform}: {name} requires {req}")
            todo.extend((child, item) for item in ["", *req.extras])
    unused = rows.keys() - {name for name, _ in seen}
    check(not unused, f"{platform}: unused packages {sorted(unused)}")


def installed(platform):
    from importlib.metadata import distribution
    import sys

    check(sys.version_info[:2] == (3, 12), "expected Python 3.12")
    check(sys.platform == {"windows": "win32", "macos": "darwin", "linux": "linux"}[platform],
          "wrong platform")
    import subprocess

    subprocess.run([sys.executable, "-IB", str(SERVER / "app/core/browser_driver.py")], check=True, timeout=45)
    rows = lock(platform)
    deps = {}
    for name, (version, _) in rows.items():
        pkg = distribution(name)
        check(Version(pkg.version) == version, f"{name}: expected {version}, got {pkg.version}")
        deps[name] = pkg.requires or []
    closure(platform, rows, deps)
    # Permanent negative controls. A constraints file alone does not verify the closure.
    for key in ("h11", "watchfiles", "pydantic-core"):
        incomplete = rows.copy()
        del incomplete[key]
        try:
            closure(platform, incomplete, deps)
        except ValueError as exc:
            check(key in str(exc), f"unexpected rejection: {exc}")
        else:
            raise ValueError(f"missing dependency accepted: {key}")
    print(platform, "installed runtime matches the lock; missing-dependency controls rejected")


def container_components():
    from importlib import metadata
    import subprocess
    import sys

    import imageio_ffmpeg
    import pip

    check(sys.prefix != sys.base_prefix and Version(pip.__version__) >= Version("26.3.1"), "unverified pip")
    # Inspect the installed files as well as pip's upstream component declaration.
    vendor = Path(pip.__file__).resolve().parent / "_vendor"
    pins = (vendor / "vendor.txt").read_text(encoding="utf-8").splitlines()
    declared = [s.strip() for s in pins if s.strip().startswith("setuptools==")]
    index_files = list(vendor.rglob("package_index.py"))
    try:
        actual = metadata.version("setuptools")
    except metadata.PackageNotFoundError:
        actual = None
    print("pip", pip.__version__, "vendor declarations", declared,
          "vendored package_index files", len(index_files), "installed setuptools", actual)
    check(not index_files, "review vendored setuptools package_index")
    check(actual is None or Version(actual) >= Version("78.1.1"), "outdated setuptools")
    media = Path(imageio_ffmpeg.get_ffmpeg_exe()).resolve(strict=True)
    check(media.is_relative_to(Path(sys.prefix).resolve()), "missing bundled ffmpeg")
    print("embedded", subprocess.check_output([str(media), "-version"], timeout=10, text=True).splitlines()[0])


def wheelhouse(path):
    from email.parser import BytesParser
    from zipfile import ZipFile

    deps = {}
    tags = set(cpython_tags((3, 12), ["cp312"], ["win_amd64"]))
    tags.update(compatible_tags((3, 12), "cp312", ["win_amd64"]))
    expected = lock("windows")
    for file in path.glob("*.whl"):
        name, version, _, supported = parse_wheel_filename(file.name)
        check(name in expected, f"unexpected or duplicate wheel: {file.name}")
        want, hashes = expected.pop(name)
        check(want == version and tags.intersection(supported), file.name)
        digest = sha256()
        with file.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        check("--hash=sha256:" + digest.hexdigest() in hashes, f"checksum: {file.name}")
        with ZipFile(file) as wheel:
            meta, = [n for n in wheel.namelist() if n.endswith(".dist-info/METADATA")]
            info = BytesParser().parsebytes(wheel.read(meta), headersonly=True)
            check(canonicalize_name(info["Name"]) == name and Version(info["Version"]) == want, file.name)
            deps[name] = info.get_all("Requires-Dist", [])
    check(not expected, f"missing {sorted(expected)}")
    closure("windows", lock("windows"), deps)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--wheels", type=Path)
    parser.add_argument("--installed", choices=("windows", "linux", "macos"))
    parser.add_argument("--container", action="store_true")
    args = parser.parse_args()
    matrix()
    if args.installed:
        installed(args.installed)
    if args.wheels:
        wheelhouse(args.wheels)
    if args.container:
        check(args.installed == "linux", "expected a Linux container")
        container_components()
