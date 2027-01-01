import React, { useEffect, useId, useRef } from 'react'
import { AlertCircle, ArrowRight, Loader2, X } from 'lucide-react'
import logo from './ivy.png'

export function Brand() {
  return <div className="brand"><img src={logo} alt="" draggable="false"/>IvyeaOps<span>桌面端</span></div>
}

export function Button({ icon: Icon, busy, kind = 'quiet', className = '', children, disabled, ...props }) {
  return <button type="button" className={['btn', kind, className].join(' ')} aria-busy={busy || undefined}
      disabled={disabled || busy} {...props}>
    {busy ? <Loader2 className="spin" /> : Icon && <Icon />}
    {children}
  </button>
}

export function IconButton({ title, ...props }) {
  return <Button kind="icon" aria-label={title} title={title} {...props}/>
}

export function Problem({ children, retry }) {
  return children ? <div role="alert" className="problem">
    <AlertCircle/><span>{children}</span>
    {retry && <Button onClick={retry}>重试</Button>}
  </div> : null
}

export function Empty({ icon: Icon, title, hint, action, onAction }) {
  return <div className="empty">
    {Icon && <div className="empty-icon"><Icon/></div>}
    <strong>{title}</strong>{hint && <p>{hint}</p>}
    {action && <Button kind="outline" onClick={onAction}>{action}<ArrowRight/></Button>}
  </div>
}

export function Field({ title, hint, children }) {
  return <label className="field"><span>{title}</span>{children}{hint && <small>{hint}</small>}</label>
}

export function Modal({ title, close, busy, children, className = '' }) {
  const ref = useRef(null)
  const id = useId()
  useEffect(() => {
    const dlg = ref.current
    dlg.showModal()
    dlg.querySelector('[data-focus]')?.focus()
    return () => dlg.close()
  }, [])
  return <dialog ref={ref} aria-labelledby={id} className={className}
    onCancel={e => { e.preventDefault(); if (!busy) close() }}
    onClick={e => { if (e.target === ref.current && !busy) close() }}>
    <div className="dialog-inner">
      <header className="row"><h2 id={id}>{title}</h2><IconButton icon={X} title="关闭" onClick={close} disabled={busy}/></header>
      {children}
    </div>
  </dialog>
}

export function stamp(value) {
  if (!value) return ''
  const date = new Date(typeof value === 'number' && value < 1e11 ? value * 1000 : value)
  if (Number.isNaN(date.valueOf())) return ''
  const today = new Date().toDateString() === date.toDateString()
  return date.toLocaleString('zh-CN', {
    ...(today ? {} : { month: 'numeric', day: 'numeric' }),
    hour: '2-digit', minute: '2-digit', hour12: false,
  })
}

export function timeLeft(expires, now = Date.now()) {
  const seconds = Math.max(0, Math.ceil((new Date(expires).valueOf() - now) / 1000))
  return Math.floor(seconds / 60) + ':' + String(seconds % 60).padStart(2, '0')
}

export function message(error) {
  return String(error?.message || error || '暂时无法完成这项操作').replace(/^Error invoking remote method [^:]+: (Error: )?/, '').slice(0, 320)
}

export function call(method, args = {}) {
  if (!window.ivy?.call) return Promise.reject(new Error('无法连接桌面服务，请重新启动 IvyeaOps 桌面端'))
  return window.ivy.call(method, args)
}
