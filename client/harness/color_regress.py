#!/usr/bin/env python3
"""颜色回退检查：对比两个验证台（改动前 / 改动后），列出「之前有颜色、现在变成灰黑」的文字、色块和色边。

为什么要有它：v4 精装层用高权重 + !important 统一了字色，顺手把涨绿跌红、断货红、
对比最优绿、AI 报告的结论色、删除按钮的红字……一起刷成了黑色，截图一眼看不出，
直到维护者自己发现。样式层改动前后跑一遍，几十秒就能把这类误伤全部列出来。

用法（两个验证台各起一个端口，一个跑改动前的代码，一个跑改动后的）：

    # 改动前的代码检出到临时目录，node_modules 软链过去，起在 5198
    git worktree add --detach /tmp/pre <基线提交>
    ln -s "$PWD/node_modules" /tmp/pre/client/node_modules
    (cd /tmp/pre/client && npx vite --config vite.harness.config.ts --port 5198 --host 127.0.0.1 &)
    # 当前代码起在 5199
    npx vite --config vite.harness.config.ts --port 5199 --host 127.0.0.1 &

    python3 harness/color_regress.py --before http://127.0.0.1:5198 --after http://127.0.0.1:5199

退出码：0 = 没发现掉色；1 = 发现掉色（逐条列出，请逐条判断是不是有意的）；2 = 运行出错。
只给本地验证用，不参与产品构建。用完记得 `git worktree remove /tmp/pre` 并按 PID 停掉两个 vite。
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from collections import defaultdict
from typing import Dict, List, Optional

ROUTES = [
    "/bi?tab=overview", "/bi?tab=sales", "/bi?tab=ads", "/bi?tab=profit", "/bi?tab=detail",
    "/market?tab=market", "/market?tab=keyword", "/market?tab=competitor", "/market?tab=own",
    "/store?tab=ads", "/store?tab=profit", "/store?tab=inventory", "/store?tab=promo", "/store?tab=tickets",
    "/playbook", "/tools", "/deep-analysis", "/listing", "/image-translate", "/inbox", "/approvals", "/automation",
    "/servmon", "/hub-settings", "/console", "/capabilities", "/skill-hub", "/agents", "/brain", "/users",
    "/terminal", "/asin/B0TEST0001",
]

# 在页面里跑：收集每个带文字 / 有色底 / 有色边的元素的颜色。颜色一律先画到 1×1 canvas 上
# 读回 sRGB，这样 oklab()/color-mix() 之类写法也能比。
PROBE = r"""
(()=>{
 const cv=document.createElement('canvas');cv.width=cv.height=1;const g=cv.getContext('2d',{willReadFrequently:true});
 const rgb=c=>{if(!c||c==='transparent')return null;g.clearRect(0,0,1,1);g.fillStyle='#000';g.fillStyle=c;g.fillRect(0,0,1,1);
   const d=g.getImageData(0,0,1,1).data;return d[3]<13?null:[d[0],d[1],d[2]]};
 const chroma=c=>{const v=rgb(c);return v?Math.max(...v)-Math.min(...v):-1};
 const out=[];
 for(const el of (document.querySelector('.app')||document.body).querySelectorAll('*')){
  if(el.closest('.sb'))continue;
  let own='';for(const n of el.childNodes)if(n.nodeType===3)own+=n.textContent;own=own.trim();
  const cs=getComputedStyle(el);if(cs.display==='none'||cs.visibility==='hidden')continue;
  const r=el.getBoundingClientRect();if(r.width<1||r.height<1)continue;
  const bw=parseFloat(cs.borderLeftWidth)+parseFloat(cs.borderTopWidth);
  const bgc=chroma(cs.backgroundColor), bcc=bw>0?chroma(cs.borderLeftColor):-1;
  if(!own&&bgc<12&&bcc<30)continue;
  out.push({k:(own||('<'+el.tagName.toLowerCase()+'>')).slice(0,40),
    cls:(typeof el.className==='string'?el.className:'').slice(0,60),
    col:cs.color,cc:chroma(cs.color),bg:cs.backgroundColor,bgc,bc:bw>0?cs.borderLeftColor:'',bcc});
 }
 return JSON.stringify(out);
})()
"""


def crawl(base: str, port: int, wait: float) -> Dict[str, List[dict]]:
    import websocket  # 和 shot.py 同一个依赖

    prof = tempfile.mkdtemp(prefix="color-regress-")
    chrome = subprocess.Popen(
        ["google-chrome", "--headless", "--disable-gpu", "--no-sandbox", f"--remote-debugging-port={port}",
         f"--user-data-dir={prof}", "--window-size=1440,900", "--hide-scrollbars", "--remote-allow-origins=*",
         "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    res: Dict[str, List[dict]] = {}
    try:
        for _ in range(60):
            try:
                json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=2))
                break
            except Exception:
                time.sleep(0.25)
        tabs = [t for t in json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=5))
                if t.get("type") == "page"]
        ws = websocket.create_connection(tabs[0]["webSocketDebuggerUrl"], timeout=60)
        seq = [0]

        def send(method: str, **params):
            seq[0] += 1
            ws.send(json.dumps({"id": seq[0], "method": method, "params": params}))
            while True:
                msg = json.loads(ws.recv())
                if msg.get("id") == seq[0]:
                    return msg.get("result", {})

        send("Page.enable")
        send("Runtime.enable")
        send("Emulation.setDeviceMetricsOverride", width=1440, height=900, deviceScaleFactor=1, mobile=False)
        for i, route in enumerate(ROUTES, 1):
            path, _, query = route.partition("?")
            send("Page.navigate", url=f"{base}/?r={path}" + (f"&{query}" if query else ""))
            time.sleep(wait)
            value = send("Runtime.evaluate", expression=PROBE, returnByValue=True).get("result", {}).get("value")
            res[route] = json.loads(value) if value else []
            print(f"  [{i}/{len(ROUTES)}] {base} {route}: {len(res[route])}", file=sys.stderr, flush=True)
        ws.close()
    finally:
        chrome.terminate()
        try:
            chrome.wait(10)
        except Exception:
            chrome.kill()
        shutil.rmtree(prof, ignore_errors=True)
    return res


def diff(before: Dict[str, List[dict]], after: Dict[str, List[dict]]) -> Dict[str, List[str]]:
    """同一页上文字相同的元素按出现顺序配对；之前有色、现在近乎无色的列出来。"""
    out: Dict[str, List[str]] = {}
    for route, olds in before.items():
        om: Dict[str, List[dict]] = defaultdict(list)
        nm: Dict[str, List[dict]] = defaultdict(list)
        for e in olds:
            om[e["k"]].append(e)
        for e in after.get(route, []):
            nm[e["k"]].append(e)
        lines = set()
        for key, items in om.items():
            if re.match(r"^<(svg|path|circle|rect|line|g)>$", key):
                continue
            for a, b in zip(items, nm.get(key, [])):
                msgs = []
                if a["cc"] >= 40 and 0 <= b["cc"] < 25:
                    msgs.append(f"文字色 {a['col']} → {b['col']}")
                if a["bgc"] >= 12 and b["bgc"] < 8:
                    msgs.append(f"底色 {a['bg']} → {b['bg']}")
                if a["bcc"] >= 30 and b["bcc"] < 15:
                    msgs.append(f"色边 {a['bc']} → {b['bc'] or '无'}")
                if msgs:
                    lines.add(f"「{key}」 .{a['cls'][:40]} :: " + "；".join(msgs))
        if lines:
            out[route] = sorted(lines)
    return out


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="对比两个验证台，列出样式改动造成的掉色（之前有颜色、现在变灰黑）。")
    ap.add_argument("--before", required=True, help="改动前的验证台地址，如 http://127.0.0.1:5198")
    ap.add_argument("--after", required=True, help="改动后的验证台地址，如 http://127.0.0.1:5199")
    ap.add_argument("--port", type=int, default=9334, help="headless Chrome 调试端口（别和 shot.py 的 9333 撞）")
    ap.add_argument("--wait", type=float, default=5.0, help="每页加载后等几秒再取值")
    ap.add_argument("--json", help="把完整对比结果另存成 JSON")
    args = ap.parse_args(argv)
    try:
        print("采集改动前…", file=sys.stderr)
        before = crawl(args.before.rstrip("/"), args.port, args.wait)
        print("采集改动后…", file=sys.stderr)
        after = crawl(args.after.rstrip("/"), args.port, args.wait)
    except Exception as exc:  # noqa: BLE001
        print(f"运行出错：{exc}", file=sys.stderr)
        return 2
    found = diff(before, after)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(found, f, ensure_ascii=False, indent=1)
    if not found:
        print("没有发现掉色。")
        return 0
    for route, lines in found.items():
        print(f"{route}（{len(lines)}）")
        for line in lines:
            print("   " + line)
    print("\n以上元素改动前有颜色、改动后变成灰黑。逐条判断：有意的写进提交说明，误伤的修掉。")
    return 1


if __name__ == "__main__":
    sys.exit(main())
