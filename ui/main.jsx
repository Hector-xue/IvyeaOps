import React, { useEffect, useState, useRef, useCallback, useMemo } from 'react'
import { createRoot } from 'react-dom/client'
import {
  Check, ChevronRight, CircleAlert, Globe, HardDrive, Inbox, Laptop, Layers, ExternalLink, SlidersHorizontal,
  LayoutDashboard, ListTodo, Loader2, MessageSquare, Monitor, PanelLeft, Plus, RefreshCw,
  Search, Settings2, Smartphone, SquarePen, X,
} from 'lucide-react'
import { Brand, Button, call, Empty, IconButton, Modal, Problem, message, stamp } from './shared'
import { Welcome, Login } from './Connect'
import { Devices, Preferences } from './Settings'
import { Overview, Messages, Tasks, Nodes, Conversations, TaskView } from './Work'
import { UpdateBanner, UpdateDialog, useUpdates } from './Updates'
import './style.css'

const NAV = {
  home: ['工作台', LayoutDashboard], tasks: ['任务与审批', ListTodo], chat: ['智能体对话', MessageSquare],
  messages: ['收件箱', Inbox], nodes: ['执行电脑', Monitor], devices: ['手机配对', Smartphone],
  settings: ['设置', Settings2],
}
const initial = { page: 'home', scope: '' }
function useSync(state, notify) {
  const [store, update] = useState({})
  const requests = useRef(new Map())
  const known = useRef(new Map())
  const available = useRef([])
  available.current = state?.sites || []

  const refresh = useCallback(async (id, force = false) => {
    if (!available.current.find(s=>s.id===id && (!s.local || s.url))) return
    if (!force && requests.current.has(id)) return requests.current.get(id)
    const request = call('overview', { site: id })
    requests.current.set(id, request)
    update(old=>({...old,[id]:{...old[id], loading: true}}))
    try {
      const value = await request
      if (requests.current.get(id) !== request) return
      const items = (value.messages || []).filter(m=>!m.read)
      const previous = known.current.get(id)
      if (notify.current && previous && items.some(m=>!previous.has(m.id))) {
        call('notify', {title:'IvyeaOps 桌面端', text:'收件箱有新动态，打开客户端查看。'}).catch(()=>{})
      }
      if (!value.warnings?.some(text=>text.includes('收件箱')) || items.length) known.current.set(id,new Set(items.map(m=>m.id)))
      update(old=>({...old,[id]:{...value, loading:false, received:Date.now()}}))
    } catch (err) {
      if (requests.current.get(id) !== request) return
      update(old=>({...old,[id]:{error:message(err),loading:false}}))
    } finally {
      if (requests.current.get(id)===request) requests.current.delete(id)
    }
  }, [notify])
  const reset = useCallback(()=>{
    requests.current.clear()
    known.current.clear()
    update({})
  },[])
  useEffect(()=>{
    function poll() {
      for (const s of available.current) refresh(s.id)
    }
    poll()
    const timer = setInterval(poll, 45000)
    window.addEventListener('online',poll)
    return ()=>{clearInterval(timer); window.removeEventListener('online',poll)}
  },[state,refresh])
  return { store, refresh, reset }
}

function Launcher({close,go,sites,feed,select}) {
  const [query, setQuery] = useState('')
  const [cursor,setCursor] = useState(0)
  const options = [
    { title:'新建对话', icon:SquarePen, action:()=>go('new') },
    ...Object.entries(NAV).map(([id,[title,icon]])=>({title,icon,action:()=>go(id)})),
    ...sites.map(s=>({title:s.name,sub:s.user,icon:Laptop,action:()=>select(s.id)})),
    ...['tasks','threads','messages'].flatMap(k=>feed[k].map(item=>({
      title:item.title,sub:item.site.name,icon:k==='tasks'?ListTodo:k==='threads'?MessageSquare:Inbox,
      action:()=>go(k==='threads'?'chat':k,item),
    }))),
  ].filter(item=>[item.title,item.sub].join(' ').toLowerCase().includes(query.toLowerCase().trim())).slice(0,60)
  const move = pos => {
    const index = (pos+options.length)%options.length
    setCursor(index)
    document.getElementById('res'+index)?.scrollIntoView({block:'nearest'})
  }
  return <Modal title="快速查找" className="launcher" close={close}>
    <div className="with-icon"><input data-focus placeholder="搜索当前范围内的任务、会话和消息" value={query}
      onChange={e=>{setQuery(e.target.value);setCursor(0)}} onKeyDown={e=>{
        if (!options.length || e.nativeEvent.isComposing) return
        if (e.key==='Enter') options[cursor]?.action()
        if (['ArrowDown','ArrowUp'].includes(e.key)) {e.preventDefault(); move(cursor+(e.key==='ArrowDown'?1:-1))}
      }}/><Search/></div>
    <div className="results">{options.map(({title,sub,icon:Icon,action},i)=>
      <button key={i} id={'res'+i} onClick={action} className={'row '+(cursor===i?'active':'')}>
        <Icon/><span className="clip">{title}</span><small>{sub}</small>
      </button>)}
      {!options.length && <Empty title="没有匹配项"/>}
    </div>
  </Modal>
}

function App() {
  const updates = useUpdates()
  const [state,setState] = useState(null)
  const [revision,setRevision] = useState(0)
  const [session,setSession] = useState(0)
  const [local,setLocal] = useState()
  const [starting,setStarting] = useState('')
  const [windowError,windowWarn] = useState('')
  const [opening,busyWindow] = useState('')
  const [failure,setFailure] = useState('')
  const [view,setView] = useState(initial)
  const [connecting,lockLogin] = useState(false)
  const [modal,display] = useState(null)
  const [flash,setFlash] = useState('')
  const [folded,setFolded] = useState(false)
  const [enabled,setEnabled] = useState(()=>localStorage.getItem('ivy.notifications')==='1')
  const notify = useRef(enabled)
  const {store,refresh,reset} = useSync(state,notify)
  const drafts = useRef(new Map())
  const [outbox,setOutbox] = useState({})
  const counter = useRef(0)
  const epoch = useRef(0)
  const {page,scope,item} = view
  const sites = state?.sites || []
  const filtered = sites.filter(s=>!scope || scope===s.id)
  const site = filtered[0]
  const personal=filtered.find(s=>s.local)
  const paused=personal && (!personal.url || local?.running===false)
  const onlyPaused=paused && filtered.length===1
  const available=filtered.filter(s=>!s.local || !paused)
  const contextId=item?.site?.id || view.composer
  const primary=contextId?available.find(s=>s.id===contextId):(available.length===1?available[0]:null)
  const launchTarget=primary?.id
  async function launch(path,id=launchTarget) {
    if (!id) { display({type:'choose',path}); return }
    windowWarn('')
    display(null)
    busyWindow(path)
    try { await call('open',{site:id,path}) }
    catch (err) { windowWarn(message(err)) }
    finally { busyWindow('') }
  }

  function go(key,selected=null) {
    display(null)
    const create=key==='new'?++counter.current:null
    setView(v=>({...v,page:key==='new'?'chat':key,item:selected,create,composer:null}))
  }
  function chooseComposer(id) {
    const create=++counter.current
    setView(v=>({...v,page:'chat',item:null,create,composer:id}))
  }
  function select(id) {
    display(null)
    setView({page:'home',scope:id})
  }
  function accept(next) {
    epoch.current++
    reset()
    drafts.current.clear()
    setOutbox({})
    setSession(s=>s+1)
    setState(next)
    setFailure('')
    windowWarn('')
    select('')
    checkLocal()
  }

  async function checkLocal() {
    try { setLocal(await call('local')) } catch (e) {setFailure(message(e))}
  }
  async function initialize() {
    setFailure('')
    checkLocal()
    try {setState(await call('state'))} catch (e) {setFailure(message(e))}
  }
  async function service(action) {
    if (starting) return
    setStarting(action)
    setFailure('')
    try {
      const next=await call(action)
      if (action==='start') setLocal(await call('local'))
      accept(next)
    }
    catch (e) { setFailure(message(e)); checkLocal() }
    finally { setStarting('') }
  }
  useEffect(()=>{
    initialize()
    const clean = window.ivy?.onChange?.(()=>{
      checkLocal()
      call('state').then(next=>setState(current=>{
        const before=current?.sites.find(s=>s.local)
        const after=next.sites.find(s=>s.local)
        if (before && after && before.url!==after.url) return next
        return current
      })).catch(err=>setFailure(message(err)))
      setRevision(v=>v+1)
    })
    const nav = window.ivy?.onNavigate?.(key=>{
      if (!document.querySelector('dialog[open]') && (NAV[key] || key==='new')) go(key)
    })
    return ()=>{clean?.();nav?.()}
  },[])
  useEffect(()=>{
    if (!flash) return
    const t=setTimeout(()=>setFlash(''),4200)
    return ()=>clearTimeout(t)
  },[flash])
  useEffect(()=>{
    function shortcut(e) {
      if (!sites.length || e.isComposing || document.querySelector('dialog[open]')) return
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase()==='k') {e.preventDefault();display({type:'search'})}
      if (e.key==='Escape' && !['INPUT','TEXTAREA','SELECT'].includes(document.activeElement?.tagName) && item) go(page)
    }
    window.addEventListener('keydown',shortcut)
    return ()=>window.removeEventListener('keydown',shortcut)
  },[sites,page,item])

  const feed = useMemo(()=>{
    const result = {}
    for (const k of ['tasks','messages','threads','nodes','metrics']) {
      result[k] = filtered.flatMap(s=>(store[s.id]?.[k] || []).map(row=>({...row,site:s})))
      if (!['nodes','metrics'].includes(k)) result[k].sort((a,b)=>String(b.time||'').localeCompare(String(a.time||'')))
    }
    return result
  },[state,store,scope])
  if (!state) return <div className="launch"><Brand/>{failure ? <Problem retry={initialize}>{failure}</Problem> : <Loader2 className="spin"/>}</div>
  if (!sites.length) return <><Welcome updates={updates} local={local} busy={!!starting} onSuccess={accept} start={()=>service('start')} error={failure} retry={initialize}/>
    <UpdateDialog updates={updates} current={state.version}/></>

  const notices = filtered.flatMap(s=>{
    if (s.local && paused) return []
    const row=store[s.id]
    if (row?.error) return [{s,error:row.error}]
    if (row?.warnings?.length) return [{s,warning:row.warnings.join(' · ')}]
    return []
  })
  const waiting = feed.tasks.filter(t=>t.status==='waiting').length
  const unread = feed.messages.filter(m=>!m.read).length
  const loading = filtered.some(s=>store[s.id]?.loading)
  const synced = Math.max(...filtered.map(s=>store[s.id]?.received || 0))
  const login = s=>display({type:'login',site:s})
  const openTask = task=>display({type:'task',task})
  const sync = ()=>filtered.forEach(s=>refresh(s.id))
  const ready = filtered.some(s=>store[s.id]?.received)
  const helpers = { go, openTask, refresh, toast:setFlash, feed, sites:filtered, scope, item, login, store, ready }
  function nav(key, count) {
    const [title,Icon] = NAV[key]
    return <button key={key} aria-label={title} className="nav" aria-current={page===key?'page':undefined} onClick={()=>go(key)} title={title}>
      <Icon/><span>{title}</span>{!!count && <b>{count>99?'99+':count}</b>}
    </button>
  }
  async function send(key, s, thread, text) {
    const generation = epoch.current
    setOutbox(old=>({...old,[key]:{pending:true,text}}))
    try {
      const res = await call('send',{site:s.id,...(thread?{id:thread.id}:{}), text})
      if (generation!==epoch.current) return
      drafts.current.delete(key)
      setOutbox(old=>{
        const next={...old}
        if (thread) next[key]={result:res,text}
        else {
          delete next[key]
          next[JSON.stringify([s.id,res.id])]={result:res,text}
        }
        return next
      })
      if (!thread) setView(current=>{
        if (current.page!=='chat' || current.item || current.create!==view.create) return current
        if ((current.scope && current.scope!==s.id) || (current.composer && current.composer!==s.id)) return current
        return {...current,create:null,composer:null,item:{site:s,id:res.id,title:text.slice(0,52)}}
      })
      refresh(s.id,true)
      setFlash('已收到回复')
    } catch (e) {
      if (generation===epoch.current) setOutbox(old=>({...old,[key]:{error:message(e),text}}))
    }
  }
  return <div className={'app'+(folded?' folded':'')}>
    <aside className="sidebar">
      <div className="side-head"><Brand/></div>
      <section className="side-scroll">
        <button className="find nav" onClick={()=>display({type:'search'})} title="快速查找"><Search/><span>快速查找</span><kbd>Ctrl K</kbd></button>
        {nav('home')}
        {nav('tasks',waiting)}
        {nav('chat')}
        {nav('messages',unread)}
        {nav('nodes')}
        <div className="section-title"><span>工作台</span><IconButton icon={Plus} title="添加工作台" onClick={()=>login()}/></div>
        <button className="nav site-select" aria-pressed={!scope} onClick={()=>select('')} title="全部工作台"><Layers/><span>全部工作台</span>{!scope && <Check/>}</button>
        {sites.map(s=><button key={s.id} className="nav site-select" onClick={()=>select(s.id)} aria-pressed={scope===s.id} title={s.name}>
          <span className="site-icon">{s.local?<HardDrive/>:<Globe/>}<i className={'dot '+(store[s.id]?.received?'on':store[s.id]?.error?'off':'')}/></span>
          <span className="clip">{s.name}</span>{scope===s.id && <Check/>}
        </button>)}
      </section>
      <div className="side-foot">
        {flash && <div role="status" className="toast"><Check/><span>{flash}</span><IconButton icon={X} title="关闭" onClick={()=>setFlash('')}/></div>}
        {nav('devices')}{nav('settings')}
        <div className="identity" title={state.name}>
          <span>{(state.name||'I').slice(0,1).toUpperCase()}</span>
          <div><strong className="clip">{state.name}</strong><small>桌面端 · {state.version}</small></div>
        </div>
      </div>
    </aside>
    <main>
      <header className="toolbar">
        <IconButton icon={PanelLeft} title={folded?'展开侧栏':'收起侧栏'} onClick={()=>setFolded(!folded)}/>
        <span className="crumb clip">{page==='settings'||page==='devices'?'本机':scope?site?.name:'全部工作台'}</span>
        <ChevronRight/><strong>{NAV[page][0]}</strong>
        <span className="spacer"/>
        <span className="sync-state">{loading?'正在同步':synced?'上次同步 '+stamp(synced):'尚未同步'}</span>
        <IconButton title="刷新数据" icon={RefreshCw} busy={loading} onClick={sync}/>
        {onlyPaused ? <Button kind="primary" icon={HardDrive} disabled={!!starting || !local?.installed} busy={!!starting}
          onClick={()=>service('start')}>{starting?'正在准备…':'启动本机工作台'}</Button> : <>
        <div className="fast-links">
          <Button icon={primary?.local ? LayoutDashboard : ExternalLink} busy={opening==='/'} disabled={!!opening}
            title={(primary?.local?'应用内打开 · ':'浏览器打开 · ')+(launchTarget?primary?.name:'选择工作台')} onClick={()=>launch('/')}>完整工作台</Button>
          <Button icon={SlidersHorizontal} busy={opening==='/hub-settings'} disabled={!!opening}
            title={primary?(primary.local?'应用内配置 · ':'浏览器配置 · ')+primary.name:'选择要配置的工作台'} onClick={()=>launch('/hub-settings')}>系统配置</Button>
        </div>
        <Button kind="primary" icon={SquarePen} onClick={()=>go('new')}>新建对话</Button></>}
      </header>
      <UpdateBanner updates={updates}/>
      <div className="work" key={session}>
        {failure && <Problem retry={()=>{setFailure('');checkLocal()}}>{failure}</Problem>}
        {paused && !onlyPaused && page!=='settings' && <div role="status" className="notice">
          <HardDrive/><span>本机独立空间已停止</span><Button busy={!!starting} disabled={!local?.installed} onClick={()=>service('start')}>启动本机工作台</Button>
        </div>}
        {windowError && <div className="notice" role="alert"><span>{windowError}</span><IconButton title="关闭" icon={X} onClick={()=>windowWarn('')}/></div>}
        {notices.length>0 && !['settings','devices'].includes(page) && <div className="notices">
          {notices.map(({s,error,warning})=><div key={s.id} className="notice" role="status">
            <CircleAlert/><span>{s.name} · {error||warning}</span>
            {error && (s.local?<Button onClick={()=>go('settings')}>管理</Button>:<Button onClick={()=>login(s)}>重新登录</Button>)}
            <Button disabled={store[s.id]?.loading} onClick={()=>refresh(s.id)}>重试</Button>
          </div>)}
        </div>}
        {page==='devices'?<Devices {...helpers} sites={sites} revision={revision}/>
          :page==='settings'?<Preferences updates={updates} {...helpers} sites={sites} state={state} local={local} enabled={enabled} accept={accept}
            busy={!!starting} service={service} toggle={v=>{notify.current=v;setEnabled(v);localStorage.setItem('ivy.notifications',v?'1':'0')}}/>
          :onlyPaused?<Empty icon={HardDrive} title={starting?'正在准备本机工作台…':'本机独立空间已停止'}
            hint={local?.installed?'已保留数据和配对记录。重新启动后，手机即可继续连接。':'请检查 Windows 版是否已完整安装。'}
            action={!starting?'连接已有工作台':''} onAction={()=>login()}/>
          :!ready && !feed.tasks.length && (loading || !notices.length)?<div className="launch"><Loader2 className="spin"/>正在读取工作台</div>
          :page==='home'?<Overview {...helpers} launch={launch} waiting={waiting} unread={unread}/>
          :page==='messages'?<Messages {...helpers}/>
          :page==='tasks'?<Tasks {...helpers}/>
          :page==='nodes'?<Nodes {...helpers}/>
          :<Conversations {...helpers} sites={available} key={scope} create={view.create} siteId={view.composer} setSite={chooseComposer} drafts={drafts.current} outbox={outbox} send={send}
            consume={slot=>setOutbox(old=>{const next={...old};delete next[slot];return next})}/>}
      </div>
    </main>
    <UpdateDialog updates={updates} current={state.version}/>
    {modal?.type==='choose' && <Modal title="选择工作台" close={()=>display(null)}>
      <p>本机独立空间在应用内打开，其他工作台在浏览器中单独登录。</p>
      {available.map(s=><Button key={s.id} kind="outline" className="wide" onClick={()=>launch(modal.path,s.id)}>
        <span className="clip">{s.name} · {s.user}</span>{s.local?<HardDrive/>:<ExternalLink/>}
      </Button>)}
    </Modal>}
    {modal?.type==='search' && <Launcher close={()=>display(null)} go={go} sites={sites} feed={feed} select={select}/>}
    {modal?.type==='login' && <Modal title={modal.site?'重新登录':'添加工作台'} busy={connecting} close={()=>display(null)}>
      <Login existing={modal.site} lock={lockLogin} wasConnected onSuccess={accept}/>
    </Modal>}
    {modal?.type==='task' && <Modal className="task-modal" title="任务详情" close={()=>display(null)}>
      <TaskView task={modal.task} {...helpers}/>
    </Modal>}
  </div>
}
createRoot(document.getElementById('root')).render(<App/>)
