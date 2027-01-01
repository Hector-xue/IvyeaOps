import React, { useEffect, useState } from 'react'
import { ArrowUpCircle, Clock, Download, ExternalLink, Github, RefreshCw, ShieldCheck } from 'lucide-react'
import { Button, Modal, Problem, call, message, stamp } from './shared'

export function useUpdates() {
  const [status, setStatus] = useState(null)
  const [dialog, show] = useState('')
  const [action, setAction] = useState('')
  const [error, warn] = useState('')
  const [downloaded, mark] = useState('')
  useEffect(()=>{
    if (!window.ivy?.onUpdate) return
    let fresh = false
    const stop = window.ivy.onUpdate(next=>{ fresh=true; setStatus(next) })
    call('updateState').then(next=>{ if (!fresh) setStatus(next) })
      .catch(()=>{if (!fresh) warn('无法读取版本设置，请重新启动客户端。')})
    return ()=>{ fresh=true; stop?.() }
  },[])
  function view(name='') { show(name); warn('') }
  async function run(method, body={}) {
    if (action) return
    setAction(method)
    warn('')
    mark('')
    try {
      const next = await call(method,body)
      setStatus(next)
      if (method==='laterUpdate' || method==='downloadUpdate') {
        show('')
        if (method==='downloadUpdate') mark(body.version)
      }
    } catch (err) { warn(message(err)) }
    finally { setAction('') }
  }
  if (!status && !error) return null
  const release = status?.release
  return {status,release,dialog,action,error,downloaded,view,run,
    busy:!!action || !!status?.checking,
    review:()=>view(release?.version),
    later:()=>run('laterUpdate',{version:release.version})}
}

export function UpdateBanner({updates:u}) {
  if (!u?.status?.auto || !u.release || u.status.deferred || u.status.error || u.dialog) return null
  return <div role="status" className="update-banner row">
    <ArrowUpCircle/><strong>发现新版本 {u.release.version}</strong><div className="spacer"/>
    <Button kind="inline" disabled={u.busy} onClick={u.review}>查看更新</Button>
    <Button disabled={u.busy} onClick={u.later}>稍后提醒</Button>
    {u.error && <span className="danger-text">{u.error}</span>}
  </div>
}

export function UpdatePanel({updates:u}) {
  if (!u) return null
  const {status,release,run,busy} = u
  if (!status) return <Problem>{u.error}</Problem>
  const checking = status.checking || u.action==='checkUpdate'
  const result = checking ? '正在检查…' : status.error ? '检查未完成'
    : release ? '可更新至 '+release.version : status.checked ? '未发现新版' : '尚未检查'
  return <section className="panel update-panel">
    <div className="row">
      <h2>客户端更新</h2><span className="spacer"/>
      <Button kind="outline" icon={RefreshCw} busy={checking} disabled={busy} onClick={()=>run('checkUpdate')}>检查更新</Button>
      {release && !status.error && <Button kind="primary" icon={Download} disabled={busy} onClick={u.review}>下载新版</Button>}
    </div>
    <div className="entry"><Github/>
      <div className="flex"><strong role="status">{result}</strong>
        <p>GitHub · Hector-xue/IvyeaOps{status.checked ? ' · 上次检查 '+stamp(status.checked) : ''}</p>
        {u.downloaded===release?.version && <p>已在系统浏览器打开下载。请退出托盘中的客户端后再安装。</p>}
      </div>
    </div>
    <Problem>{u.error || status.error}</Problem>
    <div className="entry"><Clock/><div className="flex">
      <strong>自动检查更新</strong><p>启动及运行时每 12 小时检查一次。仅提醒，下载前会请你确认。</p>
    </div>
      <Button role="switch" aria-checked={status.auto} aria-label="自动检查更新" className="switch"
        disabled={!!u.action} onClick={()=>run('autoUpdate',{enabled:!status.auto})}><span/></Button>
    </div>
  </section>
}

export function UpdateDialog({updates:u, current}) {
  if (!u?.dialog) return null
  const close = ()=>u.view()
  const {release,dialog,busy,run} = u
  if (dialog==='settings') return <Modal title={'IvyeaOps 桌面端 '+current} close={close} className="update-dialog">
    <UpdatePanel updates={u}/>
  </Modal>
  // Do not substitute a newer, different binary while confirmation is open.
  if (dialog!==release?.version || u.status.error) return <Modal title="版本信息已更新" close={close}>
    <p>请关闭后重新检查版本。</p></Modal>
  return <Modal title={'更新至 '+dialog} close={close} className="update-dialog" busy={!!u.action}>
    <p>当前版本 {current}。将用系统浏览器下载 Windows x64 安装包。请确认任务已完成，从托盘退出后再覆盖安装。</p>
    <div className="update-source">
      <div className="row"><Github/><strong>GitHub · Hector-xue/IvyeaOps</strong></div>
      <p>client-v{dialog} / IvyeaOps-Client-Windows-x64.exe</p>
      <div className="row"><ShieldCheck/><strong>安装包 SHA-256</strong></div>
      <code>{release.digest.slice(7)}</code>
      <small>请核对下载文件的摘要。若不一致，请勿安装。</small>
    </div>
    <Problem>{u.error}</Problem>
    <div className="actions">
      <Button disabled={busy} onClick={u.later} title="24 小时后再提醒">稍后提醒</Button>
      <Button kind="primary" icon={ExternalLink} busy={u.action==='downloadUpdate'} disabled={busy}
        onClick={()=>run('downloadUpdate',{version:dialog})}>打开浏览器下载</Button>
    </div>
  </Modal>
}