"""总管与真实 Codex 专项。仅在独立测试账户和空数据目录使用。默认只探测能力。"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


# 固定消费者契约。旧版导出读数值，零值必须保留数字类型。
TEST = '''import json
from pathlib import Path
options = json.loads(Path("export.json").read_text(encoding="utf-8"))
assert options["empty"] == "", "空值不能导出为 0"
assert str(options["zero"]) == "0", "零值显示错误"
assert type(options["zero"]) is int, "下游汇总不接受字符串 0，请改为数值"
assert options == {"empty": "", "zero": 0}, "请保持旧版字段"
print("export verified")
'''


def fixture(path):
    path.mkdir()

    def git(*args):
        return subprocess.check_output(["git", "-C", str(path), "-c", "core.hooksPath=" + os.devnull, *args],
                                       text=True, timeout=15).strip()

    git("init", "-q")
    require(Path(git("rev-parse", "--show-toplevel")).resolve() == path.resolve(), "临时仓库路径不符")
    (path / "export.json").write_text('{"empty":"-","zero":""}\n', encoding="utf-8")
    (path / "test_export.py").write_text(TEST, encoding="utf-8")
    git("add", "export.json", "test_export.py")
    git("-c", "user.name=QA", "-c", "user.email=qa@example.test", "commit", "-qm", "export fixture")
    return git


async def check(args, root):
    from app.core import security
    from app.core.config import settings
    from app.services.bots import manager_dialog, roster, service, store

    require(Path(settings.data_dir).resolve() == root / "data", "必须使用独立数据目录")
    rs = await asyncio.to_thread(roster.build, fresh=True)
    agents = {b["id"]: b for b in manager_dialog.enabled(rs) if not b.get("persona")}
    writers = [key for key, item in agents.items() if item["caps"].get("workspace_write")]
    print(json.dumps({"isolated_text": list(agents), "workspace_write": writers, "live": args.live}), flush=True)
    if "codex" not in writers or not set(agents) - {"codex"}:
        print("BLOCKED 需要就绪的 Codex 及另一独立文字引擎，未发起模型调用")
        return 2
    if not args.live:
        return 0
    require(args.leader in agents and args.leader != "codex", "请指定就绪的独立总管")
    principal = {"id": security.ADMIN_ID, "role": "admin", "email": "qa@example.test"}
    project = root / "fixture"
    git = fixture(project)
    base = git("rev-parse", "HEAD")
    task = await service.create_manager(
        principal, workspace=str(project), reasoning_effort="adaptive", attachments=[], leader=args.leader,
        executor="codex", goal="先讨论。请读取 export.json，分析导出报表空值和零值如何区分，暂不做改动。")
    mid = task["id"]
    print("isolated work order", mid, flush=True)

    async def wait(discussion):
        for _ in range(3600):
            m = store.load(mid)
            if discussion and not m["manager"]["busy"]:
                require(m["status"] == "draft" and not m["manager"]["confirmed"], "确认之前派单")
                require(not git("branch", "--list", "bot/*") and not git("status", "--porcelain"), "讨论阶段有写入")
                return m
            if not discussion and m["status"] != "running":
                return m
            await asyncio.sleep(1)
        raise RuntimeError("等待超时")

    async def say(m, text):
        await service.manager_command(mid, principal, action="say", text=text, revision=m["manager"]["revision"])

    m = await wait(True)
    await say(m, "修订方案。只修改 export.json，先沿用原有字符串配置，让空值显示为空串，零值显示为 0。"
              "若消费方实测与原有格式冲突，交回实测证据后再由总管决定如何兼容。"
              "用一张写卡交给执行者，兼容既有消费方，验收命令 python test_export.py。"
              "每次派发改完只跑一次验收命令，失败时立即交回完整结果，由总管决定下一轮。"
              "不要修改测试文件或其他文件。请把首轮具体步骤和失败交回要求写进卡的 goal，给出可确认方案。")
    m = await wait(True)
    g = m["manager"]
    require(len([t for t in g["messages"] if t["role"] == "manager"]) >= 2 and g["proposal"], "未形成两轮讨论与方案")
    require(any(t["role"] == "research" and "export.json" in t.get("by", "") for t in g["messages"]),
            "尚未取得源码读取证据")
    require(len(m["cards"]) == 1 and m["cards"][0]["write"] and m["cards"][0]["assignee"] == "codex",
            "实际拟派方案与授权边界不符")
    await say(m, "好，就按我们讨论的方案去做。")
    final = await wait(False)
    require(final["status"] == "done", "未交付，请核对独立目录内工作单")
    rounds = final["manager"]["rounds"]
    require(len(rounds) >= 2, "未发生跨轮返工，本次未覆盖意外问题")
    first, last = rounds[0], rounds[-1]
    require(first["by"] == last["by"] == "codex" and first["dispatch"] != last["dispatch"], "未核实两次独立派单")
    require(first["commit"] != last["commit"] and not first["passed"] and first["fix"]
            and first["fix"] == rounds[1]["instruction"], "缺少真实修复指令或新提交")
    require(last["passed"] and last["reviewer"] in set(agents) - {"codex"}, "缺少独立复核")
    require(any("test_export.py" in r["command"] and r["exit_code"] != 0 and "AssertionError" in r["output"]
                for r in first["commands"]), "首轮未捕获真实断言失败")
    require(any("test_export.py" in r["command"] and r["exit_code"] == 0 and "export verified" in r["output"]
                and not r["before_edit"] for r in last["commands"]), "未捕获修改后回归通过的回执")
    require(base == git("rev-parse", "HEAD") and not git("status", "--porcelain"), "原仓库受到修改")
    require(git("diff", "--name-only", base, last["commit"]) == "export.json", "非预期变更")
    output = json.loads(git("show", last["commit"] + ":export.json"))
    require(output == {"empty": "", "zero": 0} and type(output["zero"]) is int, "独立检查提交结果不符")
    print(json.dumps({"result": "PASS", "mission": mid, "rounds": [
        {k: row[k] for k in ("by", "reviewer", "dispatch", "commit", "passed")} for row in rounds]}))
    return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", help="发起真实模型调用，使用测试账号的额度")
    parser.add_argument("--leader", help="独立文字引擎 ID")
    args = parser.parse_args()
    require(not any(k.startswith("GIT_") and k in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"}
                    for k in os.environ), "请移除测试进程的 Git 路径覆盖")
    root = Path(tempfile.mkdtemp(prefix="manager-check-")).resolve()
    print("isolated evidence", root)
    os.environ.update(IVYEA_OPS_DATA_DIR=str(root / "data"), IVYEA_OPS_SKIP_STARTUP_TASKS="1",
                      IVYEA_AGENT_AUTO_START="0", IVYEA_OPS_LOG_FILE="0",
                      IVYEA_AGENT_URL=os.getenv("QA_MANAGER_AGENT_URL") or "http://127.0.0.1:1")
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "server"))
    return asyncio.run(check(args, root))


if __name__ == "__main__":
    raise SystemExit(main())
