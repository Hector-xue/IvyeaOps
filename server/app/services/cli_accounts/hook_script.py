"""IvyeaOps 装的「终端会话撞上限后自动接着做」钩子（ADR-0074）。只用标准库，不依赖 ops 的代码。

用法（命令行的设置里登记成异步、可叫醒会话的钩子）::

    python limit_hook.py <请求目录> <哪一家>

那一家撞上限时把事件 JSON 从标准输入给进来。这里把请求写进 <请求目录>/<id>.req，等 ops 回
<id>.ans：换好号了（switched）→ 马上叫醒会话接着做；没号可换但知道几点重置（wait）→ 睡到那时
再叫醒；别的情况不打扰。叫醒 = 把要说的话写到 stderr 并以退出码 2 结束（Claude Code 的
asyncRewake 约定：会话收到这句话就开始新的一轮）。

ops 自己起的进程（环境里有 IVYEA_OPS_TASK）不归这里管 —— ops 那边当场就处理了。
在 ops 里关掉开关会把这个钩子从设置里删掉。
"""
from __future__ import annotations

import json
import os
import sys
import time
import uuid

#: ops 多久没回就不等了（ops 没在跑）
ANSWER_WAIT_S = 90
#: 最多替会话等这么久的重置（要和设置里登记的 timeout 对得上，见 adapters/claude.py）
MAX_SLEEP_S = 5 * 3600 + 30 * 60
SLACK_S = 90

WAKE = ("（IvyeaOps）{note}。刚才那一步因为额度用完没做完，现在接着做，已经完成的步骤不要重复。"
        "如果用户在这期间给了新的指示，以新指示为准。")


def main(argv: list[str]) -> int:
    if os.environ.get("IVYEA_OPS_TASK") or len(argv) < 3:
        return 0
    hits, provider = argv[1], argv[2]
    try:
        ev = json.load(sys.stdin)
    except ValueError:
        return 0
    if not isinstance(ev, dict) or ev.get("error") not in (None, "rate_limit"):
        return 0
    rid = uuid.uuid4().hex
    req = {"provider": provider, "session_id": ev.get("session_id"), "cwd": ev.get("cwd"),
           "detail": str(ev.get("last_assistant_message") or ev.get("error_details") or "")[:500],
           "at": time.time()}
    req_path = os.path.join(hits, rid + ".req")
    ans_path = os.path.join(hits, rid + ".ans")
    try:
        tmp = req_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(req, f, ensure_ascii=False)
        os.replace(tmp, req_path)
    except OSError:
        return 0
    deadline = time.time() + ANSWER_WAIT_S
    ans = None
    while time.time() < deadline:
        if os.path.exists(ans_path):
            try:
                with open(ans_path, encoding="utf-8") as f:
                    ans = json.load(f)
                os.remove(ans_path)
                break
            except (OSError, ValueError):
                pass
        time.sleep(1)
    if ans is None:
        try:
            os.remove(req_path)
        except OSError:
            pass
        return 0
    action = ans.get("action")
    note = str(ans.get("note") or "额度恢复了")
    if action == "wait":
        until = float(ans.get("until") or 0)
        wait = until + SLACK_S - time.time()
        if until <= 0 or wait > MAX_SLEEP_S:
            return 0
        time.sleep(max(0.0, wait))
        note += "，现在已经重置"
    elif action != "switched":
        return 0
    sys.stderr.write(WAKE.format(note=note))
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
