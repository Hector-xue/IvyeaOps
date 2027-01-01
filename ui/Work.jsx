import React, { useEffect, useState, useRef } from 'react'
import {
  ArrowRight, ArrowUp, Bot, Check, ChevronRight, CircleAlert, Clock3, Download, FileText, Inbox, ListChecks,
  Loader2, LockKeyhole, MessageSquare, Monitor, Plus, RefreshCw, Search, ShieldCheck, Smartphone, User, X,
} from 'lucide-react'
import { Button, call, Empty, Field, IconButton, Modal, Problem, message, stamp, timeLeft } from './shared'

const names = {
  waiting:'待处理', running:'进行中', queued:'排队中', done:'已完成', failed:'失败', cancelled:'已取消', other:'其他',
}
const keyOf = row=>row ? JSON.stringify([row.site.id,row.id]) : ''
const isSame = (a,b)=>keyOf(a)===keyOf(b)
const statusText = key=>names[key] || '未知'
const rank = {waiting:0,failed:1,running:2,queued:3}
const priority = rows=>rows.slice().sort((a,b)=>(rank[a.status]??4)-(rank[b.status]??4))

function Badge({status}) {
  return <span className={'badge '+status}><i/>{statusText(status)}</span>
}

function Save({title,text}) {
  const [error,warn] = useState('')
  const [busy,setBusy] = useState(false)
  async function save() {
    setBusy(true)
    warn('')
    try { await call('export',{title,text}) } catch(e) {warn(message(e))}
    finally {setBusy(false)}
  }
  return <div className="save">
    <IconButton busy={busy} icon={Download} title="导出文本" disabled={!text} onClick={save}/>
    {error && <Problem>{error}</Problem>}
  </div>
}

function Section({icon:Icon,title,open,children,count}) {
  return <section className="panel home-panel">
    <button className="row more" onClick={open}><Icon/><h2>{title}</h2>
      {!!count && <span className="count">{count}</span>}<span className="spacer"/><ChevronRight/>
    </button>{children}
  </section>
}

function Record({row,kind,open,selected}) {
  const isTask = kind==='tasks'
  const unread = kind==='messages' && !row.read
  return <button className="record" aria-pressed={selected || false} onClick={open}>
    <span className="row">{unread && <i className="unread"/>}
      <strong className="clip">{row.title || '未命名'}</strong>
      {isTask ? <Badge status={row.status}/> : <small>{stamp(row.time)}</small>}
    </span>
    <span className="clip meta">{row.site.name}{isTask?' · '+row.source+' · '+stamp(row.time):row.summary?' · '+row.summary:row.text?' · '+row.text:''}</span>
  </button>
}

export function Overview({go,feed,sites,store,waiting,unread,ready,launch}) {
  const [metricSite,setMetricSite]=useState('')
  const hot=priority(feed.tasks).slice(0,4)
  const active=feed.tasks.filter(t=>['running','queued'].includes(t.status)).length
  const online=feed.nodes.filter(n=>n.online).length
  const today=new Date().toLocaleDateString('zh-CN',{month:'long',day:'numeric',weekday:'long'})
  const metricsId=sites.find(s=>s.id===metricSite)?.id || sites.find(s=>store[s.id]?.metrics?.length)?.id || sites[0]?.id
  const metrics=feed.metrics.filter(m=>m.site.id===metricsId)
  const onboard=sites.length===1 && sites[0].local && ready && !feed.threads.length && !hot.length && !feed.messages.length
  const connected=sites.filter(s=>store[s.id]?.received).length
  return <div className="scroll"><div className="page home">
    <div className="row page-heading"><div className="flex">
      <p>{today} · 已同步 {connected}/{sites.length} 个工作台</p>
      <h1>{!ready?'工作台暂不可用':waiting?'有 '+waiting+' 项任务待你处理':active?'有 '+active+' 项任务在推进':'工作概览'}</h1>
    </div><Button kind="outline" icon={Smartphone} onClick={()=>go('devices')}>连接手机</Button></div>
    {onboard ? <div className="first-steps">
      <button onClick={()=>launch('/hub-settings')}><span className="glyph"><Bot/></span><div><strong>配置智能体</strong><p>选择模型，填写服务凭据</p></div><ChevronRight/></button>
      <button onClick={()=>launch('/warehouse')}><span className="glyph"><FileText/></span><div><strong>导入本机数据</strong><p>从报表开始经营分析</p></div><ChevronRight/></button>
    </div> : <div className="pulse">
      {[[Clock3,'待处理',waiting,'tasks'],[ListChecks,'进行中及排队',active,'tasks'],[Inbox,'未读消息',unread,'messages'],[Monitor,'在线电脑',online,'nodes']].map(([Icon,title,value,page],i)=>
        <button key={title} onClick={()=>go(page)} className={'pulse-item '+(i===0 && waiting?'urgent':'')}>
          <span><Icon/>{title}</span><strong>{ready?value:'—'}</strong>
        </button>)}
    </div>}
    <div className="home-columns">
      <div className="stack">
        <Section title="近期任务" icon={ListChecks} open={()=>go('tasks')}>
          {hot.map(t=><Record key={keyOf(t)} row={t} kind="tasks" open={()=>go('tasks',t)}/>)}
          {!hot.length && <Empty icon={ListChecks} title={ready?'暂无任务':'任务尚未同步'} hint="待审批的任务会优先显示在这里。"/>}
        </Section>
        <section className="panel">
          <div className="row"><h2>经营快照</h2><span className="spacer"/>
            {sites.length>1 && <select className="compact" value={metricsId} onChange={e=>setMetricSite(e.target.value)} aria-label="查看工作台的经营快照">
              {sites.map(s=><option key={s.id} value={s.id}>{s.name}</option>)}
            </select>}
          </div>
          {metrics.length?<div className="metrics">{metrics.map((m,i)=><div key={i}><small>{m.label}</small><strong>{m.value??'—'}</strong><p>{m.hint}</p></div>)}</div>
            :<p className="muted">当前工作台暂无可用指标。</p>}
        </section>
      </div>
      <div className="stack">
        <Section title="收件箱" icon={Inbox} count={unread} open={()=>go('messages')}>
          {feed.messages.slice(0,4).map(m=><Record key={keyOf(m)} kind="messages" row={m} open={()=>go('messages',m)}/>)}
          {!feed.messages.length && <Empty icon={Inbox} title={ready?'暂无消息':'消息尚未同步'}/>}
        </Section>
        <Section title="继续对话" icon={MessageSquare} open={()=>go('chat')}>
          {feed.threads.slice(0,3).map(t=><Record key={keyOf(t)} row={t} kind="threads" open={()=>go('chat',t)}/>)}
          <Button kind="outline" className="wide" icon={Plus} onClick={()=>go('new')}>发起新对话</Button>
        </Section>
      </div>
    </div>
  </div></div>
}

function Split({title,rows,kind,active,select,filters,render,children,empty}) {
  const [q,setQ]=useState('')
  const visible=rows.filter(r=>[r.title,r.text,r.name,r.summary,r.source,r.site.name].join(' ').toLowerCase().includes(q.trim().toLowerCase()))
  return <div className="split">
    <section className="master">
      <div className="list-header">
        <div className="row"><h2>{title}</h2><span className="count">{visible.length}</span><span className="spacer"/>{filters}</div>
        <div className="with-icon"><input placeholder="筛选列表" aria-label="筛选列表" value={q} onChange={e=>setQ(e.target.value)}/><Search/></div>
      </div>
      <div className="scroll records">
        {visible.map(row=>render?render(row):<Record kind={kind} row={row} key={keyOf(row)} selected={isSame(active,row)} open={()=>select(row)}/>)}
        {!visible.length && <Empty title={q?'没有匹配项':empty || '暂无记录'}/>}
      </div>
    </section>
    <section className="detail">{children}</section>
  </div>
}

function useDetail(method,row) {
  const [reload,change] = useState(0)
  const [box,load] = useState({})
  const identifier = keyOf(row)
  useEffect(()=>{
    let gone=false
    if (!identifier) return
    load({loading:true})
    call(method,{site:row.site.id,id:row.id}).then(data=>{
      if (!gone) load({id:identifier,data})
    }).catch(err=>{if(!gone) load({id:identifier,error:message(err)})})
    return ()=>{gone=true}
  },[method,identifier,reload])
  return {...(box.id===identifier?box:{loading:true}),retry:()=>change(i=>i+1)}
}

function Approval({entry,task,done}) {
  const [confirm,ask] = useState('')
  const [now,tick] = useState(Date.now())
  const [error,warn] = useState('')
  const [busy,setBusy] = useState(false)
  const limit = useRef(Date.now()+285000)
  useEffect(()=>{
    const id=setInterval(()=>tick(Date.now()),1000)
    return ()=>clearInterval(id)
  },[])
  const expiry = Math.min(entry.expires?new Date(entry.expires).valueOf():Infinity,limit.current)
  const expired = !(expiry>now)
  async function decide() {
    if (busy || !confirm || !(expiry>Date.now()) || (entry.canApprove===false && confirm==='approve')) return
    setBusy(true)
    try {
      const receipt=await call('decide',{site:task.site.id,id:task.id,approvalId:entry.id,decision:confirm})
      if (receipt?.ok!==true) throw Error('未收到有效回执。')
      done(receipt,confirm)
    } catch (e) {warn(message(e)+' 请先刷新，核对工作台上的实际结果。')}
    finally {ask('');setBusy(false)}
  }
  return <article className="review">
    <div className="row"><ShieldCheck/><strong>{entry.title}</strong><span className="spacer"/><small>{expired?'请刷新核对':'核对有效期 '+timeLeft(expiry,now)}</small></div>
    <p className="body">{entry.detail}</p>
    <Problem>{error}</Problem>
    <div className="actions">
      <Button disabled={busy||expired||!!error} kind="outline" onClick={()=>ask('reject')}>拒绝</Button>
      <Button disabled={busy||expired||!!error||entry.canApprove===false} kind="primary" onClick={()=>ask('approve')}>批准</Button>
    </div>
    {confirm && <Modal title={confirm==='approve'?'确认批准':'确认拒绝'} close={()=>ask('')} busy={busy}>
      <p>{task.site.name} · {task.site.user} · {task.source}</p>
      <h3>{task.title}</h3><strong>{entry.title}</strong>
      <div className="body">{entry.detail}</div>
      <p className="warning-check">{expired?'核对已过期，请关闭并刷新。':'此决定将提交给工作台，可能影响真实操作或广告投放。'}</p>
      <div className="actions"><Button disabled={busy} onClick={()=>ask('')}>返回</Button>
        <Button kind={confirm==='approve'?'primary':'danger'} busy={busy} disabled={expired} onClick={decide}>{confirm==='approve'?'确认批准':'确认拒绝'}</Button>
      </div>
    </Modal>}
  </article>
}

const adReceipts={
  executed:'广告调整已执行', desktop_pending:'广告调整已批准，等待电脑执行', rejected:'广告调整已拒绝',
}

export function TaskView({task,refresh,toast,pin}) {
  const {data,loading,error,retry}=useDetail('task',task)
  const [receipt,saveReceipt] = useState('')
  const agent=task.id.startsWith('agent:')
  const closed=agent && !!receipt
  function confirmed(result,decision) {
    const action=decision==='approve'?'已批准':'已拒绝'
    saveReceipt(agent?'本次智能体请求'+action:adReceipts[result.status] || '本次操作'+action)
    pin?.(task)
    toast('决定已提交')
    // Agent requests exist only while pending. The accepted decision is the
    // terminal receipt. Other tasks may have new steps or execution details.
    if (!agent) retry()
    refresh(task.site.id,true)
  }
  return <div className="scroll article">
    <div className="row"><span className="meta clip">{task.site.name} · {task.site.user}</span><span className="spacer"/>
      {!closed && <IconButton title="刷新任务" busy={loading} icon={RefreshCw} onClick={retry}/>}
      <Save title={data?.title} text={data?[data.title,data.source,receipt,!closed && statusText(data.status),data.summary,data.detail].filter(Boolean).join('\n\n'):''}/>
    </div>
    {receipt && <div className="receipt" role="status"><Check/><div><strong>{receipt}</strong><p>{task.title || task.id} · {task.site.name}</p></div></div>}
    <Problem retry={retry}>{error && (receipt?'已收到回执，后续详情读取失败。'+error:error)}</Problem>
    {data && <>
      <h1>{data.title}</h1>
      <div className="row">{!closed && <Badge status={data.status}/>}<span className="meta">{data.source} · {stamp(data.time)}</span></div>
      {!closed && data.approvals?.map(a=><Approval key={a.id} entry={a} task={{...data,site:task.site}} done={confirmed}/>)}
      {data.summary && data.summary!==data.detail && <p className="summary">{data.summary}</p>}
      {data.detail && <div className="body">{data.detail}</div>}
      <small className="footnote">任务编号 · {data.id}</small>
    </>}
  </div>
}

export function Tasks({feed,item,go,...rest}) {
  const [filter,choose]=useState('')
  const [pinned,pin] = useState(null)
  useEffect(()=>{if(item){choose('');pin(null)}},[item])
  const rows=priority(feed.tasks).filter(t=>!filter||t.status===filter)
  const active = item || pinned || rows[0]
  return <Split title="任务" kind="tasks" rows={rows} active={active} select={row=>go('tasks',row)}
    filters={<select aria-label="任务状态" className="compact" value={filter} onChange={e=>{choose(e.target.value);pin(null);go('tasks')}}>
      <option value="">全部状态</option>
      {Object.entries(names).map(([id,label])=><option key={id} value={id}>{label}</option>)}
    </select>}>
    {active?<TaskView key={keyOf(active)} task={active} pin={pin} {...rest}/>:<Empty icon={ListChecks} title="暂无任务" hint="智能体、Bot 和电脑任务会显示在这里。"/>}
  </Split>
}

function MailView({row,refresh,openTask,toast}) {
  const [busy,setBusy]=useState(false)
  const [error,warn]=useState('')
  const [done,mark]=useState(false)
  async function read() {
    setBusy(true)
    try {
      await call('read',{site:row.site.id,id:row.id})
      mark(true)
      toast('已标为已读')
      refresh(row.site.id,true)
    } catch(e){warn(message(e))}
    finally {setBusy(false)}
  }
  return <div className="scroll article">
    <div className="row"><span className="meta clip">{row.site.name} · {stamp(row.time)}</span><span className="spacer"/>
      <Save title={row.title} text={row.text}/>
    </div>
    <h1>{row.title}</h1><div className="body">{row.text}</div>
    <Problem>{error}</Problem>
    <div className="actions">
      {!row.read && !done && !row.sticky && <Button kind="outline" icon={Check} busy={busy} onClick={read}>标为已读</Button>}
      {row.taskId && <Button kind="primary" onClick={()=>openTask({id:row.taskId,site:row.site})}>查看任务<ArrowRight/></Button>}
    </div>
    {row.sticky && <p className="muted">请到对应任务处理这条持续提醒。</p>}
  </div>
}

export function Messages({feed,item,go,...rest}) {
  const [unread,toggle]=useState(false)
  const rows=feed.messages.filter(m=>!unread||!m.read)
  const active=item?feed.messages.find(r=>isSame(r,item))||item:rows[0]
  return <Split title="收件箱" kind="messages" rows={rows} active={active} select={row=>go('messages',row)}
    filters={<Button aria-pressed={unread} onClick={()=>{toggle(!unread);go('messages')}}>仅未读</Button>}>
    {active?<MailView row={active} key={keyOf(active)} {...rest}/>:<Empty icon={Inbox} title={unread?'已读完全部消息':'暂无消息'}/>}
  </Split>
}

const targets={lingxing:'领星',seller_central:'卖家平台',ads_console:'广告后台',ziniao:'紫鸟'}
const operations={'desk.ping':'测试连接','desk.inspect':'读取窗口','desk.goal':'派发目标'}
function NodeView({row,refresh,openTask,toast}) {
  const [action,setAction]=useState('')
  const [app,setApp]=useState('')
  const [goal,setGoal]=useState('')
  const [dry,setDry]=useState(true)
  const [confirm,ask]=useState(false)
  const [busy,setBusy]=useState(false)
  const [error,warn]=useState('')
  const allowed=Object.keys(operations).filter(k=>row.types?.includes(k) && (k==='desk.ping'||!row.locked))
  const apps=row.apps?.filter(a=>targets[a]) || []
  const type=allowed.includes(action)?action:allowed[0]
  const target=apps.includes(app)?app:apps[0]
  const snapshot=JSON.stringify([row.site.id,row.id,type,target,goal,dry])
  const valid=(!confirm || confirm===snapshot) && row.online && type && (type==='desk.ping'||target) && (type!=='desk.goal'||goal.trim())
  async function dispatch() {
    if (busy || !valid) return
    setBusy(true)
    warn('')
    try {
      const task=await call('dispatch',{site:row.site.id,nodeId:row.id,type,
        ...(type==='desk.ping'?{}:{app:target}),
        ...(type==='desk.goal'?{goal:goal.trim(),mode:dry?'dry':'background'}:{})})
      toast('已派发到 '+row.name)
      refresh(row.site.id,true)
      openTask({...task,site:row.site})
    } catch(e) {warn(message(e)+' 请先核对任务列表，避免重复派发。')}
    finally {ask(false);setBusy(false)}
  }
  return <div className="scroll article">
    <span className="meta">{row.site.name} · {row.id}</span><h1>{row.name}</h1>
    <p>{row.online?'在线':'离线'}{row.locked?' · 已锁屏':''}</p><p className="body">{row.detail}</p>
    {row.online && allowed.length>0 && <div className="panel stack">
      <Field title="操作">
        <select value={type} disabled={busy} onChange={e=>{setAction(e.target.value);setDry(true)}}>
          {allowed.map(k=><option key={k} value={k}>{operations[k]}</option>)}
        </select>
      </Field>
      {type!=='desk.ping' && <Field title="应用">
        <select value={target || ''} disabled={busy} onChange={e=>{setApp(e.target.value);setDry(true)}}>
          {!apps.length && <option value="">暂无可用应用</option>}
          {apps.map(a=><option key={a} value={a}>{targets[a]}</option>)}
        </select>
      </Field>}
      {type==='desk.goal' && <>
        <Field title="目标"><textarea value={goal} rows={4} maxLength={2000} disabled={busy} onChange={e=>{setGoal(e.target.value);setDry(true)}}/></Field>
        <label className="row"><input type="checkbox" checked={dry} disabled={busy} onChange={e=>setDry(e.target.checked)}/>仅演练，不执行实际操作</label>
      </>}
      <Button kind="primary" disabled={!valid} busy={busy} onClick={()=>type==='desk.ping'?dispatch():ask(snapshot)}>{operations[type]}</Button>
    </div>}
    <Problem>{error}</Problem>
    {confirm && <Modal title="核对派发目标" close={()=>ask(false)} busy={busy}>
      <p>{row.site.name} · {row.name} · {targets[target]}</p><h3>{operations[type]}</h3>
      {type==='desk.goal' && <p className="body">{goal}</p>}
      <p className="warning-check">{!valid?'电脑状态变化，请返回。':type==='desk.inspect'?'读取目标应用窗口中的内容。':dry?'仅派发演练。':'将允许在目标电脑上执行实际操作。'}</p>
      <div className="actions"><Button disabled={busy} onClick={()=>ask(false)}>返回</Button>
        <Button kind="primary" disabled={!valid} busy={busy} onClick={dispatch}>确认派发</Button>
      </div>
    </Modal>}
  </div>
}

export function Nodes({feed,item,go,...rest}) {
  const active=item?feed.nodes.find(r=>isSame(r,item)):feed.nodes[0]
  return <Split title="执行电脑" rows={feed.nodes} render={n=><button className="record" key={keyOf(n)}
      aria-pressed={isSame(n,active)} onClick={()=>go('nodes',n)}>
      <span className="row"><strong className="clip">{n.name}</strong><small>{n.online?(n.locked?'已锁屏':'在线'):'离线'}</small></span>
      <span className="meta">{n.site.name}</span>
    </button>}>
    {active?<NodeView key={keyOf(active)} row={active} {...rest}/>:<Empty icon={Monitor} title="未选择执行电脑" hint="在工作台的设备中心绑定 IvyeaAgent 后，可在这里派发任务。"/>}
  </Split>
}

function Conversation({site,setSite,sites,row,drafts,outbox,send,go,consume}) {
  const {data,error,loading,retry}=useDetail('thread',row)
  const slot=JSON.stringify([site.id,row?.id || ''])
  const [text,setText]=useState(drafts.get(slot) || '')
  const [fallback,remember]=useState(null)
  const ref=useRef(null)
  const list=useRef(null)
  const request=outbox[slot]
  const sending=request?.pending
  const result=request?.result
  useEffect(()=>{
    if (!result) return
    consume(slot)
    setText('')
    remember({question:request.text,answer:result.text})
    retry()
  },[result])
  const log=data?.items || []
  useEffect(()=>{
    if (list.current) list.current.scrollTop=list.current.scrollHeight
  },[data,sending,result])
  function change(value) {
    drafts.set(slot,value)
    setText(value)
  }
  function submit() {
    if (!text.trim() || sending || (row && (!data || loading))) return
    send(slot,site,row,text.trim())
  }
  const title=data?.title || row?.title || '新建对话'
  return <>
    <header className="conversation-head row">
      <strong className="clip">{title}</strong>
      <span className="spacer"/>
      {!row && sites.length>1?<select className="compact" value={site.id} onChange={e=>setSite(e.target.value)} aria-label="发送到工作台">
        {sites.map(s=><option key={s.id} value={s.id}>{s.name}</option>)}
      </select>:<small className="clip">{site.name}</small>}
      {row && <>
        <IconButton title="刷新对话" busy={loading} onClick={retry} icon={RefreshCw}/>
        <Save title={title} text={log.map(it=>(it.role==='user'?'我':'智能体')+'\n'+it.text).join('\n\n')}/>
      </>}
    </header>
    <div className="scroll conversation-list" ref={list}>
      {error && <Problem retry={retry}>{error}</Problem>}
      {!row && !sending && <div className="conversation-welcome">
        <span className="glyph"><Bot/></span>
        <h1>今天想分析什么？</h1><p>只读规划对话，发送前可修改问题。</p>
        <div className="suggestions">
          {['梳理近期广告投放的异常，列出优先排查项','根据现有数据分析库存与补货风险','帮我整理一份本周运营复盘提纲'].map(prompt=>
            <Button key={prompt} kind="outline" onClick={()=>{change(prompt);ref.current?.focus()}}>{prompt}<ArrowUp/></Button>)}
        </div>
      </div>}
      {log.map((it,i)=><div key={i} className={'turn '+it.role}>
        <div className="row">{it.role==='user'?<User/>:<Bot/>}
          <strong>{it.role==='user'?'我':it.role==='assistant'?'智能体':'系统'}</strong> <small>{stamp(it.time)}</small>
        </div>
        <div className="body">{it.text}</div>
      </div>)}
      {sending && <>
        <div className="turn user"><div className="body">{request.text}</div></div>
        <p className="row"><Loader2 className="spin"/>智能体正在处理，可切换到其他工作。</p>
      </>}
      {!sending && fallback && !loading && !log.some(it=>it.role==='assistant'&&it.text===fallback.answer) && <div className="turn">
        <small>本次回复 · 暂未写入会话历史</small>
        <div className="body">{fallback.answer}</div>
      </div>}
      {row && !loading && !log.length && !error && !sending && !fallback && <Empty title="暂无对话内容"/>}
    </div>
    <div className="composer">
      {request?.error && <Problem>{request.error} 请核对最新会话后再决定是否重发。</Problem>}
      <div className="compose-box">
        <textarea rows="3" aria-label="消息" ref={ref} value={text} disabled={sending} placeholder={'发消息给 '+site.name+' 的智能体…'}
          onChange={e=>change(e.target.value)} maxLength={16000} onKeyDown={e=>{
            if (e.key==='Enter' && !e.shiftKey && !e.nativeEvent.isComposing && e.keyCode!==229) {e.preventDefault();submit()}
          }}/>
        <div className="row">
          <small>只读规划 · Shift + Enter 换行</small><span className="spacer"/>
          <Button kind="primary" icon={ArrowUp} aria-label="发送消息" disabled={!text.trim() || !!(row && (error || loading))} busy={sending} onClick={submit}>发送</Button>
        </div>
      </div>
    </div>
  </>
}

export function Conversations({item,sites,feed,go,create,siteId,setSite, ...props}) {
  const active=create?null:item || feed.threads[0]
  const site=active?.site || sites.find(s=>s.id===siteId) || sites[0]
  return <Split title="会话" kind="threads" rows={feed.threads} active={active} select={t=>go('chat',t)}
    filters={<IconButton icon={Plus} title="新建会话" onClick={()=>go('new')}/>}>
    <Conversation key={keyOf(active) || site.id} site={site} setSite={setSite} sites={sites} row={active} go={go} {...props}/>
  </Split>
}
