import React, { useState } from 'react'
import {
  ArrowRight, ChevronLeft, Eye, EyeOff, Globe, HardDrive, Laptop,
  LockKeyhole, Server, ShieldCheck,
} from 'lucide-react'
import { Brand, Button, Field, IconButton, Problem, call, message } from './shared'
import logo from './ivy.png'
import { UpdateBanner } from './Updates'

function WorkbenchArt() {
  return <svg className="workbench-art" viewBox="0 0 432 294" aria-hidden="true">
    <defs>
      <linearGradient id="back" x1="0" x2="0.95" y1="0" y2="1">
        <stop stopColor="#eef6de"/><stop stopColor="#b8d9c0" offset="1"/>
      </linearGradient>
      <linearGradient id="glass" x2="0.5" y2="1">
        <stop stopColor="#f7fbef"/><stop offset="1" stopColor="#eef6ea"/>
      </linearGradient>
      <linearGradient id="area" x2="0" y2="1">
        <stop stopColor="#bddc99"/><stop offset="1" stopColor="#e3efdb" stopOpacity=".1"/>
      </linearGradient>
      <pattern id="dots" width="13" height="13" patternUnits="userSpaceOnUse">
        <circle cx="3" cy="3" r=".8" fill="#749675" opacity=".6"/>
      </pattern>
      <filter id="card-shadow" x="-30%" y="-35%" width="180%" height="200%">
        <feDropShadow dx="0" dy="10" stdDeviation="9" floodColor="#1e4c37" floodOpacity=".13"/>
      </filter>
    </defs>
    <ellipse cx="210" cy="154" rx="169" ry="123" fill="url(#back)" opacity=".68" transform="rotate(-15,210,154)"/>
    <rect width="420" height="272" x="6" y="10" rx="120" fill="url(#dots)"/>
    <g filter="url(#card-shadow)">
      <rect x="48" y="39" width="308" height="197" rx="14" fill="#fff" stroke="#a3b99b"/>
      <path d="M62 39h61v197H62q-14 0-14-14V53q0-14 14-14" fill="url(#glass)"/>
      <g fill="#a7bb9a">{[65,76,87].map(x=><circle key={x} cx={x} cy="53" r="3"/>)}</g>
      <rect x="58" y="75" width="55" height="15" rx="4" fill="#d9e8c9"/>
      {[82,102,122,142,209].map(y=><g key={y} fill={y===82?'#507450':'#b0c1ab'}>
        <rect x="63" y={y-3} width="6" height="6" rx="2"/>
        <rect x="74" y={y-2} width={y===142?22:31} height="4" rx="2"/>
      </g>)}
      <rect x="139" y="58" width="65" height="7" rx="3" fill="#405c44"/>
      <rect x="138" y="82" width="200" height="73" rx="8" stroke="#e9eee4" fill="#fcfdfb"/>
      {[100,118,136].map(y=><path key={y} d={'M149 '+y+'h178'} stroke="#e9eee4" strokeDasharray="4 4"/>)}
      <path d="M150 133l25-14 23 6 22-16 25 8 20-13 20 4 23-15 18 3v50H150z" fill="url(#area)"/>
      <path d="M150 133l25-14 23 6 22-16 25 8 20-13 20 4 23-15 18 3" fill="none" stroke="#629453" strokeWidth="2.3" strokeLinejoin="round"/>
      {[174,192,210].map(y=><g key={y}>
        <circle cx="145" cy={y} r="5" fill={y===174?'#d49c50':'#81b193'}/>
        <rect x="158" y={y-2.5} width={y===174?78:y===192?50:63} height="5" rx="2" fill="#cad9ca"/>
      </g>)}
    </g>
    <g filter="url(#card-shadow)">
      <rect x="282" y="110" width="95" height="160" rx="16" fill="#284a37"/>
      <rect x="286" y="114" width="87" height="152" rx="12" fill="#fbfcf9"/>
      <path d="M321 120h17" stroke="#284a37" strokeWidth="4" strokeLinecap="round"/>
      <image href={logo} x="292" y="131" width="22" height="22"/>
      <rect x="317" y="138" width="36" height="6" rx="3" fill="#365d40"/>
      {[170,197].map(y=><g key={y}>
        <circle cx="303" cy={y} r="7" fill="#dcebd3"/>
        <path d={'M300 '+y+'l2 2 4-5'} stroke="#487945" strokeWidth="1.5" fill="none"/>
        <rect x="316" y={y-6} width="40" height="5" rx="2" fill="#8fa88e"/>
        <rect x="316" y={y+3} width="27" height="4" rx="2" fill="#dee6da"/>
      </g>)}
      <rect x="296" y="223" width="67" height="19" rx="6" fill="#477b4e"/>
      <path d="M324 233l4 4 8-9" stroke="white" strokeWidth="2" fill="none"/>
      <path d="M320 260h19" stroke="#b4c4b1" strokeWidth="3" strokeLinecap="round"/>
    </g>
  </svg>
}

export function Login({ existing, onSuccess, back, lock, wasConnected = false }) {
  const [remote, setRemote] = useState(existing ? !existing.url?.startsWith('http://') : wasConnected)
  const [url, setUrl] = useState(existing?.url || '')
  const [name, setName] = useState(existing?.name || '')
  const [user, setUser] = useState(existing?.user || '')
  const [password, setPassword] = useState('')
  const [visible, setVisible] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function submit(e) {
    e.preventDefault()
    if (busy) return
    setBusy(true)
    lock?.(true)
    setError('')
    try {
      let endpoint=url.trim() || 'http://127.0.0.1:8001'
      if (!endpoint.includes('://')) endpoint=(remote?'https://':'http://')+endpoint
      const host=new URL(endpoint).hostname
      if (!remote && !['127.0.0.1','localhost','[::1]'].includes(host)) throw new Error('请切换到远程工作台，再输入 HTTPS 地址。')
      if (remote && new URL(endpoint).protocol!=='https:') throw new Error('远程工作台需要 HTTPS 地址。')
      const next = await call('connect', {
        name: name.trim(), url: endpoint,
        user: user.trim(), password, ...(existing ? { site: existing.id } : {}),
      })
      setPassword('')
      onSuccess(next)
    } catch (err) {
      setError(err instanceof TypeError?'工作台地址格式不正确。':message(err))
    } finally {
      setBusy(false)
      lock?.(false)
    }
  }
  function select(isRemote) {
    if (isRemote === remote) return
    setRemote(isRemote)
    setPassword('')
    setUrl('')
    setVisible(false)
    setError('')
  }
  return <form className="stack signin" onSubmit={submit}>
    {back && <Button className="back" icon={ChevronLeft} disabled={busy} onClick={back}>返回</Button>}
    {!existing && <div className="segmented">
      <Button icon={Laptop} aria-pressed={!remote} disabled={busy} onClick={()=>select(false)}>本机服务</Button>
      <Button icon={Globe} aria-pressed={remote} disabled={busy} onClick={()=>select(true)}>远程工作台</Button>
    </div>}
    <Field title="工作台地址" hint={remote ? '使用受信任的 HTTPS 地址，也可填写证书匹配的 IP 和端口。' : '默认连接本机的 8001 端口。'}>
      <input required={remote} disabled={!!existing || busy} autoComplete="off" value={url}
        placeholder={remote ? 'https://ops.example.com' : 'http://127.0.0.1:8001'}
        type="text" inputMode="url" onChange={e=>{setUrl(e.target.value);setPassword('')}}/>
    </Field>
    <Field title="工作台名称">
      <input autoComplete="off" maxLength={32} placeholder="可选，例如办公室" value={name} disabled={busy} onChange={e=>setName(e.target.value)}/>
    </Field>
    <Field title="账号">
      <input autoComplete="off" required disabled={busy} value={user} placeholder="IvyeaOps 账号" onChange={e=>setUser(e.target.value)}/>
    </Field>
    <Field title="密码">
      <div className="with-icon"><input autoComplete="off" required disabled={busy} value={password}
        type={visible?'text':'password'} placeholder="输入登录密码" onChange={e=>setPassword(e.target.value)}/>
      <IconButton icon={visible?EyeOff:Eye} title={visible?'隐藏密码':'显示密码'} onClick={()=>setVisible(!visible)}/></div>
    </Field>
    <Problem>{error}</Problem>
    <Button className="tall" busy={busy} disabled={!user.trim() || !password || (remote && !url.trim())} type="submit" kind="primary">
      {busy ? '正在连接' : existing ? '重新登录' : '登录工作台'}<ArrowRight/>
    </Button>
    <p className="note"><ShieldCheck/>连接已有工作台后，发送消息、审批等操作会写入该工作台。</p>
  </form>
}

export function Welcome({ updates, local, busy, start, onSuccess, error, retry }) {
  const [login, setLogin] = useState(false)
  const canStart = local?.installed || local?.running
  return <section className="onboarding">
    <div className="welcome">
      <div className="welcome-intro">
        <Brand/>
        <WorkbenchArt/>
        <div>
          <h2>让每项工作都有下文</h2>
          <p>在电脑上跟进任务、查看报告。手机扫码配对，出门也能继续会话和处理审批。</p>
        </div>
      </div>
      <div className="welcome-main">
        <div className="welcome-content">
          <Brand/>
          <h1>{login ? '登录已有工作台' : '欢迎使用 IvyeaOps'}</h1>
          <UpdateBanner updates={updates}/>
          {login ? <Login onSuccess={onSuccess} back={()=>setLogin(false)}/> : <>
            <p className="intro-copy">从这台电脑开始，或接入已有的工作台。</p>
            <div className="start-card">
              <div className="row start-label"><span className="glyph"><HardDrive/></span>
                <div><strong>本机工作台</strong><p>{canStart?'Windows 独立空间':'本机服务'}</p></div>
              </div>
              {canStart && <><p className="muted">独立保存账号和数据，不会导入已有工作台的资料。</p>
                <Button busy={busy} kind="primary" className="tall" onClick={start}>
                  {busy?'正在准备本机工作台…':local.running?'进入本机工作台':'启动本机工作台'}{!busy && <ArrowRight/>}
                </Button></>}
              {!canStart && <p>{local?'独立空间随 Windows 完整包提供。可连接已启动的 IvyeaOps。':'正在检查本机服务…'}</p>}
            </div>
            <Problem retry={!busy && retry}>{error}</Problem>
            <Button kind={canStart?'outline':'primary'} className="tall" icon={Server} disabled={busy} onClick={()=>setLogin(true)}>连接已有工作台</Button>
            <p className="note center"><LockKeyhole/>登录凭据由系统密钥保护</p>
          </>}
          {updates && <Button kind="inline" className="version-link" onClick={()=>updates.view('settings')}>版本与更新</Button>}
        </div>
      </div>
    </div>
  </section>
}
