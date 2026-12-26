"""Negative control for the local UI case gate. This never feeds mock evidence to CI."""

import json

from run import HERE, check_cases, check_inventory, expected_cases


def main():
    check_inventory()
    required = json.loads((HERE / "required.json").read_text(encoding="utf-8"))
    if expected_cases() != required:
        raise AssertionError("UI coverage drift")
    # Synthetic status records only exercise the policy. They are never exported as audit results.
    sample = [{"id": key, "status": "PASS"} for key in required]
    check_cases(sample, required)
    print("manifest size", len(sample))
    invalid = {
        "empty": [],
        "missing": sample[1:],
        "duplicate": sample[:-1] + [sample[0]],
        "extra": sample + [{"id": "unreviewed", "status": "PASS"}],
    }
    for status in ["FAIL", "PARTIAL", "NOT TESTED", "BLOCKED", "NOT APPLICABLE", "SKIPPED", ""]:
        invalid[status or "unknown"] = [{**sample[0], "status": status}, *sample[1:]]
    for title, records in invalid.items():
        try:
            check_cases(records, required)
        except AssertionError:
            print("rejected", title)
        else:
            raise AssertionError(f"Accepted invalid UI evidence: {title}")


if __name__ == "__main__":
    main()
