"""Compare the image's first-party Python sources with the reviewed release, without importing them."""
import hashlib
from importlib import metadata
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from agent_release import URL, check_install, pair


def files(root):
    result = {}
    if root.is_symlink() or not root.is_dir():
        raise ValueError("Missing or redirected Agent source")
    for path in root.rglob("*"):
        if path.is_symlink() or path.suffix in {".so", ".pyd"}:
            raise ValueError("Unexpected executable or link in Agent source")
        if path.suffix == ".py":
            result[path.relative_to(root)] = hashlib.sha256(path.read_bytes()).digest()
    if Path("__init__.py") not in result:
        raise ValueError("Missing Agent package")
    return result


def compare(expected, actual):
    reference = files(expected)
    if reference != files(actual):
        raise ValueError("Missing, extra or changed Agent Python files")
    return len(reference)


def verify(site):
    tag, sha = pair()
    dist, = [d for d in metadata.distributions(path=[str(site)])
             if (d.name or "").lower().replace("_", "-") == "ivyea-agent"]
    check_install(tag, sha, dist.version, json.loads(dist.read_text("direct_url.json") or "{}"))
    with tempfile.TemporaryDirectory() as folder:
        subprocess.run(["git", "clone", "--quiet", "--depth=1", "--branch", tag, URL, folder],
                       check=True, timeout=120)
        head = subprocess.check_output(["git", "-C", folder, "rev-parse", "HEAD"], text=True).strip()
        if head != sha:
            raise ValueError("Agent tag moved")
        count = compare(Path(folder) / "ivyea_agent", site / "ivyea_agent")
    print("Verified Agent Python files", count, tag, sha)


if __name__ == "__main__":
    verify(Path(sys.argv[1]))
