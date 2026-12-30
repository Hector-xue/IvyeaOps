import { useState } from "react";
import { ArrowRight, BookOpen, Check, Images, KeyRound, LayoutList, Search, Settings2 } from "lucide-react";
import { useNavigate } from "react-router-dom";
import { ivyeaKnowledgeSearch } from "../api/ivyeaKnowledge";
import { errText } from "../lib/errText";
import { useAuth } from "../App";
import AppDialog from "./AppDialog";
import { Button, Notice } from "./ds";
import "../styles/getting-started.css";

type Hit = {id?:string; title?:string; source_url?:string; category?:string};
const topics=["变体合并有什么风险","广告 ACOS 多少算正常","Listing 被下架怎么申诉"];
const steps=["登录与连接","试一次检索","开始工作"];

export default function GettingStarted({onClose, settings, manual}:{
  onClose:()=>void; settings:(section:string)=>void; manual:()=>void;
}){
  const {role,permissions}=useAuth();
  const admin=role==="admin";
  const navigate=useNavigate();
  const [step,go]=useState(0);
  const [query,setQuery]=useState(topics[0]);
  const [busy,wait]=useState(false);
  const [rows,show]=useState<Hit[]>();
  const [error,fail]=useState("");
  const jump=(to:string)=>{onClose();navigate(to)};
  async function search(q:string){
    if(busy)return;
    setQuery(q);wait(true);show(undefined);fail("");
    try{
      const data=await ivyeaKnowledgeSearch(q,3);
      if(!Array.isArray(data.results)||data.ok===false)throw new Error("未收到知识库结果");
      show(data.results);
    }catch(e){fail(errText(e,"暂时无法检索知识库"))}
    finally{wait(false)}
  }
  return <AppDialog title="新手引导" onClose={onClose} width={600}>
    <section className="start-guide">
      <ol>{steps.map((name,n)=><li key={name} aria-current={step===n?"step":undefined}>
        <span>{n<step?<Check size={14}/>:n+1}</span>{name}
      </li>)}</ol>
      <div key={step} className="start-content">
        {step===0?<><h2>欢迎使用 IvyeaOps</h2>
          <p>你已经登录。可以先查一条知识库资料，再决定要连接哪些服务。</p>
          {admin?<><button className="start-card" onClick={()=>settings("password")}><KeyRound/>
            <span><b>修改初始密码</b>系统配置 → 更多设置 → 账号安全。输入当前密码，两次输入新密码并保存。</span><ArrowRight/></button>
            <button className="start-card" onClick={()=>settings("agents")}><Settings2/>
              <span><b>连接智能体与数据源</b>对话先选全局智能体。分析店铺再连领星，查市场再配置数据源。外部服务可能计费。</span><ArrowRight/></button></>
          :<p>请使用管理员分配的账号。工具和数据访问范围由管理员配置。</p>}
          <small>随时从侧栏下方的账户菜单重看。手机上先展开侧栏。</small></>
        :step===1?<><h2>查一条运营资料</h2>
          {admin?<><p>选择一个示例问题，查询当前工作台连接的知识库。无需填写店铺账号。</p>
            <div className="start-queries">{topics.map(q=><button type="button" key={q} disabled={busy}
              aria-pressed={q===query && (busy || rows!==undefined || !!error)} onClick={()=>void search(q)}><Search size={15}/>{q}</button>)}</div>
            <div role="status">{busy?"正在检索…":error?<Notice tone="warn">{error}。请检查知识库服务，或换一个问题再试。</Notice>
              :rows?.length?<><b>查到 {rows.length} 条资料</b><p>先读标题，再打开可用的来源核对适用条件。</p>
                {rows.map((r,i)=><div className="start-hit" key={r.id||i}>{r.title || r.category || "知识条目"}
                  {r.source_url && /^https?:\/\//i.test(r.source_url) && <a href={r.source_url} target="_blank" rel="noreferrer">查看来源 ↗</a>}</div>)}</>
              :rows?<Notice tone="warn">没有匹配资料。可换个问题，或在知识库补充资料后再试。</Notice>:null}</div></>:<p>试一次离线查询，或在手册里查找需要的章节。</p>}
          <button className="start-card" onClick={()=>jump("/warehouse?tab=help")}><Search/>
            <span><b>试试离线演示</b>在本机数据仓连续查两次旅行包，看看第二次如何复用结果。无需密钥，不扣额度。</span><ArrowRight/></button>
          <button className="start-card" onClick={()=>{onClose();manual()}}><BookOpen/><span><b>打开使用手册</b>查找安装、配置和操作说明。</span><ArrowRight/></button>
        </>:<><h2>接下来想做什么？</h2>
          <p>选一个入口继续。打开页面不会替你提交任务。</p>
          {(admin || permissions?.includes("agents")) && <>
            <button className="start-card" onClick={()=>jump("/bots")}><LayoutList/><span><b>让 Bot 先讨论方案</b>新工作单 → 先讨论。写清目标和范围，核对方案后再确认执行。</span><ArrowRight/></button>
            <button className="start-card" onClick={()=>jump("/bots?tab=work")}><Images/><span><b>做一张商品图</b>在新工作单点「AI 作图」。先看来源和额度，生成后到「生图历史」下载或继续修改。</span><ArrowRight/></button></>}
          {(admin || permissions?.includes("tools")) && <button className="start-card" onClick={()=>jump("/tools")}><Search/><span><b>分析商品与市场</b>在选品分析确认数据源，输入品类词、选择站点，再点「找机会」。查询可能消耗额度。</span><ArrowRight/></button>}
          {!admin && <button className="start-card" onClick={()=>{onClose();manual()}}><BookOpen/><span>打开使用手册</span><ArrowRight/></button>}
        </>}
      </div>
      <div className="start-foot">
        <a href="https://ivyea.com/deploy.html" target="_blank" rel="noreferrer">部署图解 ↗</a>
        {step>0&&<Button size="sm" onClick={()=>go(step-1)}>上一步</Button>}
        {step<2&&<Button size="sm" kind="ghost" onClick={onClose}>跳过</Button>}
        <Button size="sm" kind="primary" onClick={()=>step===2?onClose():go(step+1)}>{step===0?"试一次检索":step===1?"下一步":"完成"}</Button>
      </div>
    </section>
  </AppDialog>;
}
