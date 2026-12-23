import { useState } from "react";
import { BookOpen, Copy, Download } from "lucide-react";
import type { WarehouseFiles } from "../../../api/dataSources";
import { Link } from "react-router-dom";
import { showSettingsSection } from "../../../lib/settingsNav";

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
    <p>以美国站的 <b>travel bag</b> 为例。以下数字为示例，演示不会登录网站、写入仓库或消耗额度。</p>
    <div className="gw-trace" aria-live="polite">
      <div className={round>0?"is-done":""}><b>第一次查询</b><span>{round ? "仓内没有 → 查询一次 → 存下月搜索量 7,654" : "等待查询"}</span></div>
      <div className={round>1?"is-done":""}><b>有效期内再查</b><span>{round>1 ? "直接读到 7,654，网页查询累计 1 次" : "等待再次查询"}</span></div>
    </div>
    <div className="cmx-row"><button className="dsx-btn sm primary gw-try" type="button" onClick={()=>setRound(round===2 ? 0 : round+1)}>
      {["演示第一次查询","再查一次","重置演示"][round]}</button></div>
  </section>;
}

export function WarehouseDownloads({files,setup=false}:{files?:WarehouseFiles;setup?:boolean}) {
  if (!files?.guide && !(setup && files?.windows)) return null;
  return <div className="gw-downloads">
    <div className="cmx-row">
      {setup && files.windows && <a href="/api/data-sources/warehouse-files/windows" download className="dsx-btn sm primary">
        <Download size={14}/>下载 Windows 助手（{(files.windows.bytes/1048576).toFixed(1)} MB）</a>}
      {files.guide && <a href="/api/data-sources/warehouse-files/guide" download className="cmx-link">下载图文说明 PDF</a>}
    </div>
    {setup && files.windows && <details><summary>核对安装包 SHA-256</summary>
      <CopyBlock text={files.windows.sha256}/></details>}
  </div>;
}

export function WarehouseHelp({onConnect,onQuery,files}:{onConnect?:()=>void;onQuery?:()=>void;files?:WarehouseFiles}) {
  return <>
    <section className="cmx-box gw-help">
      <div className="cmx-row"><BookOpen size={18}/><h3>从第一条数据开始</h3></div>
      <WarehouseDownloads files={files}/>
      <p>把本机数据仓当作工作台的查询记录。工作台部署在服务器，记录就存在服务器上。部署在 Windows，记录就存在那台电脑上。浏览器登录状态只留在登记的 Windows 电脑。</p>
      <ol className="gw-steps">
        <li><b>先选要查的内容</b><p>商品详情或月销量填 10 位 ASIN，月搜索量填一个完整关键词。查自己的库存，选「领星店铺商品」，再填店铺全名。美国站填 US，英国站填 UK。</p></li>
        <li><b>选「只查仓内」，试一次查询</b><p>有记录就能看到真实来源、采集时间和有效期。新装的仓库通常是空的。查不到时不会自动扣点。</p></li>
        <li><b>缺数据时，指定一家来源</b><p>已有网站许可和账号，可在「接入来源」登记网页。选好后点「按需查一次」，先查这一家的缓存，缺数据才联系这家。失败就停。也可接自己的只读 API。</p></li>
        <li><b>在「在库记录」复查</b><p>再次读取同一条，核对「已复用」和采集时间。换站点、店铺、来源或重新授权后会分开存。改有效期只影响能否复用。</p></li>
      </ol>
      {onQuery && onConnect && <div className="cmx-row"><button className="dsx-btn sm primary" type="button" onClick={onQuery}>去查数据</button>
        <button className="dsx-btn sm" type="button" onClick={onConnect}>接入我的来源</button></div>}
    </section>
    <Example/>
    <section className="cmx-box">
      <h3>用在哪些地方</h3>
      <p><b>市场看板、市场调研、打法推荐</b>　选中网页后，点「设为工作台来源」。也可在这些页面的来源菜单中选「网页 · 按需」。添加或刷新单条、点击生成报告时先查仓。整批刷新只读库。月销量是市场估算，单条记录不能代表整个大盘。报告的 AI 分析可能另外计费。</p>
      <p><b>领星店铺商品</b>　仅在数据仓里查单店铺的单条商品。可读取 MSKU 和页面提供的库存、近 30 天销量或售价。请先核对数据时间再做补货决定。经营分析、广告和全店历史仍有各自的数据连接。</p>
      <p><b>领星上传</b>　助手启动的只读节点没有上传权限。使用已另行授权填表的电脑，在 <Link className="cmx-link" to="/listing" target="_blank">Listing 工作台</Link> 的刊登步骤选择电脑和「领星刊登页」，先生成预览，再按提示核对和确认。</p>
    </section>
    <section className="cmx-box">
      <h3>常见问题</h3>
      <details><summary>还要买 MCP 或 API 吗？</summary>
        <p>「只查仓内」没有外部取数。明确选用已授权的网页时，工作台不会转去调用收费市场接口。网站会员、网站自己的查询次数、服务器或自建接口仍可能有成本。「自动选接口」和其他接口来源可能按次收费。</p></details>
      <details><summary>找不到电脑，或提示未登记</summary>
        <p>管理员在 {onConnect ? <button type="button" className="gw-text" onClick={()=>showSettingsSection("desk")}>电脑节点</button> : "电脑节点"} 添加并配对 Windows 电脑。确认已登记同一来源、站点和查询类型，重新运行节点并保持解锁，返回此处点「刷新」。电脑离线时，可读取授权仍有效的缓存。</p></details>
      <details><summary>已暂停、要求登录或提示页面变化</summary>
        <p>先在电脑核对网站提示，人工处理登录、验证码及访问许可。确认只有一个正确的查询框，站点和结果列清晰可见，再重新登记并授权。多条匹配、页面改版或无法核实指标时会停止。空缺数据不会当作 0。</p></details>
      <details><summary>有记录却查不到，或想删掉记录</summary>
        <p>核对站点、店铺、来源、授权和指标有效期。原始工具缓存不一定能作为单条查询打开。关闭开关只是暂停读写，清空缓存会删除所有来源的缓存与每日观测。已生成的报告、任务记录和电脑的登录状态另行保留。</p></details>
    </section>
  </>;
}
