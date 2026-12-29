"""Independent restart, business, access-control and performance probes, Linux."""

from __future__ import annotations
import argparse
import concurrent.futures
import inspect
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import time


def dump(p, data):
    p.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def main():
    args = argparse.ArgumentParser()
    args.add_argument("out", type=Path)
    args.add_argument("--previous", type=Path)
    args.add_argument("--seconds", type=int, default=12)
    a = args.parse_args()
    out = a.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    assert not (sys.flags.optimize or (out / "journey.ndjson").exists())
    if a.previous is not None:
        from cold_journey import main as upgrade
        upgrade(a.previous, out, a.seconds)
        return
    with tempfile.TemporaryDirectory(prefix="ivyea-qa-") as td:
        d = Path(td)
        env = {
            "PATH": os.path.dirname(sys.executable) + ":/usr/bin:/bin",
            "HOME": td,
            "IVYEA_OPS_ROOT": td,
            "IVYEA_HOME": str(d / "agent"),
            "HERMES_HOME": str(d / "hermes"),
            "IVYEA_AGENT_URL": "http://127.0.0.1:9",
            "IVYEA_AGENT_AUTO_START": "0",
            "IVYEA_OPS_SKIP_STARTUP_TASKS": "1",
            "IVYEA_OPS_DATA_DIR": str(d / "db"),
            "IVYEA_OPS_SECRET": secrets.token_urlsafe(),
            "ADMIN_PASSWORD": secrets.token_urlsafe(),
            "IVYEA_OPS_LOG_FILE": "0",
            "IVYEA_OPS_ALLOWED_ORIGINS": "http://testserver",
            "PYTHONUTF8": "1",
            "QA_TRACE": str(out / "journey.ndjson"),
            "TMPDIR": td,
        }
        for stage, src in [("seed", Path.cwd()), ("check", Path.cwd())]:
            server = (src / "server").resolve(strict=True)
            env["PYTHONPATH"] = str(server)
            subprocess.run(
                [sys.executable, str(Path(__file__).resolve()), "_worker", stage, str(out), str(a.seconds)],
                cwd=d,
                env=env,
                check=True,
                timeout=600 + a.seconds,
            )
    data = json.loads((out / "journey.json").read_text())
    if not data or any(x["status"] != "PASS" for x in data):
        sys.exit(1)


def worker(stage, out, seconds):
    start = time.perf_counter()

    def offline(event, args):
        if event in {"socket.connect", "socket.getaddrinfo", "subprocess.Popen"}:
            raise PermissionError("offline QA")

    password = os.environ["ADMIN_PASSWORD"]
    import dotenv

    dotenv.load_dotenv = lambda *args, **kw: False
    sys.addaudithook(offline)
    import trace_qa  # noqa: F401
    import psutil
    import app.core.config as config
    settings = config.settings
    assert Path(config.__file__).resolve().is_relative_to(Path(os.environ["PYTHONPATH"]))
    if stage in ("refuse", "interrupt", "check-cold"):
        from app.core import writer

        assert settings.data_dir == Path.cwd().parent / "deployment" / ("old" if stage == "refuse" else "active")
        if stage == "refuse":
            # Require the same admission rejection seen in the original lifespan.
            try:
                with writer.serving(settings.data_dir):
                    raise AssertionError("unmanaged legacy history admitted")
            except RuntimeError as exc:
                assert "旧历史目录禁止原地接管" in str(exc), type(exc).__name__
            return
        # As in the supported ASGI entry point, verify identity, snapshot and
        # admission before router imports touch the staged files.
        writer.reserve(settings.data_dir)
    from app.main import app
    from app.services import schedules as sc, console_sessions as cs
    from app.services.bi import warehouse as wh
    from fastapi.testclient import TestClient

    if stage in ("seed-cold", "interrupt", "check-cold"):
        expected = "old" if stage == "seed-cold" else "active"
        assert settings.data_dir == Path.cwd().parent / "deployment" / expected
    else:
        assert settings.data_dir == Path.cwd() / "db"
    cases = []

    def run(name, expected, fn):
        os.environ["PYTEST_CURRENT_TEST"] = name + " (call)"
        try:
            actual = fn()
            ok = True
        except Exception as e:
            import traceback

            traceback.print_exc()
            actual = type(e).__name__ if stage == "check-cold" else type(e).__name__ + " " + str(e)[:110]
            ok = False
        cases.append(
            {
                "id": name,
                "entry": name,
                "dependency": "FastAPI + SQLite",
                "expected": expected,
                "status": "PASS" if ok else "FAIL",
                "actual": str(actual),
                "evidence": "evidence/journey.json",
            }
        )
        dump(out / "journey.json", cases)

    with TestClient(app, headers={"origin": "http://testserver"}) as c:
        boot = round((time.perf_counter() - start) * 1000, 1)
        login = {"username": settings.admin_user, "password": password}

        def auth(body):
            res = c.post("/api/auth/login", json=body)
            assert res.status_code == 200, res.status_code
            return res.json()["role"]

        assert auth(login) == "admin"
        date = "2026-01-12"
        path = "/api/playbook/history"
        row = {
            "id": "qa-brief",
            "ts": 1700000000000,
            "mode": "keyword",
            "query": "lamp",
            "marketplace": "US",
            "report": "灯具样本 🧪",
        }
        sched = "/api/schedules"
        task = {"name": "inventory", "prompt": "check", "cron": "17 9 * * *"}

        def fixture():
            # Two independent synthetic imports of known inputs. Never derive
            # the scoped warehouse from a previous owner's unverified ledger.
            wh.save_stores([{"sid": 41, "name": "QA", "currency": "USD", "country": "US"}])
            wh.replace_day(
                41,
                date,
                "USD",
                [
                    {
                        "asin": "B000000001",
                        "amount": 480,
                        "spend": 36,
                        "ad_sales_amount": 120,
                        "volume": 20,
                        "order_items": 16,
                    }
                ],
            )

        def interrupted(tid):
            with sc._conn() as db:
                db.execute(
                    "INSERT INTO scheduled_runs(id,task_id,started) VALUES(?,?,?)", ("interrupt", tid, time.time())
                )
                db.commit()

        if stage in ("seed", "seed-cold"):
            assert c.post(path, json=row).json()["id"] == row["id"]
            payload = dict(task, enabled=False) if stage == "seed-cold" else task
            tid = c.post(sched, json=payload).json()["task"]["id"]
            cs.register_session("qa-chat", "qa-user")
            if stage == "seed":
                interrupted(tid)
            else:
                assert not sc.get_task(tid)["enabled"] and not sc.get_run("interrupt")
            from app.core import hub_settings

            hub_settings.save({"bi_currency": "USD"})
            fixture()
            Path("task").write_text(tid)
            if stage == "seed-cold":
                assert c.post("/api/auth/logout").is_success and c.get("/api/auth/me").status_code == 401
            return
        if stage == "interrupt":
            from app.core import hub_settings

            tid = Path("task").read_text()
            assert not sc.get_task(tid)["enabled"] and not sc.get_run("interrupt")
            assert c.get(path).json()[0]["report"] == row["report"]
            url = "/api/bi/overview?start=" + date + "&end=" + date + "&sids=41"
            assert c.get(url).status_code == 403 and wh.db_path().name == "bi.sqlite3"
            with wh.review_legacy(), wh.connect() as db:
                legacy = db.execute("SELECT day,sid,asin,currency,amount,volume,order_items,spend,ad_sales_amount "
                                    "FROM bi_asin_daily").fetchall()
                assert [tuple(r) for r in legacy] == [(date, 41, "B000000001", "USD", 480, 20, 16, 36, 120)]
            hub_settings.save({"lingxing_openapi_appid": "isolated-qa", "lingxing_enabled": True,
                               "lingxing_openapi_secret": "synthetic-fixture"})
            assert wh.db_path().name == "bi-scoped.sqlite3" and not wh.stores()
            fixture()
            assert c.get(url).json()["totals"]["amount"] == 480
            # Cold migration forbids unresolved work. Create the interruption
            # only after admission, before the supported same-generation restart.
            interrupted(tid)
            assert sc.get_run("interrupt")["status"] == "running"
            assert c.post("/api/auth/logout").is_success
            return
        if stage == "check-cold":
            assert not sc.get_task(Path("task").read_text())["enabled"]
            assert wh.db_path().name == "bi-scoped.sqlite3"
        routes = []
        for r in app.routes:
            if not r.path.startswith("/api"):
                continue
            f = inspect.unwrap(r.endpoint)
            file = Path(inspect.getfile(f))
            for m in sorted(getattr(r, "methods", None) or ["WS"]):
                routes.append(
                    [
                        m,
                        r.path,
                        str(file.relative_to(Path(os.environ["PYTHONPATH"]).parent)),
                        inspect.getsourcelines(f)[1],
                        f.__name__,
                        str(inspect.signature(f))[:350],
                        [getattr(d.call, "__name__", "?") for d in r.dependant.dependencies],
                    ]
                )
        dump(out / "routes.json", sorted(routes))

        def routing():
            import re
            from starlette.routing import Match

            report = []
            for method, path, _, _, name, *rest in sorted(routes):
                ref = re.sub(r"\{[^}]+\}", "713", path)
                scope = {"type": "websocket" if method == "WS" else "http", "method": method, "path": ref}
                actual = next((item for item in app.routes if item.matches(scope)[0] == Match.FULL), None)
                report.append([method, path, name, getattr(actual, "path", ""), getattr(actual, "name", "")])
            dump(out / "dispatch.json", report)
            errors = [r[:4] for r in report if r[1] != r[3]]
            assert not errors, errors
            return len(report)

        run("FLOW-DISPATCH", "每个已注册操作按顺序解析至声明的路径模板", routing)

        def reads():
            result = {}
            for key in (
                "health auth/me auth/admin/users auth/admin/permissions-catalog "
                "admin/backups admin/jobs schedules bi/status bi/table bots/discussions bots/missions "
                "bots/patrol bots/personas/templates bots/sources bots/triggers digital "
                "market/history playbook/history inbox insight/kinds insight/jobs automation/digest "
                "data-sources/store-preference data-sources/gateway "
                "brain/chat/sessions agents/projects agents/plugins agents/auth/status"
            ).split():
                resp = c.get("/api/" + key)
                result[key] = [resp.status_code, type(resp.json()).__name__]
            order = "/api/data-sources/operations/orders"
            missing = c.get(order)
            assert missing.status_code == 422 and any(
                x.get("loc") == ["query", "revision"] for x in missing.json()["detail"]
            )
            denied = c.get(order, params={"revision": "0" * 16})
            assert denied.status_code == 403 and "detail" in denied.json(), denied.status_code
            dump(out / "reads.json", result)
            errors = [(k, v) for k, v in result.items() if v[0] != 200 or v[1] not in ("list", "dict")]
            assert not errors, errors
            return len(result)

        run("FLOW-READS", "离线列表结构、缺版本 422、未授权店铺订单 403", reads)
        tid = Path("task").read_text()

        def recovery():
            assert cs.owned_sessions("qa-user", False)["qa-chat"]["source"] == "console"
            assert cs.owned_sessions("other", False) == {}
            assert c.get(path).json()[0]["report"] == row["report"]
            rec = c.get(sched + "/" + tid + "/runs").json()["runs"]
            assert len(rec) == 1 and rec[0]["status"] == "error" and rec[0]["finished"] > 0
            assert "重启" in rec[0]["error"]
            return "会话归属、Unicode、任务 ID 一致，1 条中断任务标错，无重跑"

        run("FLOW-RESTART", "重启后保留历史，未结束任务显式标错", recovery)
        url = "/api/bi/overview?start=" + date + "&end=" + date + "&sids=41"

        def bi():
            res = c.get(url)
            body = res.json()
            totals = body["totals"]
            got = [totals[k] for k in ["amount", "volume", "order_items", "acos", "tacos", "roas"]]
            assert body["currency"] == "USD" and got[:5] == [480, 20, 16, 0.3, 0.075], got
            assert abs(got[-1] - 120 / 36) <= 0.0000005, got
            assert body["series"][0]["amount"] == 480 and "no-store" in res.headers["cache-control"]
            return got

        run("FLOW-BI", "480 美元、20 件、16 订单项、ACOS 30%、TACoS 7.5%、ROAS 10/3，日线一致", bi)

        def history():
            for _ in range(2):
                assert c.post(path, json=row).json()["id"] == row["id"]
            assert len(c.get(path).json()) == 1
            assert c.delete(path + "/" + row["id"]).is_success
            assert c.get(path).json() == []
            return "同 ID 重放两次只留一份，删除后空"

        run("FLOW-HISTORY", "同 ID 重放幂等，删除生效", history)

        def collision():
            for q in ("desk lamp", "book shelf"):
                assert c.post(path, json={**row, "id": "", "query": q, "report": q}).is_success
            values = [r["query"] for r in c.get(path).json()]
            assert len(set(values)) == 2, values
            return values

        run("FLOW-COLLISION", "同毫秒不同主题且省略 ID 的两份报告均可读", collision)

        def blank():
            url = sched + "/" + tid
            resp = c.patch(url, json={"prompt": "   "})
            after = sc.get_task(tid)
            assert resp.status_code in [400, 422] and after["prompt"] == "check", (resp.status_code, after["prompt"])
            return "reject"

        run("FLOW-BLANK", "更新拒绝与新建同样无效的纯空格任务指令，旧值保留", blank)

        def tasks():
            assert c.post(sched, json={**task, "cron": "bad"}).status_code == 400
            t = c.patch(sched + "/" + tid, json={"enabled": False, "prompt": "stock"}).json()["task"]
            assert t["next_run"] == 0 and not t["enabled"]
            assert c.delete(sched + "/" + tid).json()["deleted"] == tid
            assert not sc.get_task(tid) and not sc.get_run("interrupt")
            return "非法 cron 被拒，停用清零，删除任务及历史"

        run("FLOW-SCHEDULE", "非法 cron 拒绝，暂停和删除可回读", tasks)

        def launch():
            job = "aa1234567812"
            folder = settings.data_dir / "insight" / job
            folder.mkdir(parents=True)
            dump(
                folder / "meta.json",
                {
                    "id": job,
                    "kind": "deep_spec",
                    "status": "done",
                    "title": "Lamp",
                    "created_at": "2026-01-12",
                    "params": {"site": "US", "query": "lamp"},
                },
            )
            dump(
                folder / "result.json",
                {
                    "definition": {"specs": [{"name": "power", "value": "5", "unit": "W"}]},
                    "listing_handoff": {"asin": "B012345678", "marketplace": "US"},
                },
            )
            p = "/api/digital/launch"
            data = {"report_id": job, "request_id": "qa-launch-123456"}
            assert len(c.get("/api/digital").json()["employees"]) == 4
            mid = c.post(p, json=data).json()["id"]
            assert c.post(p, json=data).json()["id"] == mid
            assert c.post(p, json={**data, "query": "xyz"}).status_code == 409

            def view():
                return c.get("/api/bots/missions/" + mid).json()

            first = view()
            assert first["workflow"]["phase"] == "spec" and len(first["cards"]) == 10
            action = {"action": "cancel", "version": first["workflow"]["version"]}
            assert c.post(p + "/" + mid, json=action).status_code == 409
            assert c.post(p + "/" + mid, json={**action, "confirmed": True}).is_success
            assert view()["workflow"]["phase"] == "cancelled"
            return "4 人，10 卡，重复幂等，异参冲突，未经确认拒绝，确认后取消"

        run("FLOW-LAUNCH", "独立规格报告 → 新品工作单 → Bot 卡片 → 确认取消", launch)

        def access():
            assert c.post("/api/auth/logout", headers={"origin": "https://example.invalid"}).status_code == 403
            user = {"email": "qa@example.org", "password": secrets.token_urlsafe()}
            assert c.post("/api/auth/register", json=user).json()["ok"]
            u = c.get("/api/auth/admin/users").json()[0]
            assert c.post("/api/auth/admin/users/" + str(u["id"]) + "/status", json={"status": "active"}).json()["ok"]
            assert c.post("/api/auth/logout").is_success
            assert c.get("/api/auth/me").status_code == 401
            assert auth({"username": user["email"], "password": user["password"]}) == "user"
            assert c.get(url).status_code == 403 and c.get("/api/digital").status_code == 403
            assert c.get(path).json() == []
            return "跨源拒绝，注销失效，普通用户不可读管理数据和管理员历史"

        run("FLOW-AUTH", "来源、注册审批、登录、注销、角色及用户隔离", access)
        assert auth(login) == "admin"

        def load():
            proc = psutil.Process()
            for i in range(1000):
                cs.register_session("index" + str(i), "perf")
            times = []
            for _ in range(25):
                t = time.perf_counter()
                assert len(cs.owned_sessions("perf", False)) == 1000
                times.append((time.perf_counter() - t) * 1000)

            def snap():
                return [
                    round(proc.memory_info().rss / 1048576, 1),
                    proc.num_fds(),
                    proc.num_threads(),
                    round(sum(proc.cpu_times()[:2]), 2),
                ]

            before = snap()

            def query(i):
                t = time.perf_counter()
                r = c.get(url)
                assert r.json()["totals"]["amount"] == 480, r.status_code
                return (time.perf_counter() - t) * 1000

            values = []
            t = time.perf_counter()
            points = []
            with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
                while time.perf_counter() - t < seconds:
                    values.extend(pool.map(query, range(6)))
                    if len(values) % 60 == 0:
                        points.append(snap())
                    time.sleep(0.1)

            def stats(v):
                s = sorted(v)
                return [len(v)] + [round(s[int((len(s) - 1) * k)], 2) for k in (0.5, 0.95, 0.99, 1)]

            result = {
                "boot_ms": boot,
                "seconds": round(time.perf_counter() - t, 2),
                "concurrency": 3,
                "bi_ms": stats(values),
                "sessions_ms": stats(times),
                "before": before,
                "samples": points,
                "after": snap(),
            }
            dump(out / "perf.json", result)
            return result["bi_ms"]

        run("FLOW-LOAD", "1000 会话索引和并发 BI 每次核对行数与金额", load)
        tables = {}
        for db in settings.data_dir.rglob("*"):
            if db.suffix not in (".db", ".sqlite3", ".sqlite"):
                continue
            with sqlite3.connect(str(db)) as conn:
                assert conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"
                tables[str(db.relative_to(settings.data_dir))] = [
                    r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
                ]
            conn.close()
        dump(out / "db.json", tables)


if __name__ == "__main__":
    if sys.argv[1:2] == ["_worker"]:
        worker(sys.argv[2], Path(sys.argv[3]), int(sys.argv[4]))
    else:
        main()
