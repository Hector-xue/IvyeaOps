"""Stage a service-only CPython 3.12 candidate without selecting or starting it.

Run python3.12 -IB scripts/stage_runtime.py --help. Use a private, trusted,
empty parent directory. Never stage inside a live deployment or data directory.
Obtain the manifest digest independently of the offline media. Each manifest
line must contain the official PyPI SHA-256, two spaces and the wheel basename.
Only the final receipt indicates successful installation. If interrupted, keep
the failed directory for diagnosis and retry with a different destination.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from zipfile import BadZipFile, ZipFile

ROOT = Path(__file__).resolve().parents[1]
CONTRACT = ROOT / "scripts" / "dependency_contract.py"
READY = ".ivyea-runtime-ready.json"
# Pure-Python tooling, separate from the application locks. Verify the pip
# bootstrap itself before importing it, including on hosts with an older pip.
TOOLS = {
    "pip": ("26.3.1", {"5a08f47025d7d2502ca1434017098ba9ad26ab253cbfde8065aa4accc0d22afb"}),
    "packaging": ("26.4", {"81383611a09c1bc0b08b76e0fd5829d7c6824c65b27a6aee339da133f4233ea2"}),
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def target_platform():
    require(sys.implementation.name == "cpython" and sys.version_info[:2] == (3, 12) and sys.version_info[:3] >= (3, 12, 16)
            and getattr(sys.version_info, "releaselevel", "final") == "final",
            "This isolated candidate requires CPython 3.12.16 or a later stable 3.12 patch")
    target = {"linux": "linux", "darwin": "macos", "win32": "windows"}.get(sys.platform)
    require(target, "Unsupported target platform")
    if target == "windows":
        require(platform.machine().lower() in {"amd64", "x86_64"} and sys.maxsize > 2**32,
                "Windows lock requires x64 Python")
    return target


def package_name(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def pins(lock):
    rows = TOOLS.copy()
    for line in lock.decode("ascii").splitlines():
        spec, *hashes = line.split()
        name, version = spec.split("==")
        key = package_name(name)
        require(key not in rows, f"Duplicate lock package: {key}")
        require(all(re.fullmatch(r"--hash=sha256:[0-9a-f]{64}", h) for h in hashes),
                f"Invalid lock checksum: {key}")
        rows[key] = (version, {h.split(":")[1] for h in hashes})
    return rows


def read_manifest(data, digest, expected):
    require(hashlib.sha256(data).hexdigest() == digest, "Untrusted manifest digest")
    files = {}
    for line in data.decode("ascii").splitlines():
        match = re.fullmatch(r"([a-f0-9]{64})  ([a-zA-Z0-9_.+]+(?:-[a-zA-Z0-9_.+]+){4,5}\.whl)", line)
        require(match, "Expected SHA-256, two spaces and a wheel basename")
        checksum, filename = match.groups()
        name, version = filename.split("-")[:2]
        key = package_name(name)
        require(key in expected and key not in files, f"Unexpected or duplicate wheel: {filename}")
        want, allowed = expected[key]
        require(version == want and (not allowed or checksum in allowed), f"Lock mismatch: {filename}")
        files[key] = (filename, checksum)
    require(files.keys() == expected.keys(), f"Missing wheels: {sorted(expected.keys() - files.keys())}")
    return files


def reject_unc(path):
    # Even stat/resolve may initiate an outbound request for a UNC path.
    require(not str(path).startswith(("\\\\", "//")), "UNC paths are not supported")


def local(path):
    reject_unc(path)
    # Reject symlinks, junctions and traversal, including parent components.
    require(path.is_absolute() and path.resolve(strict=True) == path, f"Expected a private local path: {path}")


def check_destination(destination, wheels):
    require(destination.is_absolute() and destination.name not in {"", ".", ".."}, "Use a new absolute destination")
    local(destination.parent)
    # Mirror config._detect_root and skill_paths without importing the app,
    # opening its .env, or initializing a database in the target installation.
    protected = [Path.home() / ".ivyea", Path.home() / ".hermes", wheels]
    deployments = [ROOT]
    explicit = os.getenv("IVYEA_OPS_ROOT", "").strip()
    if explicit:
        deployments.append(Path(explicit).expanduser())
    for base in deployments:
        protected.extend(base / child for child in ("server", "data", "skills"))
    for name in ("IVYEA_OPS_DATA_DIR", "IVYEA_HOME", "VIRTUAL_ENV", "CONDA_PREFIX",
                 "IVYEA_OPS_SKILLS_ROOT", "IVYEA_OPS_STUDIO_ROOT", "HERMES_HOME"):
        if os.environ.get(name):
            raw = Path(os.environ[name])
            protected.extend((raw, raw.expanduser()))
    # System prefixes such as /usr or / are not virtual environments.
    if sys.prefix != sys.base_prefix:
        protected.append(Path(sys.prefix))
    for root in protected:
        reject_unc(root)
        root = root.resolve()
        require(destination != root and root not in destination.parents and destination not in root.parents,
                "Protected destination")
    require(not any((p / "pyvenv.cfg").exists() for p in destination.parents),
            "Do not stage inside an existing environment")


def snapshot(source, work, files):
    require({p.name for p in source.glob("*.whl")} == {name for name, _ in files.values()},
            "Wheelhouse differs from manifest")
    reserve = 64 * 1024**2
    compressed = 0
    for filename, _ in files.values():
        original = source / filename
        local(original)
        require(original.is_file(), f"Not a regular wheel: {filename}")
        compressed += original.stat().st_size
    require(shutil.disk_usage(work).free >= compressed + reserve, "Insufficient space for wheel snapshot")
    unpacked = 0
    for filename, checksum in files.values():
        original = source / filename
        local(original)
        require(original.is_file(), f"Not a regular wheel: {filename}")
        path = work / filename
        with original.open("rb") as src, path.open("xb") as dst:
            shutil.copyfileobj(src, dst)
        with path.open("rb") as stream:
            hasher = hashlib.sha256()
            for chunk in iter(lambda: stream.read(1024**2), b""):
                hasher.update(chunk)
            require(hasher.hexdigest() == checksum, f"Corrupt wheel: {filename}")
        with ZipFile(path) as wheel:
            unpacked += sum(member.file_size for member in wheel.infolist())
    require(shutil.disk_usage(work).free >= unpacked + reserve, "Insufficient space for staged runtime")


# The verified pip wheel must run under the new interpreter, even if the
# system Python has no ensurepip. Remove the temporary search path before pip
# enumerates installed packages. Never run an installer against the base prefix.
BOOTSTRAP = """
import os, runpy, sys
if sys.prefix == sys.base_prefix or not os.path.samefile(sys.prefix, sys.argv.pop(1)):
    raise SystemExit('Unexpected virtual environment')
sys.path.insert(0, sys.argv.pop(1))
import pip
sys.path.pop(0)
runpy.run_module('pip', run_name='__main__')
"""
INVENTORY = """
import importlib.metadata as md, json
from pathlib import Path
# In CPython 3.12 a lib64 -> lib alias can enumerate a distribution twice.
# Use the physical PathDistribution metadata location, never the package
# name/version, as the identity. Unknown distribution providers fail closed.
by_path = {}
for dist in md.distributions():
    location = Path(dist._path).resolve(strict=True)
    by_path[location] = (dist.name, dist.version)
print(json.dumps(sorted(by_path.values())))
"""


def install(destination, work, files, target, expected):
    # No inherited Python paths, pip options, proxy variables or credentials.
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "LANG", "LC_ALL")
           if k in os.environ}
    env.update(HOME=str(work), USERPROFILE=str(work), TMPDIR=str(work), TMP=str(work), TEMP=str(work),
               PIP_CONFIG_FILE=os.devnull)

    def run(executable, *args, capture=False):
        return subprocess.run([str(executable), "-IB", *args], check=True, cwd=work, env=env,
                              stdout=subprocess.PIPE if capture else None).stdout

    run(sys.executable, "-m", "venv", "--without-pip", str(destination))
    python = destination / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    requirements = work / "offline.txt"
    requirements.write_text("".join(f"./{name} --hash=sha256:{sha}\n" for name, sha in files.values()),
                            encoding="ascii")
    # Each wheel is an explicit input. No resolution of remote dependencies
    # from package metadata. Check all runtime edges and extras before readiness.
    run(python, "-c", BOOTSTRAP, str(destination), str(work / files["pip"][0]),
        "--isolated", "--no-input", "--no-cache-dir", "--disable-pip-version-check",
        "install", "--no-index", "--only-binary=:all:", "--require-hashes", "--no-deps",
        "--no-compile", "-r", str(requirements))
    run(python, "-m", "pip", "--isolated", "--disable-pip-version-check", "check")
    library = os.environ.get("IVYEA_OPS_LIBATOMIC_FILE") if target == "linux" else None
    if library:
        local(Path(library))
        # Only the sidecar installer receives this path, never pip or the service.
        driver = ROOT / "server/app/core/browser_driver.py"
        env["IVYEA_OPS_LIBATOMIC_FILE"] = library
        try:
            run(python, str(driver), "--prepare")
        finally:
            del env["IVYEA_OPS_LIBATOMIC_FILE"]
    run(python, str(CONTRACT), "--installed", target)
    installed = json.loads(run(python, "-c", INVENTORY, capture=True))
    require(sorted((package_name(k), v) for k, v in installed) == sorted((k, v[0]) for k, v in expected.items()),
            "Unexpected, missing or duplicate installed package")


def stage(destination, wheels, manifest, digest):
    target = target_platform()
    for path in (destination, wheels, manifest):
        reject_unc(path)
    local(wheels)
    local(manifest)
    check_destination(destination, wheels)
    lock = ROOT / "server" / "locks" / f"{target}-312.txt"
    lock_data = lock.read_bytes()
    expected = pins(lock_data)
    files = read_manifest(manifest.read_bytes(), digest, expected)

    # Virtual environments are not relocatable. Create exclusively at the
    # final path. An existing or interrupted installation is never overwritten.
    destination.mkdir(mode=0o700)
    with tempfile.TemporaryDirectory(prefix=".offline-", dir=destination) as scratch:
        work = Path(scratch)
        snapshot(wheels, work, files)
        install(destination, work, files, target, expected)
    require(lock.read_bytes() == lock_data, "Lock changed during installation")
    receipt = {"scope": "service-only", "platform": target, "python": platform.python_version(),
               "lock_sha256": hashlib.sha256(lock_data).hexdigest(), "manifest_sha256": digest,
               "packages": {k: v[0] for k, v in expected.items()}}
    library = destination / "ivyea-playwright/libatomic.so.1"
    if library.exists():
        receipt["libatomic_sha256"] = hashlib.sha256(library.read_bytes()).hexdigest()
    pending = destination / ".ivyea-runtime-pending"
    with pending.open("x", encoding="utf-8") as output:
        json.dump(receipt, output, indent=2, sort_keys=True)
        output.flush()
        os.fsync(output.fileno())
    pending.rename(destination / READY)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheels", type=Path, required=True, help="Absolute directory holding only the selected wheels")
    parser.add_argument("--manifest", type=Path, required=True, help="Absolute path to approved SHA256SUMS")
    parser.add_argument("--manifest-sha256", required=True, help="Trusted SHA-256 of SHA256SUMS")
    parser.add_argument("destination", type=Path, help="New absolute versioned venv path")
    args = parser.parse_args()
    try:
        stage(args.destination, args.wheels, args.manifest, args.manifest_sha256)
    except (ValueError, OSError, BadZipFile, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"Staging failed. Keep the original environment and use a new directory for retry. {exc}\n")
    print("Service dependencies verified. No Agent, service, data, or interpreter selection changed.")
