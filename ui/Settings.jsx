import { UpdatePanel } from './Updates'
import React, { useEffect, useState, useCallback, useRef } from 'react'
import {
  Bell, Check, ChevronRight, ExternalLink, Eye, Globe, HardDrive, KeyRound, LockKeyhole,
  Monitor, Plus, Power, QrCode, RefreshCw, ShieldCheck, Smartphone, Trash2, Wifi,
} from 'lucide-react'
import { Button, call, Empty, Field, IconButton, Modal, Problem, message, stamp, timeLeft } from './shared'

function PairingImage({src}) {
  const ref = useRef(null)
  useEffect(()=>{
    const img = ref.current
    // encode() renders each QR module and each unit of quiet zone at 6 px.
    // Use an integer number of screen pixels per module, even at 125/150%.
    const align = ()=>{
      if (!img.naturalWidth || img.naturalWidth % 6 !== 0) return
      const units = img.naturalWidth / 6
      const scale = window.devicePixelRatio || 1
      const side = units * Math.max(3, Math.round(294*scale/units)) / scale
      img.style.width = img.style.height = side+'px'
    }
    align()
    img.addEventListener('load',align)
    window.addEventListener('resize',align)
    return ()=>{
      img.removeEventListener('load',align)
      window.removeEventListener('resize',align)
    }
  },[src])
  return <img ref={ref} width="294" height="294" src={src} alt="一次性手机配对码" draggable="false"/>
}

function Offer({grant, close}) {
  const [now,tick] = useState(Date.now())
  const [show,reveal] = useState(false)
  useEffect(()=>{
    const timer = setInterval(()=>tick(Date.now()),1000)
    return ()=>clearInterval(timer)
  },[])
  const expired = new Date(grant.expires).valueOf() <= now
  return <Modal close={close} title="用 IvyeaOps 手机端扫码">
    <div className="stack qr">
      <p>{grant.label} · {grant.write?'可操作':'只读'} · {grant.address}</p>
      {expired?<Empty icon={QrCode} title="配对码已过期" hint="请关闭此窗口重新生成。"/>:<>
        <PairingImage src={grant.qr}/>
        <p>请勿转发或截屏 · {timeLeft(grant.expires,now)} 后过期</p>
        <Button onClick={()=>reveal(v=>!v)}>{show?'隐藏配对内容':'无法扫码，改为手动配对'}</Button>
        {show && <textarea aria-label="手动配对内容" readOnly value={grant.code} rows={4} onFocus={e=>e.target.select()}/>}
      </>}
      <Button kind="outline" onClick={close}>{expired?'关闭':'取消本次配对'}</Button>
    </div>
  </Modal>
}

export function Devices({sites,scope,revision,toast,store}) {
  const [info,setInfo] = useState({devices:[],addresses:[]})
  const [selected,setSelected] = useState('')
  const [custom,toggleCustom] = useState(false)
  const [manual,setManual] = useState('')
  const [scanning,scan] = useState(true)
  const address=custom?manual:selected
  const [site,choose] = useState(scope || sites[0].id)
  const [write,allow] = useState(false)
  const [error,warn] = useState('')
  const [busy,setBusy] = useState(false)
  const [grant,show] = useState()
  const [revoke,ask] = useState()
  const [caution,enable] = useState(false)
  const alive = useRef(true)
  const pending = useRef(false)
  const operation = useRef(0)
  const target=sites.find(s=>s.id===site)
  const paused=target?.local && !target.url
  const canPair=!!target && !paused && !store[site]?.error && !scanning && !!info.addresses.length &&
    (custom?!!manual.trim():info.addresses.includes(selected)) && (!write || caution)
  const load=useCallback(async()=>{
    const serial = ++operation.current
    scan(true)
    try {
      const next = await call('devices')
      if (serial!==operation.current) return
      setInfo(next)
      setSelected(old=>next.addresses.includes(old)?old:next.addresses[0] || '')
      warn('')
    } catch(e) {
      if (serial===operation.current) {
        setInfo(old=>({...old,addresses:[]}))
        warn(message(e))
      }
    } finally {
      if (serial===operation.current) scan(false)
    }
  },[])
  useEffect(()=>{
    alive.current=true
    const rescan=()=>{if (!pending.current) load()}
    window.addEventListener('online',rescan)
    window.addEventListener('focus',rescan)
    return ()=>{
      window.removeEventListener('online',rescan)
      window.removeEventListener('focus',rescan)
      operation.current++
      alive.current=false
      if (pending.current) call('cancelOffer').catch(()=>{})
    }
  },[])
  useEffect(()=>{
    load()
    if (pending.current) {
      pending.current=false
      show(null)
      toast('设备列表已更新，请核对授权')
    }
  },[revision])
  async function generate(e) {
    e.preventDefault()
    if (busy || !canPair) return
    setBusy(true)
    warn('')
    pending.current=true
    try {
      const offer=await call('offer',{site,address:address.trim(),write})
      if (!alive.current || !pending.current) return
      show({...offer,write,address,label:sites.find(s=>s.id===site)?.name})
      load()
    } catch(e) {pending.current=false; warn(message(e))}
    finally {setBusy(false)}
  }
  async function cancel() {
    pending.current=false
    show(null)
    setBusy(true)
    try {await call('cancelOffer')} catch(e) {warn('无法确认配对码是否已作废。'+message(e))}
    finally {setBusy(false)}
  }
  async function disconnect() {
    setBusy(true)
    warn('')
    try {
      await call('revoke',{id:revoke.id})
      await load()
      toast('已撤销手机授权')
    } catch(e) {warn(message(e))}
    finally {ask(null); setBusy(false)}
  }
  const siteName = id=>sites.find(s=>s.id===id)?.name || '原工作台'
  return <div className="scroll"><div className="page">
    <h1>手机配对</h1>
    <p className="desc">用 IvyeaOps 手机端扫码，或从相册选择二维码。电脑需要保持开机并运行客户端。</p>
    <Problem>{error}</Problem>
    <Problem retry={load}>{info.warnings?.join(' · ')}</Problem>
    <div className="devices-grid">
      <form onSubmit={generate} className="stack panel">
        <div className="row"><span className="glyph"><QrCode/></span><h2>连接手机</h2>
          <span className="spacer"/><Button icon={RefreshCw} disabled={busy} busy={scanning} onClick={load}>刷新地址</Button>
        </div>
        <Field title="授权工作台">
          <select value={site} onChange={e=>{choose(e.target.value);allow(false);enable(false)}}>
            {sites.map(s=><option key={s.id} value={s.id}>{s.name} · {s.user}</option>)}
          </select>
        </Field>
        {!scanning && !info.addresses.length && <p role="status" className="danger-text">未检测到局域网或专网地址，请连接网络后刷新。</p>}
        {!!info.addresses.length && <Field title="电脑地址">
          <select value={custom?'_custom':address} onChange={e=>{
            toggleCustom(e.target.value==='_custom')
            if (e.target.value!=='_custom') setSelected(e.target.value)
          }}>
            {info.addresses.map(a=><option key={a} value={a}>{a}</option>)}
            <option value="_custom">手动输入地址…</option>
          </select>
        </Field>}
        {custom && <Field title="局域网 IP、专网 IP 或 .ts.net、.local 主机名"><input value={manual} onChange={e=>setManual(e.target.value)} required/></Field>}
        <p className="note"><Wifi/>同一 Wi-Fi 可选局域网地址。外出时，两端先接入同一 Tailscale 专网，再选择电脑的专网 IP。</p>
        <Field title="手机权限">
          <select value={write?'write':'read'} onChange={e=>{allow(e.target.value==='write');enable(false)}}>
            <option value="read">只读 · 查看任务、会话与消息</option>
            <option value="write">可操作 · 对话、派单和审批</option>
          </select>
        </Field>
        {write && <label className="warning-check"><input required type="checkbox" checked={caution} onChange={e=>enable(e.target.checked)}/>
          我确认授权这台手机以当前账号执行操作，可能影响真实任务和广告投放。</label>}
        {paused?<p className="danger-text">本机独立空间已停止，请在设置中启动服务。</p>:
          store[site]?.error && <p className="danger-text">当前工作台不可用，请先恢复连接。</p>}
        <Button kind="primary" busy={busy} disabled={!canPair} type="submit">生成一次性二维码</Button>
      </form>
      <div className="panel">
        <div className="row"><h2>已授权手机</h2><span className="count">{info.devices.length}</span><span className="spacer"/><IconButton icon={RefreshCw} title="刷新授权" onClick={load}/></div>
        {info.devices.map(d=><div key={d.id} className="entry device">
          <Smartphone/><div className="flex"><strong>{d.name}</strong>
            <p>{siteName(d.site)} · {d.write?'可操作':'只读'}</p>
            <small>{d.last?'最近在线 '+stamp(d.last):'配对于 '+stamp(d.created)}</small>
          </div>
          <Button kind="outline" onClick={()=>ask(d)}>撤销</Button>
        </div>)}
        {!info.devices.length && <Empty icon={Smartphone} title="尚未配对手机" hint="每台手机可单独授权和撤销。"/>}
      </div>
    </div>
    {grant && <Offer grant={grant} close={cancel}/>}
    {revoke && <Modal title="撤销手机授权" busy={busy} close={()=>ask(null)}>
      <p>「{revoke.name}」将无法继续访问「{siteName(revoke.site)}」。已下发的操作仍可能执行。</p>
      <div className="actions"><Button disabled={busy} onClick={()=>ask(null)}>取消</Button><Button kind="danger" busy={busy} onClick={disconnect}>确认撤销</Button></div>
    </Modal>}
  </div></div>
}

const webPaths = [['/', '完整工作台'],['/hub-settings','系统配置'],['/warehouse','数据仓'],['/bots','Bot'],['/console','任务台'],['/inbox','收件箱'],['/devices','设备中心']]

function Website({site}) {
  const [path,setPath]=useState('/')
  const [error,setError]=useState('')
  return <div>
    <div className="row">
      <select aria-label="选择工作台页面" value={path} onChange={e=>setPath(e.target.value)}>
        {webPaths.map(([url,title])=><option key={url} value={url}>{title}</option>)}
      </select>
      <Button icon={site.local?Monitor:ExternalLink} kind="outline" onClick={()=>{
        setError('')
        call('open',{site:site.id,path}).catch(e=>setError(message(e)))
      }}>{site.local?'应用内打开':'浏览器打开'}</Button>
    </div>
    <Problem>{error}</Problem>
  </div>
}

export function Preferences({updates,sites,local,state,login,accept,enabled,toggle,service,busy,store}) {
  const [confirm,ask] = useState(null)
  const [problem,warn] = useState('')
  const [working,lock] = useState(false)
  async function remove() {
    lock(true)
    warn('')
    try {
      const next=await call('remove',{site:confirm.id})
      accept(next)
    } catch (e) {warn(message(e))}
    finally {lock(false);ask(null)}
  }
  return <div className="scroll"><div className="page preferences">
    <h1>设置</h1>
    <p className="desc">IvyeaOps 桌面端 {state.version} · {state.name}</p>
    <Problem>{problem}</Problem>
    <UpdatePanel updates={updates}/>
    <section className="panel">
      <h2>本机服务</h2>
      <div className="entry">
        <HardDrive/><div className="flex"><strong>本机独立空间</strong>
          <p>{local?.running?'运行中 · '+local.url:local?.installed?'已停止 · 数据保留在本机':'仅 Windows 完整安装包提供'}</p>
        </div>
        {local?.installed && <Button busy={busy} kind="outline" icon={Power} onClick={()=>local.running?ask('stop'):service('start')}>{local.running?'停止服务':'启动服务'}</Button>}
      </div>
      <div className="entry">
        <Bell/><div className="flex"><strong>收件箱提醒</strong><p>客户端运行时轮询新消息。系统通知隐藏正文。</p></div>
        <Button role="switch" aria-checked={enabled} aria-label="收件箱提醒" className="switch" onClick={()=>toggle(!enabled)}><span/></Button>
      </div>
      {enabled && <Button kind="outline" icon={Bell} onClick={async()=>{
        try {
          warn('')
          const res=await call('notify',{title:'IvyeaOps 桌面端',text:'这是一条测试提醒。'})
          if (!res.ok) warn('系统暂未启用通知，请检查通知权限。')
        } catch(e){warn(message(e))}
      }}>发送测试提醒</Button>}
    </section>
    <section className="panel">
      <div className="row"><h2>工作台</h2><span className="spacer"/><Button kind="outline" icon={Plus} onClick={()=>login()}>添加工作台</Button></div>
      {sites.map(s=><div key={s.id} className="entry">
        {s.local?<HardDrive/>:<Globe/>}<div className="flex">
          <strong>{s.name}</strong><p>{s.user} · {s.url}</p>
          {store[s.id]?.error && <small className="danger-text">{store[s.id].error}</small>}
          {!s.local && <div className="row">
            <Button className="inline" onClick={()=>login(s)}>重新登录</Button>
            <Button className="inline danger-text" onClick={()=>ask(s)}>移除</Button>
          </div>}
        </div>
        {(!s.local || local?.running) && <Website site={s}/>}
      </div>)}
      <small className="note"><LockKeyhole/>本机独立空间在应用内打开。已有工作台使用浏览器单独登录，不传递客户端凭据。修改工作台后会清空本次会话的本地草稿。</small>
    </section>
    {confirm && <Modal title={confirm==='stop'?'停止本机服务':'移除工作台'} busy={working} close={()=>ask(null)}>
      <p>{confirm==='stop'?'本机任务可能中断，手机会暂时失去连接。':'将从这台电脑移除「'+confirm.name+'」及其登录凭据，远端数据保持不变。'}</p>
      <div className="actions"><Button disabled={working} onClick={()=>ask(null)}>取消</Button>
        <Button kind="danger" busy={working} onClick={()=>{if(confirm==='stop'){ask(null);service('stop')}else remove()}}>
          {confirm==='stop'?'确认停止':'确认移除'}
        </Button>
      </div>
    </Modal>}
  </div></div>
}
