"""Stock harness and packaged /agents. Disposable SQLite, no CLI or remote services."""
from __future__ import annotations

import argparse
from contextlib import closing, contextmanager
from datetime import date, timedelta
import json
import os
from pathlib import Path
import re
import secrets
import socket
import sqlite3
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

import httpx
from playwright.sync_api import expect

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "ui"))
from routes import ADS  # noqa: E402
from session import browser, goto, open_page  # noqa: E402


def save(out, name, data):
    (out / name).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf8")


def setup(page, out, label):
    wizard = page.get_by_role("heading", name="Git Configuration")
    expect(wizard).to_be_visible(timeout=30000)
    name = page.locator("#gitName")
    email = page.locator("#gitEmail")
    name.fill("QA")
    email.fill("invalid")
    nxt = page.get_by_role("button", name="Next", exact=True)
    expect(nxt).to_be_disabled()
    email.fill("qa@example.invalid")
    page.screenshot(path=out / (label + "-setup.png"))
    nxt.click()
    page.get_by_role("button", name="Complete Setup").click()
    empty = page.get_by_text("还没有文件夹。", exact=False).first
    expect(empty).to_be_visible(timeout=25000)
    page.reload()
    expect(empty).to_be_visible(timeout=25000)
    expect(wizard).to_have_count(0)
    state = page.evaluate("""async () => Promise.all(["git-config","onboarding-status"].map(async path =>
      (await fetch("/api/agents/user/"+path)).json()))""")
    assert state == [{"success": True, "gitName": "QA", "gitEmail": "qa@example.invalid"},
                     {"success": True, "hasCompletedOnboarding": True}], state
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth+1")


def choose(page, title):
    tab = page.get_by_role("tab", name=title, exact=True)
    if page.viewport_size["width"] <= 500:
        tab.tap()
    else:
        tab.click()
    expect(tab).to_have_attribute("aria-selected", "true")


def days_tab(days):
    return "昨天" if days == 1 else f"近 {days} 天"


def period(days):
    end = date(2026, 12, 7)
    return f"{end - timedelta(days=days-1)} 至 {end}"


def ads(engine, origin, out, width, height, zone):
    page = open_page(engine, origin, width, height)
    session = page.context.new_cdp_session(page)
    session.send("Emulation.setTimezoneOverride", {"timezoneId": zone})
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.clock.set_fixed_time("2026-12-08T00:01:00Z")
    goto(page, origin, ADS, "quiet-dark" if width > 500 else "zhumo-light")
    rows = []
    stamp = page.locator(".ads-proof-tools[data-fab-clear] > span").first
    for days in [7, 14, 30, 1]:
        choose(page, days_tab(days))
        scope = f"keywords_{days}d"
        page.wait_for_function("s => window.__lastAdvice?.scope===s", arg=scope)
        expect(stamp).to_contain_text(period(days))
        if days == 1:
            expect(page.get_by_text("昨天的数据仅观察", exact=False)).to_be_visible()
            expect(page.locator(".ads-pick")).to_have_count(0)
        else:
            expect(page.locator(".ads-pick")).to_contain_text(f"{days*4} 次点击")
        rows.append([scope, stamp.inner_text()])
    # 延迟已发出的 14 日读取，30 日必须先可操作，迟到结果不能改回期间或工单。
    page.evaluate("""() => { window.__metricSnapshot = async (path, p) => {
      if (path.endsWith('/ad-advice') && p.scope === 'keywords_14d') {
        await new Promise(resolve => window.releaseAdvice = resolve);
      }
    }}""")
    choose(page, days_tab(14))
    page.wait_for_function("() => typeof window.releaseAdvice === 'function'")
    choose(page, days_tab(30))
    expect(stamp).to_contain_text(period(30))
    page.locator(".ads-pick input").check()
    page.evaluate("window.releaseAdvice()")
    page.wait_for_function("() => window.__lastAdvice?.scope==='keywords_14d'")
    page.wait_for_timeout(350)
    expect(stamp).to_contain_text(period(30))
    page.get_by_role("button", name=re.compile("生成本机工单")).click()
    page.wait_for_function("() => window.__task?.status==='pending'")
    item = page.evaluate("window.__task.candidate")
    assert item["period"] == period(30).split(" 至 ") and item["row"]["clicks"] == 120, item
    rows.append(["late-14", stamp.inner_text(), item["period"]])
    choose(page, "商品广告")
    expect(stamp).to_contain_text(period(7))
    choose(page, "全部活动")
    expect(stamp).to_contain_text(period(30))
    choose(page, "看板")
    choose(page, "关键词投放")
    for days in (30, 7, 14, 1):
        choose(page, days_tab(days))
        expect(page.locator(".ads-toolbar .dsx-toolbar-start .ads-asof")).to_have_text(f"活动 · {period(days)}")
        expect(page.locator(".stock-count > span")).to_have_text(f"{period(days)} · 1 条 · 按币种及广告花费排序")
        expect(page.locator(".ads-words tbody tr td:nth-child(2) small")).to_have_text("USD")
        expect(page.locator(".ads-words")).to_contain_text("reading light")
        actual = page.evaluate("[__adReads.at(-1).days,__reports.at(-1)]")
        assert actual == [days, f"keywords_{days}d"], actual
        cols = page.locator(".ads-words th").all_inner_texts()
        cells = page.locator(".ads-words tbody td").all_inner_texts()
        clicks = cells[next(i for i, col in enumerate(cols) if col.startswith("点击") and "率" not in col)]
        assert int(clicks) == days * 4, (cols, cells)
        stats = page.locator(".ads-board .dsx-stats .dsx-metric-value").all_inner_texts()
        assert stats[0] == f"${days*14}" and stats[2] == str(days*2) and stats[5] == str(days*16), stats
        rows.append(["board", *actual, page.locator(".ads-toolbar .dsx-toolbar-start .ads-asof").inner_text(), clicks, stats])
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth+1")
    geometry = page.locator(".ads-words").evaluate("""table => {
      const shop = table.tBodies[0].rows[0].cells[1], wrap = table.parentElement
      const region = document.createRange()
      region.selectNodeContents(shop.firstChild)
      const lines = Array.from(region.getClientRects(), r=>r.top)
      const original = wrap.scrollLeft
      wrap.scrollLeft = wrap.scrollWidth
      const moved = wrap.scrollLeft - original
      wrap.scrollLeft = original
      return {page:document.documentElement.scrollWidth, viewport:innerWidth, shop:shop.clientWidth,
        lines:new Set(lines).size, table:wrap.scrollWidth, container:wrap.clientWidth, moved}
    }""")
    assert geometry["moved"] >= geometry["table"] - geometry["container"] - 1, geometry
    page.screenshot(path=out / f"ads-{width}.png")
    assert not errors, errors
    save(out, f"ads-{width}.json", {"zone": zone, "rows": rows, "geometry": geometry})
    page.context.close()


def harness(engine, origin, out):
    page = open_page(engine, origin)
    goto(page, origin, "/agents?agentSetup=pending")
    setup(page, out, "harness")
    page.context.close()
    ads(engine, origin, out, 390, 844, "America/Los_Angeles")
    ads(engine, origin, out, 1440, 900, "Asia/Shanghai")


@contextmanager
def server(tmp, sock, origin, password, secret):
    env = {
        "HOME": tmp, "TMPDIR": tmp, "PATH": os.path.dirname(sys.executable) + ":/usr/bin:/bin",
        "PYTHONUTF8": "1", "PYTHONPATH": str(Path("server").resolve(strict=True)),
        "IVYEA_OPS_ROOT": tmp, "IVYEA_OPS_DATA_DIR": tmp + "/db", "ADMIN_PASSWORD": password,
        "IVYEA_OPS_SECRET": secret, "IVYEA_OPS_ALLOWED_ORIGINS": origin,
        "IVYEA_AGENT_AUTO_START": "0", "IVYEA_AGENT_URL": "http://127.0.0.1:9",
        "IVYEA_OPS_SKIP_STARTUP_TASKS": "1", "IVYEA_OPS_LOG_FILE": "0",
        "IVYEA_HOME": tmp + "/agent", "HERMES_HOME": tmp + "/hermes", "AGENTS_DB_PATH": tmp + "/fixture.db",
    }
    proc = subprocess.Popen(
        [sys.executable, str(HERE / "live.py"), "worker", str(sock.fileno())],
        cwd=tmp, env=env, pass_fds=(sock.fileno(),),
    )
    try:
        assert httpx.get(origin + "/api/health", trust_env=False, timeout=180).json()["service"] == "IvyeaOps"
        yield
    finally:
        proc.terminate()
        try:
            proc.wait(20)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def quota(provider):
    def row(name):
        return {"id": name, "label": {"claude": "Claude Code", "codex": "Codex"}[name],
                "status": "ok", "in_use": name == provider, "left_pct": 55,
                "windows": [{"key": "session", "label": "会话", "used_pct": 45, "left_pct": 55}]}
    return {"providers": [row(name) for name in ("claude", "codex")]}


def logo(page, provider):
    label = "Claude Code" if provider == "claude" else "Codex"
    expect(page.locator(".qfab")).to_have_attribute("title", re.compile(label), timeout=25000)
    img = page.locator(".qfab .qp-mark img")
    return [provider, check_image(img, Path("client/src/components/quota/logos", provider + ".svg"))]


def check_image(img, reference):
    expect(img).to_be_visible()
    source = reference.read_text(encoding="utf8")
    actual = img.evaluate("""async (img, source) => {
      await img.decode()
      const xml = s => new XMLSerializer().serializeToString(
        new DOMParser().parseFromString(s,'image/svg+xml').documentElement)
      const data = await (await fetch(img.currentSrc)).text()
      const c = document.createElement('canvas').getContext('2d')
      c.drawImage(img, 0,0,64,64)
      const ink = c.getImageData(0,0,64,64).data.some((x,i) => i%4 === 3 && x>0)
      return [xml(data)===xml(source), ink, img.currentSrc.startsWith("data:") ? "inline" : "file"]
    }""", source)
    assert actual[:2] == [True, True], (reference, actual)
    return actual[2]


def packaged(engine, out):
    dist = Path("client/dist").resolve(strict=True)
    assert "验证台" not in (dist / "index.html").read_text(encoding="utf8")
    with tempfile.TemporaryDirectory() as tmp, socket.socket() as sock:
        root = Path(tmp)
        (root / "client").mkdir()
        (root / "client/dist").symlink_to(dist)
        sock.bind(("127.0.0.1", 0))
        sock.listen(32)
        origin = f"http://127.0.0.1:{sock.getsockname()[1]}"
        password, secret = secrets.token_urlsafe(), secrets.token_urlsafe()
        db = root / "fixture.db"
        project = root / "fixture-project"
        project.mkdir()
        calls, logos, cases = [], [], []
        state = {"active": "claude", "ready": []}
        page = open_page(engine, origin, 1440, 900)
        page.set_default_timeout(25000)
        page.add_init_script("localStorage.setItem('ivyea-tour:/agents','1')")
        page.route(origin + "/api/monitor/quota", lambda r: r.fulfill(json=quota(state["active"])))

        def record(route):
            r = route.fetch(max_redirects=0)
            path = urlsplit(route.request.url).path
            row = [route.request.method, path, r.status]
            if path.endswith("/providers/overview") and r.ok:
                data = r.json()
                agents = data["data"]["agents"]
                row.append([a["id"] for a in agents])
                assert row[-1] == ["claude", "codex", "hermes", "ivyea"]
                if state["ready"]:
                    for agent in agents:
                        if agent["id"] in state["ready"]:
                            agent.update(installed=True, ready=True, problem="", fix="")
                    row.append({"synthetic-ready": state["ready"]})
                    calls.append(row)
                    return route.fulfill(json=data)
            if path.endswith("/models") and r.ok:
                row.append(r.json()["data"]["models"]["DEFAULT"])
            if path.endswith(("/onboarding-status", "/complete-onboarding", "/cursor/config")):
                body = r.json()
                row.append({k: body[k] for k in ("success", "hasCompletedOnboarding", "message", "detail") if k in body})
            calls.append(row)
            return route.fulfill(response=r)

        page.route(origin + "/api/agents/**", record)

        def login():
            ctx = page.context
            r = ctx.request.post(origin + "/api/auth/login", headers={"origin": origin},
                                 data={"username": "admin", "password": password})
            identity = ctx.request.get(origin + "/api/auth/me")
            assert r.ok and identity.ok and identity.json()["role"] == "admin", r.status
            calls.extend([["POST", "/api/auth/login", r.status], ["GET", "/api/auth/me", identity.status]])
            page.goto(origin + "/agents")

        def logout():
            response = page.context.request.post(origin + "/api/auth/logout", headers={"origin": origin})
            identity = page.context.request.get(origin + "/api/auth/me")
            assert response.ok and identity.status == 401
            calls.extend([["POST", "/api/auth/logout", response.status], ["GET", "/api/auth/me", identity.status]])

        try:
            with server(tmp, sock, origin, password, secret):
                login()
                empty = page.get_by_text("还没有文件夹。", exact=False).first
                expect(empty).to_be_visible(timeout=30000)
                logos.append(logo(page, "claude"))
                assert db.is_file()
                with closing(sqlite3.connect(db)) as conn:
                    conn.executemany("INSERT OR REPLACE INTO app_config(key,value) VALUES(?,?)",
                                     [("git_name", "Fixture"), ("git_email", "fixture@example.invalid"),
                                      ("onboarding_completed", "0")])
                    conn.commit()
                state["active"] = "codex"
                page.reload()
                expect(page.locator("#gitName")).to_have_value("Fixture", timeout=20000)
                setup(page, out, "packaged")
                logos.append(logo(page, "codex"))
                logout()
                login()
                expect(empty).to_be_visible(timeout=30000)
                logout()
                page.goto("about:blank")
            with server(tmp, sock, origin, password, secret):
                login()
                expect(empty).to_be_visible(timeout=30000)
                with closing(sqlite3.connect(db)) as conn:
                    assert conn.execute("SELECT value FROM app_config WHERE key='onboarding_completed'").fetchone() == ("1",)
                    conn.execute("INSERT INTO projects(project_id,project_path,custom_project_name) VALUES('qa',?,'QA-Lab')", (str(project),))
                    conn.execute("""INSERT INTO sessions(session_id,project_path,provider,custom_name,created_at,updated_at)
                        VALUES ('qa-legacy',?,'cursor','synthetic','2026-01-01 00:00:00','2026-01-01 00:00:00')""", (str(project),))
                    conn.commit()
                models(page, state, calls, cases, out, login, logout)
                # 审阅最后一次刷新的完整模型目录后再停止工作进程。
                page.unroute_all(behavior="wait")
                page.goto("about:blank")
            assert not [c for c in calls if c[2] >= 500]
        except Exception:
            if not page.is_closed() and page.url.startswith(origin):
                print(page.locator("body").inner_text()[-1100:])
                page.screenshot(path=out / "packaged-failed.png")
            raise
        finally:
            save(out, "packaged.json", {"calls": calls, "logos": logos, "cases": cases})
            page.context.close()


def models(page, state, calls, cases, out, login, logout):
    # 仅把两家状态设为可用，其余目录、偏好及历史会话都使用真实路径。禁止发送会话消息。
    def open_new():
        mark = len(calls)
        page.reload()
        # 单个项目自动进入新会话。只在读取历史会话时展开侧栏。
        expect(page.get_by_role("heading", name="用哪个智能体")).to_be_visible(timeout=20000)
        page.wait_for_function("() => localStorage.getItem('codex-model') && localStorage.getItem('claude-model')")
        assert all("cursor" not in c[1] for c in calls[mark:]), calls[mark:]

    def capture(label):
        row = page.evaluate("""() => ({
          selected: localStorage.getItem('selected-provider'), cursor: localStorage.getItem('cursor-model'),
          codex: localStorage.getItem('codex-model'), claude: localStorage.getItem('claude-model'),
          active: [...document.querySelectorAll('button[aria-pressed=true]')].map(x=>x.innerText).filter(Boolean),
          shown: [...document.querySelectorAll('[role=button]')].find(x=>x.innerText.includes('点这里换模型'))?.innerText
        })""")
        cases.append([label, row])
        return row

    def card(name):
        return page.locator("button[aria-pressed]").filter(has_text=name)

    open_new()
    expect(page.get_by_text("没安装", exact=True).first).to_be_visible()
    assert not card("Cursor").count()
    capture("unconfigured")
    state["ready"] = ["claude", "codex"]
    page.evaluate("""() => { for (const k of ['claude-model','codex-model','selected-provider']) localStorage.removeItem(k) }""")
    open_new()
    expect(card("Claude Code")).to_have_attribute("aria-pressed", "true")
    picker = page.get_by_role('button', name=re.compile('点这里换模型'))
    expect(picker).to_be_visible()
    capture("fresh")
    assert check_image(picker.locator("img"), Path("client/public/icons/claude-ai-icon.svg")) == "file"
    page.screenshot(path=out / "models-ready.png")
    card("Codex").click()
    expect(card("Codex")).to_have_attribute("aria-pressed", "true")
    expect(picker).to_contain_text("Codex")
    codex = capture("switched")
    icon = picker.locator("img")
    expect(icon).to_have_attribute("alt", "Codex")
    icon_name = Path(urlsplit(icon.get_attribute("src")).path).name
    assert icon_name in {"codex.svg", "codex-white.svg"}
    assert check_image(icon, Path("client/public/icons", icon_name)) == "file"
    page.screenshot(path=out / "models-codex.png")
    picker.click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_be_visible()
    assert "Cursor" not in dialog.inner_text()
    options = dialog.get_by_role("option")
    option = next(x for x in options.all() if x.get_attribute("data-value").startswith("Codex ")
                  and x.locator(".truncate").first.inner_text() != codex["codex"])
    chosen = option.locator(".truncate").first.inner_text()
    option.click()
    expect(picker).to_contain_text(chosen)
    assert capture("saved")["codex"] == chosen
    open_new()
    expect(picker).to_contain_text(chosen)
    assert capture("reloaded")["codex"] == chosen
    logout()
    login()
    open_new()
    expect(picker).to_contain_text(chosen)
    assert capture("relogin")["codex"] == chosen
    state["ready"] = ["claude"]
    open_new()
    expect(card("Claude Code")).to_have_attribute("aria-pressed", "true")
    # The driver card can be active before the fallback model picker has rendered.
    # The saved preference must survive, while the live controls show the available driver.
    expect(picker).to_contain_text("Claude Code")
    expect(picker).to_contain_text("Default (recommended)")
    assert check_image(picker.locator("img"), Path("client/public/icons/claude-ai-icon.svg")) == "file"
    offline = capture("temporarily-offline")
    page.screenshot(path=out / "models-offline.png")
    assert (offline["selected"], offline["codex"]) == ("codex", chosen)
    assert "Claude Code" in offline["shown"] and "Codex" not in offline["shown"]
    state["ready"] = ["claude", "codex"]
    page.evaluate("localStorage.setItem('codex-model','retired-qa')")
    open_new()
    expect(picker).to_contain_text("Codex")
    page.wait_for_function("() => localStorage.getItem('codex-model') !== 'retired-qa'")
    default = next(c[3] for c in reversed(calls) if c[1].endswith("/codex/models"))
    assert capture("invalid-model")["codex"] == default
    for old in [None, "gpt-5.3-codex", "retired-qa"]:
        page.evaluate("""old => {
          localStorage.setItem('selected-provider','cursor')
          if (old) localStorage.setItem('cursor-model',old)
          else localStorage.removeItem('cursor-model')
        }""", old)
        start = len(calls)
        open_new()
        expect(card("Claude Code")).to_have_attribute("aria-pressed", "true")
        expect(picker).to_contain_text("Claude Code")
        assert capture("legacy-pref-new-session")["cursor"] == old
        assert not card("Cursor").count() and not any("/cursor/" in c[1] for c in calls[start:])
        legacy = page.get_by_role("button", name=re.compile("synthetic"))
        if not legacy.count():
            page.get_by_role("button", name=re.compile("QA-Lab")).first.click()
        legacy.first.click()
        expect(page.get_by_text("继续您的对话", exact=True)).to_be_visible(timeout=15000)
        # 不把旧入口 404 或输入框仍可见写成业务期望，另行记录可达性。
        page.wait_for_timeout(600)
        opened = capture("legacy-open")
        opened["feedback"] = "继续您的对话"
        opened["cursor_prompt"] = page.locator("textarea[placeholder*='Cursor']:visible").count() > 0
        opened["cursor_config"] = [c[2] for c in calls[start:] if c[1].endswith("/cursor/config")]
        opened["title_missing"] = page.get_by_text("Untitled Session", exact=True).count() > 0
        assert opened["cursor_config"] == []
        assert opened["cursor"] == old
        assert any("qa-legacy" in c[1] for c in calls[start:])
        page.screenshot(path=out / "legacy.png")
        page.reload()
        expect(page.get_by_role("heading", name="用哪个智能体")).to_be_visible(timeout=20000)
        expect(card("Claude Code")).to_have_attribute("aria-pressed", "true")
        expect(picker).to_contain_text("Claude Code")
        assert capture("legacy-refresh")["cursor"] == old


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--bundle", required=True, type=Path)
    cli.add_argument("--output", required=True, type=Path)
    args = cli.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    with browser(args.bundle) as (engine, origin):
        harness(engine, origin, args.output)
        print("PASS stock harness setup, 2 time zones, ranges, late response and task", flush=True)
        packaged(engine, args.output)
        print("PASS packaged setup, restart, preferences, legacy observation and quota icons", flush=True)


if __name__ == "__main__":
    main()
