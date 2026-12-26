"""Compare fully materialized tool evidence with a reviewed registry snapshot."""
import argparse
import copy
import json
from pathlib import Path


def changes(before, after):
    fields = ("risk", "visible", "params", "required")
    differences = []
    old = set(before)
    new = set(after)
    for key in sorted(old ^ new):
        differences.append(f"{key} {'removed' if key in old else 'added'}")
    for key in sorted(old & new):
        for field in fields:
            a, b = before[key].get(field), after[key].get(field)
            if field in ("params", "required"):
                a = sorted(a) if isinstance(a, list) else a
                b = sorted(b) if isinstance(b, list) else b
            if a != b:
                differences.append(f"{key} changed {field}")
        if before[key]["status"] == "PASS" and after[key]["status"] != "PASS":
            differences.append(f"{key} lost verified outcome")
    return differences


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("result", type=Path, help="results.json from probe.py")
    parser.add_argument("--baseline", type=Path, default=Path(__file__).with_name("results.json"))
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    baseline = json.loads(args.baseline.read_text(encoding="utf-8"))
    current = json.loads(args.result.read_text(encoding="utf-8"))
    if not baseline or not current:
        raise SystemExit("Missing registry")
    if args.self_test:
        faulty = copy.deepcopy(baseline)
        del faulty["AT-AGENT-task_log"]
        faulty["AT-OPS-listing.create_project"]["required"].remove("asin")
        faulty["AT-OPS-mail.send"]["risk"] = "R0"
        faulty["AT-FLOW-watch"]["status"] = "PARTIAL"
        detected = changes(baseline, faulty)
        if len(detected) != 4:
            raise SystemExit(f"Detection failed {detected!r}")
        print("Four in-memory mutations detected")
        print(*detected, sep="\n")
    problems = changes(baseline, current)
    if problems:
        print(*problems, sep="\n")
        raise SystemExit(1)
    print("Registry consistency only. See probe.py exit status for actual outcomes.")


if __name__ == "__main__":
    main()
