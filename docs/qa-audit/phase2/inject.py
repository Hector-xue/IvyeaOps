"""Offline source/snapshot negative controls. Run from the checkout root."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

QA = Path("docs/qa-audit")
QUERY = "app/services/bi/query.py"
BI = """
from app.services.bi.query import derive
r=derive(dict(amount=200, spend=20, ad_sales_amount=80))
values=[r[k] for k in ('acos','tacos','roas')]
print(values)
sys.exit(0 if values==[0.25,0.1,4.0] else 42)
"""
API = r"""
import re,gate
method,path,=re.findall(r'api\.(\w+)<BiOverview>\("(/bi/overview)"',Path('bi.ts').read_text())[0]
prefix,=re.findall(r'include_router\(bi_router.router, prefix="([^"]+)"',Path('main.py').read_text())
(route,suffix),=re.findall(r'@router\.(\w+)\("(/overview)"\)',Path('router.py').read_text())
calls,paths=Path('calls.json'),Path('routes.json')
calls.write_text(json.dumps(dict(calls=[["bi.ts",1,method.upper(),"/api"+path]])))
paths.write_text(json.dumps([[route.upper(),prefix+suffix]]))
bad=gate.client(calls,paths)
print(method,route,len(bad))
sys.exit(42 if bad else 0)
"""
TEST = """
import test_bi as t,traceback
t.settings.data_dir=Path.cwd()/'data'
try:
    FUNCTION
except AssertionError as exc:
    tb=exc.__traceback__
    while tb.tb_next: tb=tb.tb_next
    print(traceback.extract_tb(tb)[-1].line.split('#')[0].strip(),EXACT)
    sys.exit(42)
print('passed')
"""
PRE = """
import sys,json
from pathlib import Path
def local(event,args):
    if event=='socket.connect': raise RuntimeError('offline probe')
sys.addaudithook(local)
"""
GOOD = "Registry consistency only. See probe.py exit status for actual outcomes."


def cases():
    for name, column, alt, bad in [
        ("acos", "ad_sales_amount", "amount", "[0.1, 0.1, 4.0]"),
        ("tacos", "amount", "ad_sales_amount", "[0.25, 0.25, 4.0]"),
        ("roas", "ad_sales_amount", "amount", "[0.25, 0.1, 10.0]"),
    ]:
        expr = 'g("ad_sales_amount"), g("spend")' if name == "roas" else f'g("spend"), g("{column}")'
        old = f"        {name}=_div({expr})"
        yield name, QUERY, old, old.replace(column, alt), BI, "[0.25, 0.1, 4.0]", bad
    yield (
        "api-method",
        "router.py",
        '@router.get("/overview")',
        '@router.post("/overview")',
        API,
        "get get 0",
        "get post 1",
    )
    for name, reason in [
        ("remove", "AT-AGENT-task_log removed"),
        ("required", "AT-OPS-listing.create_project changed required"),
        ("risk", "AT-OPS-mail.send changed risk"),
    ]:
        yield name, "current.json", None, None, None, GOOD, reason
    flow = TEST.replace("FUNCTION", "t.test_overview_compare_series_and_movers()").replace(
        "EXACT", 'tb.tb_frame.f_locals["ov"]["prev"]["totals"]["amount"]'
    )
    yield (
        "warehouse-overview",
        "app/services/bi/warehouse.py",
        "        for r in rows:",
        "        for r in rows[:0]:",
        flow,
        "passed",
        'assert ov["prev"]["start"] == "2026-11-01" and ov["prev"]["totals"]["amount"] == 300 0.0',
    )
    history = TEST.replace("FUNCTION", "t.test_movers_and_export_see_rows_beyond_page_cap(None)").replace(
        "EXACT", 'len(tb.tb_frame.f_locals["lines"])'
    )
    yield (
        "csv-cap",
        QUERY,
        'for r in t["rows"]:',
        'for r in t["rows"][:5000]:',
        history,
        "passed",
        "assert len(lines) == 1 + n + 1 5001",
    )


def run(d, row, name, file, old, new, code, good, bad):
    if code == API:
        for src, dest in [
            ("server/app/routers/bi.py", "router.py"),
            ("client/src/api/bi.ts", "bi.ts"),
            ("server/app/main.py", "main.py"),
            (QA / "checks/gate.py", "gate.py"),
        ]:
            shutil.copyfile(src, d / dest)
    elif code:
        for part in ["app/core", "app/services/bi"] if code == BI else ["app"]:
            shutil.copytree(
                Path("server") / part, d / part, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".env*")
            )
        shutil.copyfile("server/tests/test_bi.py", d / "test_bi.py")
    else:
        shutil.copyfile(QA / "tools/check_registry.py", d / "check_registry.py")
        for dest in ("results.json", file):
            shutil.copyfile(QA / "tools/results.json", d / dest)
    path = d / file
    original = path.read_bytes()
    if old:
        if original.count(old.encode()) != 1:
            raise ValueError("mutation location")
        fault = original.replace(old.encode(), new.encode())
    else:
        obj = json.loads(original)
        if name == "remove":
            del obj["AT-AGENT-task_log"]
        if name == "required":
            obj["AT-OPS-listing.create_project"]["required"].remove("asin")
        if name == "risk":
            obj["AT-OPS-mail.send"]["risk"] = "R0"
        fault = json.dumps(obj).encode()
    cmd = [sys.executable, "-B"] + (["-c", PRE + code] if code else ["check_registry.py", file])
    paths = os.pathsep.join(p for p in sys.path if p.endswith(("site-packages", "dist-packages")))
    expect = 1 if not code else 42
    for phase in ("clean", "mutant", "restored"):
        with tempfile.TemporaryDirectory(dir=d) as td:
            data = d / "data"
            if data.exists():
                shutil.rmtree(data)
            env = {
                "PATH": os.defpath,
                "HOME": td,
                "IVYEA_OPS_ROOT": td,
                "IVYEA_OPS_DATA_DIR": td,
                "IVYEA_AGENT_AUTO_START": "0",
                "TMPDIR": td,
                "PYTHONUTF8": "1",
                "PYTHONPATH": paths,
            }
            try:
                if phase == "mutant":
                    path.write_bytes(fault)
                if path.read_bytes() != (fault if phase == "mutant" else original):
                    raise ValueError("restore check")
                p = subprocess.run(cmd, cwd=d, capture_output=True, text=True, env=env, timeout=90)
            finally:
                if phase == "mutant":
                    path.write_bytes(original)
            target = bad if phase == "mutant" else good
            match = p.stdout.strip() == target and p.returncode == (expect if phase == "mutant" else 0)
            row[phase] = {"exit": p.returncode, "matched": match, "evidence": target if match else "unexpected"}
    row["status"] = "PASS" if all(row[key]["matched"] for key in ("clean", "mutant", "restored")) else "FAIL"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    out = parser.parse_args().out
    out.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    for spec in cases():
        row = {"id": spec[0], "file": spec[1], "status": "FAIL"}
        rows.append(row)
        try:
            with tempfile.TemporaryDirectory(prefix="qa-control-") as td:
                run(Path(td), row, *spec)
        except Exception as exc:
            row["error"] = type(exc).__name__
        out.write_text(json.dumps(rows, indent=2) + "\n")
        print(json.dumps(row), flush=True)
    return int(len(rows) != 9 or any(r["status"] != "PASS" for r in rows))


if __name__ == "__main__":
    sys.exit(main())
