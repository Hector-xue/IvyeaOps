"""仅补测已保存的两档样本。按入口追加检查点，原始证据不覆盖。"""

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import tempfile
import time

from run import Audit, CASES, DESKTOP, HERE, ROUTES, TOUCH, browser, check_inventory, expected_cases

ALL = TOUCH + DESKTOP
QUICK = {TOUCH[0], DESKTOP[0]}
ROUTE_MAP = {**ROUTES, **CASES}
INPUT = HERE / "metrics.jsonl"


def fingerprint(bundle):
    digest = hashlib.sha256()
    for base, paths in (
        (HERE, [INPUT, *(HERE / p for p in ("run.py", "routes.py", "session.py", "geometry.js", "agent-fixture.js"))]),
        (bundle, sorted(p for p in bundle.rglob("*") if p.is_file())),
    ):
        for p in paths:
            digest.update(str(p.relative_to(base)).encode())
            digest.update(hashlib.sha256(p.read_bytes()).digest())
    return digest.hexdigest()


def plan():
    check_inventory()
    required = json.loads((HERE / "required.json").read_text(encoding="utf-8"))
    if required != expected_cases():
        raise ValueError("入口清单发生变化，请重做完整布局巡检")
    records = [json.loads(line) for line in INPUT.read_text(encoding="utf-8").splitlines()]
    expected_ids = {uid for uid in required if uid.startswith(("UI-R", "UI-D"))}
    if {r["id"] for r in records} != expected_ids or len(records) != len(expected_ids):
        raise ValueError("原布局记录缺失或重复")
    todo = {}
    for r in records:
        key = r["id"]
        path = required[key]
        dims = [(m["width"], m["height"]) for m in r["samples"]]
        theme = "quiet-dark" if key.startswith("UI-D") else "zhumo-light"
        if r["errors"] or r["url"] != path or r["theme"] != theme or len(set(dims)) != len(dims):
            raise ValueError(key + " 原记录异常")
        if set(dims) == QUICK:
            todo[key] = (path, *ROUTE_MAP[path], theme)
        elif set(dims) != set(ALL):
            raise ValueError(key + " 原记录尺寸异常")
    return todo


def memory_mib():
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) // 1024
    raise RuntimeError("无法验证主机内存可用量")


class Incremental(Audit):
    def __init__(self, out):
        self.out = out
        self.quick = False
        self.probes = io.StringIO()
        (out / "shots").mkdir()

    def register(self, uid, path, expected, actual, status, evidence="metrics.jsonl"):
        self.status = status
        self.evidence = evidence

    def measure(self, engine, origin, uid, case, attempt, dest):
        self.probes = io.StringIO()
        self.probe(engine, origin, uid, *case)
        record = json.loads(self.probes.getvalue())
        samples = record.pop("samples")
        exact = [(m["width"], m["height"]) for m in samples] == ALL
        if not exact and not record["errors"]:
            record["errors"].append("未测满 11 档")
        status = self.status if exact else "FAIL"
        if status != "PASS" and self.evidence.startswith("shots/"):
            target = dest / f"{uid}-sizes-{attempt}.png"
            if target.exists():
                raise FileExistsError(target)
            shutil.copyfile(self.out / self.evidence, target)
            record["screenshot"] = target.name
        # 保留原测量次序。两档已有主样本，复核记录不计入增量分母。
        record["recheck"] = [m for i, m in enumerate(samples) if ALL[i] in QUICK]
        record["samples"] = [m for i, m in enumerate(samples) if ALL[i] not in QUICK]
        record.update(status=status, attempt=attempt, browser=engine.version)
        return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seconds", type=int, default=810)
    parser.add_argument("--retry", action="store_true", help="追加重跑失败组并保留初次证据")
    args = parser.parse_args()
    todo = plan()
    key = fingerprint(args.bundle.resolve(strict=True))
    dest = args.output.resolve()
    dest.mkdir(parents=True, exist_ok=True)
    log = dest / "sizes.jsonl"
    latest = {}
    if log.exists():
        for line in log.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            uid = r["id"]
            if r["input"] != key or uid not in todo or r["attempt"] != latest.get(uid, {}).get("attempt", 0) + 1:
                raise ValueError("工具、原始记录或构建产物不同，请换空结果目录")
            latest[uid] = r
    pending = [k for k in todo if k not in latest or (args.retry and latest[k]["status"] != "PASS")]
    until = time.monotonic() + args.seconds
    print(f"本轮 {len(pending)} 组，原计划 {len(todo)} 组。", flush=True)
    while pending and time.monotonic() < until:
        if memory_mib() < 750:
            print("等待可用内存恢复至 750 MiB", flush=True)
            time.sleep(15)
            continue
        with browser(args.bundle) as (engine, origin), tempfile.TemporaryDirectory() as tmp:
            audit = Incremental(Path(tmp))
            audit.start(engine, origin)
            try:
                while pending and time.monotonic() < until:
                    uid = pending[0]
                    attempt = latest.get(uid, {}).get("attempt", 0) + 1
                    record = audit.measure(engine, origin, uid, todo[uid], attempt, dest)
                    record.update(input=key)
                    with log.open("a", encoding="utf-8") as f:
                        f.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
                        f.flush()
                        os.fsync(f.fileno())
                    latest[uid] = record
                    pending.pop(0)
                    print(uid, record["status"], record["seconds"], "剩余", len(pending), flush=True)
                    if not engine.is_connected() or memory_mib() < 450:
                        break
            finally:
                if engine.is_connected():
                    audit.page.close()
    if pending or len(latest) != len(todo) or any(r["status"] != "PASS" for r in latest.values()):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
