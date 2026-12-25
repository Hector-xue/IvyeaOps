"""领星 Listing 的 VXE 固定列。行列标识仅留在网页内，拒绝跨表或按位置拼行。"""
from __future__ import annotations

import re


COMBINED = ("店铺/国家", "店铺/站点", "7|14|30天销量", "7/14/30天销量")

_JOIN = r"""async ({allowed,limit,required})=>{
  const visible=e=>!!e.getClientRects().length&&getComputedStyle(e).visibility==='visible';
  const candidates=[];
  for(const root of document.querySelectorAll('.vxe-table')){
    if(!visible(root))continue;
    const within=(e,sel)=>[...e.querySelectorAll(sel)].filter(x=>x.closest('.vxe-table')===root&&visible(x));
    const main=within(root,'.vxe-table--main-wrapper');
    const fixed=within(root,'.vxe-table--fixed-left-wrapper,.vxe-table--fixed-right-wrapper');
    if(!fixed.length && !required.length)continue;
    if(main.length!==1||fixed.length>2||within(root,'.vxe-loading.is--visible').length)return [];
    const fields=new Set(), parts=[];
    for(const box of [...main,...fixed]){
      const heads=within(box,'table.vxe-table--header'), body=within(box,'table.vxe-table--body');
      if(heads.length!==1||body.length!==1)return [];
      const cols=new Map();
      for(const th of within(heads[0],'th[colid]:not(.fixed--hidden)')){
        const label=th.innerText.replace(/\s+/g,'').replace(/｜/g,'|');
        if(!allowed.includes(label))continue;
        const id=th.getAttribute('colid');
        if(!id||cols.has(id)||fields.has(label))return [];
        cols.set(id,label);
        fields.add(label);
      }
      if(!cols.size&&box!==main[0])continue;
      parts.push([box,cols]);
    }
    if(required.length) {
      if(!required.every(group=>group.some(key=>fields.has(key))))continue;
    } else if(!fields.has("ASIN")||(!fields.has("MSKU/FNSKU")&&!fields.has("MSKU")))continue;
    candidates.push(parts);
  }
  if(candidates.length!==1)return [];
  const parts=candidates[0], main=parts[0][0];
  const read=()=>{
    const joined=new Map();
    for(const [box,cols] of parts){
      const seen=new Set(), body=box.querySelector('table.vxe-table--body');
      if(!body||!visible(body))return null;
      for (const tr of [...body.rows].filter(visible)){
        const id=tr.getAttribute('rowid');
        if(!id||seen.has(id))return null;
        seen.add(id);
        if(box===main)joined.set(id,{});
        const row=joined.get(id);
        if(!row)return null;
        const got=new Set();
        for(const cell of [...tr.cells].filter(visible)){
          const key=cols.get(cell.getAttribute('colid'));
          if(!key||cell.classList.contains('fixed--hidden'))continue;
          if(got.has(key)||cell.colSpan!==1||cell.rowSpan!==1)return null;
          got.add(key);
          let text=cell.innerText.trim();
          if(key==="MSKU/FNSKU"){
            const parts=[...cell.querySelectorAll('.vxe-cell > .ak-copy-icon')];
            if(parts.length===2)text=parts.map(e=>e.innerText.trim()||"--").join("\n");
          }
          row[key]=text;
        }
        if(got.size!==cols.size)return null;
      }
      if(seen.size!==joined.size)return null;
    }
    return joined;
  };
  const viewport=main.querySelector('.vxe-table--body-wrapper');
  if(!viewport?.querySelector('.vxe-body--y-space')?.offsetHeight)return [...(read()?.values()||[])];
  const rows=new Map(), url=location.href;
  const wait=()=>new Promise(resolve=>setTimeout(resolve,190));
  try{
    if(viewport.scrollTop){viewport.scrollTop=0;await wait()}
    for(let i=0;i<35;i++){
      if(!viewport.isConnected||location.href!==url)return [];
      const part=read();
      if(!part?.size||(i&&![...part.keys()].some(id=>rows.has(id))))return [];
      for(const [id,row] of part){
        if(rows.has(id)&&JSON.stringify(rows.get(id))!==JSON.stringify(row))return [];
        rows.set(id,row);
        if(rows.size>limit)return Array(limit+1).fill({});
      }
      if(viewport.scrollTop+viewport.clientHeight>=viewport.scrollHeight-2)return [...rows.values()];
      viewport.scrollTop+=Math.max(1,Math.floor(viewport.clientHeight*.8));
      await wait();
    }
    return [];
  }finally{
    viewport.scrollTop=0;
  }
}"""


def read(page, columns, limit, *, required=()):
    return page.evaluate(_JOIN, {"allowed": columns, "limit": limit, "required": required})


def unpack(row):
    for key in COMBINED[:2]:
        if key in row:
            pair = row.pop(key).splitlines()
            if len(pair) == 2 and not {"店铺", "国家", "站点"} & row.keys():
                row["店铺"], row["国家"] = [s.strip() for s in pair]
    for key in COMBINED[2:]:
        if key in row:
            periods = re.split(r"\s*(?:[|｜/]|\n)\s*", row.pop(key))
            if len(periods) == 3 and re.fullmatch(r"\d[\d,]*", periods[2]):
                row.setdefault("近30天销量", periods[2])
    if "价格" in row:
        shown = re.sub(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]", "", row["价格"]).strip()
        row["价格"] = re.sub(r"^(?:US|CA|AU|MX|R)?[$¥￥£€₹]\s*", "", shown)
