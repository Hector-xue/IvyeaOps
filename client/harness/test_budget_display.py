"""预算未知、真实零值和已用金额。真实组件，独立根节点与只读响应，不影响验证台适配器。"""
import json
import os
from pathlib import Path
import subprocess

import pytest
import test_digital_employee as digital


capture_dir = digital.capture_dir
page = digital.page


@pytest.fixture(scope="module")
def budget_script():
    client = Path(__file__).resolve().parents[1]
    hub = (client / "src/pages/workbench/HubSettings.tsx").read_text(encoding="utf-8")
    # NotifySection 为设置页私有组件。按顶层函数边界编译本体，避免向产品添加测试出口。
    start = hub.index("function NotifySection(")
    section = hub[start:hub.index("\n}\n", start) + 2]
    entry = """
        import {useCallback, useEffect, useState} from "react";
        import {createRoot} from "react-dom/client";
        import {MemoryRouter} from "react-router-dom";
        import {api} from "./src/api/client";
        import {getBudget, getNotifyConfig, testNotify} from "./src/api/notify";
        import {Field, Section, TxtInput} from "./src/pages/workbench/settings/fields";
        import CostChip from "./src/components/CostChip";
    """ + section + """
        const mount = document.createElement("div");
        mount.id = "qa-budget";
        document.body.prepend(mount);
        const root = createRoot(mount);
        window.showBudget = payload => {
            window.budgetReads = [];
            api.defaults.adapter = async config => {
                const path = config.url;
                window.budgetReads.push(config.method+" "+path);
                if (config.method !== "get" || !["/notify/config", "/notify/budget", "/notify/budget/summary"].includes(path))
                    throw Error("unexpected budget request");
                const data = path === "/notify/config" ? {
                    events: {}, enabled_events: [], default_events: [], webhook_set: false, channel: ""
                } : payload;
                return {data, config, status: 200, statusText: "OK", headers: {}};
            };
            root.render(<MemoryRouter key={payload.month}>
                <NotifySection vals={{ai_budget_monthly_usd: payload.limit_usd}} set={()=>{}} save={async()=>{}}/>
                <CostChip/><CostChip variant="inline"/>
            </MemoryRouter>);
        };
    """
    return subprocess.run(
        ["node_modules/.bin/esbuild", "--bundle", "--platform=browser", "--loader=tsx",
         "--loader:.svg=dataurl", "--jsx=automatic", "--minify", '--define:process.env.NODE_ENV="production"'],
        cwd=client, input=entry, text=True, stdout=subprocess.PIPE,
        env={**os.environ, "GOMAXPROCS": "2"}, check=True,
    ).stdout


@pytest.mark.parametrize("width", [390, 1440])
def test_budget_known_and_unknown(page, budget_script, width):
    page.goto("/hub-settings", width)
    page.js(budget_script)
    for n, (known, spend, tokens) in enumerate([(False, 0, 0), (True, 0, 0), (True, 25, 600)], 1):
        month = f"2026-0{n}"
        payload = dict(month=month, enabled=True, known=known, spend_usd=spend, total_tokens=tokens,
                       limit_usd=100, ratio=spend/100, exceeded=False, level="ok", age_seconds=0)
        page.js(f"window.showBudget({json.dumps(payload)})")
        setting = f"[...document.querySelectorAll('#qa-budget .ms')].find(el=>el.innerText.includes('{month}'))"
        page.wait(setting + " && document.querySelector('#qa-budget .sb-acct-cost')"
                  " && document.querySelector('#qa-budget .cost-chip')")
        assert sorted(page.js("window.budgetReads")) == [
            "get /notify/budget", "get /notify/budget/summary", "get /notify/budget/summary", "get /notify/config"]
        report = page.js(setting + ".innerText")
        chip, inline = page.js("""[...document.querySelectorAll('#qa-budget .cost-chip, #qa-budget .sb-acct-cost')]
                                   .map(e=>({title:e.title, text:e.innerText}))""")
        assert inline["text"].strip() == (f"{tokens} tok" if known else "— tok")
        assert ("—" in chip["text"]) == (not known)
        for text in [report, chip["title"], inline["title"]]:
            assert "$100.00" in text
            if known:
                assert "$" + f"{spend:.2f}" in text and f"{spend}%" in text
            else:
                assert "$0.00" not in text and "%" not in text and "已超" not in text
                assert "用量未取得" in text or "统计中" in text
    assert not page.errors, page.errors
