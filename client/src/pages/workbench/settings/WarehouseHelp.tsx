import { useState } from "react";
import { Copy } from "lucide-react";

/** 卖家精灵网页只使用查竞品和关键词挖掘。接口使用独立的套餐。 */
export function queryTerms(source: string) {
  if (source==="web:sellersprite") return "付费会员不限查询次数";
  if (source==="web:lingxing") return "按店铺权限读取";
  if (source.startsWith("web:")) return "查询次数以网站套餐为准";
  return "可能消耗接口额度";
}

export function CopyBlock({text}:{text:string}) {
  const [status,setStatus] = useState("");
  return <div className="gw-code">
    <pre tabIndex={0}>{text}</pre>
    <button className="dsx-btn sm" type="button" onClick={async()=>{
      try { await navigator.clipboard.writeText(text); setStatus("已复制"); }
      catch { setStatus("请选中文字复制"); }
    }}><Copy size={14}/>{status || "复制"}</button>
  </div>;
}

export function Example() {
  const [round,setRound] = useState(0);
  return <section className="cmx-box gw-example">
    <div className="cmx-row"><span className="cmx-tag">离线演示</span><h4>同一个词查两次，会发生什么？</h4></div>
    <p>以美国站的 <b>travel bag</b> 为例。以下数字为示例，演示不会访问外部来源或写入数据仓。</p>
    <div className="gw-trace" aria-live="polite">
      <div className={round>0?"is-done":""}><b>第一次查询</b><span>{round ? "仓内没有 → 查询一次 → 存下月搜索量 7,654" : "等待查询"}</span></div>
      <div className={round>1?"is-done":""}><b>有效期内再查</b><span>{round>1 ? "直接读到 7,654，网页查询累计 1 次" : "等待再次查询"}</span></div>
    </div>
    <div className="cmx-row"><button className="dsx-btn sm primary gw-try" type="button" onClick={()=>setRound(round===2 ? 0 : round+1)}>
      {["演示第一次查询","再查一次","重置演示"][round]}</button></div>
  </section>;
}

export function WarehouseHelp({onQuery}:{onQuery?:()=>void}) {
  return <div className="gw-help"><Example/>
    {onQuery && <button className="dsx-btn gw-back" type="button" onClick={onQuery}>返回查询</button>}
  </div>;
}
