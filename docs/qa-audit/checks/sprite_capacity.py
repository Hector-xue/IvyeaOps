"""Hosted Chrome with offline synthetic responses only. Not a vendor capacity claim."""
import hashlib
import inspect
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import tracemalloc
import zlib

import psutil

RANK = """
<div class="type-wrap"><button class="active">US</button><button class="active">最近30天</button></div>
<div class="el-pagination"><span id="bounds"></span><button class="btn-next" onclick="draw()">Next</button></div>
<table><thead><tr><th>产品信息</th><th>销量(父)</th></tr></thead><tbody id="rows"></tbody></table>
<script>
let offset=0;
function draw(){
  const page=offset/100+1;
  const params=new URLSearchParams({market:'US',monthName:'bsr_sales_nearly',page,
    filterSub:'true',symbolFlag:'false','order[field]':'bsr_rank','order[desc]':'false',
    nodeIdPaths:'["10:12"]'});
  history.replaceState(null,'','?'+params);
  bounds.innerText=(offset+1)+'-'+(offset+100)+' / 2000';
  let text='';
  for(let i=0;i<100;i++){
    let n=++offset;
    text+='<tr><td>Desk Lamp<br>ASIN: B0TEST'+String(n).padStart(4,'0')+
       '<br>父ASIN: P0TEST'+String(Math.ceil(n/2)).padStart(4,'0')+'</td><td>'+Math.ceil(n/2)+'</td></tr>'+
       '<tr><td colspan="2"><a href="/v3/product-research?market=US&amp;nodeIdPaths=%5B%2210%3A12%22%5D&amp;monthName=bsr_sales_nearly">Lighting</a>'+
       '<div class="product-rank"><div>#'+n+' in Desk Lamps<a href="https://www.amazon.com/gp/bestsellers/home/12"> </a></div></div></td></tr>';
  }
  rows.innerHTML=text;
}
draw();
</script>
"""

REVERSE = """
<div class="el-select"><input value="US"></div><input placeholder="单个ASIN">
<button onclick="draw()">立即查询</button>
<div class="el-table"><div class="el-table__header-wrapper">
<table><tr><th>关键词</th><th>月搜索量/增长率</th></tr></table></div>
<div class="el-table__body-wrapper"><table><tbody id="rows"></tbody></table></div></div>
<div class="el-pagination"><span id="bounds"></span><button class="btn-next" onclick="draw()">Next</button></div>
<script>
let offset=0;
function draw(){
  history.replaceState(null,'','?q=B0TEST0001');
  bounds.innerText=(offset+1)+'-'+(offset+100)+' / 800';
  let text='';
  for(let i=0;i<100;i++){
    let n=++offset;
    text+='<tr><td>lamp '+n+'</td><td>'+n+'</td></tr>';
  }
  rows.innerHTML=text;
}
</script>
"""


def measure(case, dest):
    from app.services.data_gateway import site_browser, member, sprite_terms, sprite_rank
    proc = psutil.Process()
    samples = []
    blocks = []
    start = time.monotonic()
    tracemalloc.start()

    def sample():
        rss = []
        for child in proc.children(recursive=True):
            try:
                rss.append(child.memory_info().rss)
            except psutil.NoSuchProcess:
                continue
        samples.append((sum(rss), max(rss, default=0), tracemalloc.get_traced_memory()[0]))

    with site_browser.window(member.SPRITE, storage={"cookies": [], "origins": []}) as page:
        html = RANK if case == "rank" else REVERSE
        page.route("**/*", lambda r: r.fulfill(content_type="text/html; charset=utf-8", body=html))
        if case == "rank":
            # Supply a fixture instead of logging in or using category selectors.
            sprite_rank._category_page = lambda *args: page.goto(sprite_rank.TARGET)
            kwargs = {"batches": blocks} if "batches" in inspect.signature(sprite_rank.collect).parameters else {}
            result = sprite_rank.collect(page, "US", lambda: None, lambda *args: sample(), path="10:12", **kwargs)
            assert result["pages"] == 20 and result["scanned"] == result["available"] == 2000
            rows = result["items"]
        else:
            result = sprite_terms._read(page, "B0TEST0001", "US", True, sample, batches=blocks)
            assert result["complete"] and result["total"] == 800
            rows = result["rows"]
        sample()
        peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    for block in blocks:
        rows.extend(json.loads(zlib.decompress(block)))
    if case == "rank":
        assert [r["category_rank"] for r in rows] == list(range(1, 2001))
        assert len({r["asin"] for r in rows}) == 2000
        assert len({r["parent_asin"] for r in rows}) == 1000
    else:
        assert [r["search_volume"] for r in rows] == list(range(1, 801))
    assert not [p.pid for p in proc.children(recursive=True) if p.is_running()]
    digest = hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()
    print("OFFLINE", case, "seconds", round(time.monotonic()-start, 1), "count", len(rows),
          "blocks", sum(map(len, blocks)), "python_peak", peak, "last_live", samples[-1][2],
          "sampled_child_rss_sum", max(s[0] for s in samples), "largest_child", max(s[1] for s in samples),
          "remaining_children", 0, "digest", digest)
    dest.write_text(digest)


if __name__ == "__main__":
    assert os.getenv("RUNNER_ENVIRONMENT") == "github-hosted" and sys.argv[2] in ("rank", "reverse")
    root = Path(sys.argv[1]).resolve()
    target = Path(sys.argv[3]).resolve()
    sys.path.insert(0, str(root / "server"))
    with tempfile.TemporaryDirectory() as folder:
        os.chdir(folder)
        os.environ.update(IVYEA_HOME=folder + "/agent", IVYEA_OPS_DATA_DIR=folder + "/data")
        measure(sys.argv[2], target)
