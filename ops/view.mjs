import { check } from './transport.mjs'

export function list(v) { return Array.isArray(v) ? v : [] }
export function plain(s, limit = 350) {
  if (!['string','number'].includes(typeof s)) return ''
  const cleaned = String(s)
    .replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F\u202A-\u202E\u2066-\u2069]/g, '')
    .replace(/\b(?:Bearer\s+|ivyea_ops_session=|ivnode_)[A-Za-z0-9._~+/=-]+/gi, '（已隐去）')
    .replace(/((?:password|api[_-]?key|token|secret|cookie|authorization)\b["']?\s*[=:]\s*["']?)[^"'\s,;]+/gi, '$1（已隐去）')
    .trim()
  return cleaned.length > limit ? cleaned.slice(0, limit) + '…' : cleaned
}
export function lines(...parts) { return parts.filter(Boolean).join('\n') }
export function show(data, limit = 5000) {
  if (data == null) return ''
  if (typeof data === 'string') return plain(data,limit)
  return plain(JSON.stringify(data, (k, v) => /password|secret|token|api[_-]?key|authorization|cookie|credential|private[_-]?key|签名密钥|密码/i.test(k) ? '（已隐去）' : v, 2), limit)
}
export function date(v) {
  if (!v) return ''
  const time = Number(v)
  const d = Number.isFinite(time) ? new Date(time < 1e11 ? time*1000 : time) : new Date(v)
  return Number.isFinite(d.valueOf()) ? d.toISOString() : ''
}
export function isId(v) {
  return typeof v === 'string' && /^[a-zA-Z0-9_-]{1,120}$/.test(v)
}
export function validateId(v) {
  check(isId(v), '无效的记录编号', 400)
  return v
}
export function validateText(v, n) {
  check(typeof v === 'string' && v.trim() && v.length <= n, '请填写有效内容，最多 ' + n + ' 个字符', 400)
  return v.trim()
}
const taskState = {
  running:'running', dispatched:'running', planning:'running', reporting:'running', executing:'running',
  waiting_confirm:'waiting', awaiting_human:'waiting', suspended:'waiting', needs_you:'waiting',
  paused:'waiting', draft:'waiting', done:'done', executed:'done', reconciled:'done',
  queued:'queued', desktop_pending:'queued', failed:'failed', expired:'failed', uncertain:'failed',
  cancelled:'cancelled', rejected:'cancelled'
}
function summary(source, type, row) {
  return {
    id:type + ':' + row.id,
    title:plain(row.title) || source + ' ' + row.id,
    status:Object.hasOwn(taskState,row.status) ? taskState[row.status] : 'other',
    source, time:date(row.updated_at || row.created_at), summary:plain(row.error),
  }
}

const types = ['desk.ping','desk.inspect','desk.goal']
const apps = ['lingxing','seller_central','ads_console','ziniao']
export function nodeView(node, catalog) {
  return {
    id:node.id, name:plain(node.name) || node.id, online:node.online === true,
    locked:node.locked !== false,
    apps:apps.filter(k => list(node.apps).includes(k) && list(catalog?.apps).some(a => a.key === k)),
    types:types.filter(k => list(node.types).includes(k) && list(catalog?.types).some(t => t.key === k)),
    detail:[plain(node.platform), plain(node.version), node.locked && '已锁屏'].filter(Boolean).join(' · '),
  }
}
export function deskView(row, node) {
  const task = summary('电脑任务', 'desk', row)
  task.summary ||= [plain(node?.name), plain(row.params?.goal || row.params?.app || row.type)].filter(Boolean).join(' · ')
  return task
}
export function botView(row) {
  const task = summary('Bot 工作单', 'bot', row)
  const p = row.progress
  const progress = p && Number.isInteger(p.total) ? (p.done || 0) + ' / ' + p.total + ' 项完成' : ''
  task.summary ||= [progress, plain(row.now || row.goal)].filter(Boolean).join(' · ')
  return task
}
export function agentView(row) {
  return { id:'agent:' + row.request_id, title:plain(row.title) || '请核对智能体操作',
    status:'waiting', source:'智能体', time:date(row.requested_at), summary:plain(row.op_type) }
}
export function adView(row) {
  const result = summary('广告工单','ad',row)
  const intent = row.intent || {}
  result.title = [plain(intent.op_label || intent.op_type), plain(intent.target_name || intent.keyword_text)].filter(Boolean).join(' · ') || result.title
  result.summary ||= plain(intent.rationale)
  return result
}

function inboxTask(msg, desk) {
  const [prefix, id] = msg.id.split(':')
  if (!isId(id)) return
  if (msg.kind === 'approval' && prefix === 'approval') return 'agent:' + id
  if (msg.kind === 'bot' && prefix === 'bot') return 'bot:' + id
  if (msg.kind === 'ticket' && ['ticket','ad-result'].includes(prefix)) return 'ad:' + id
  if (msg.kind === 'desk_confirm') {
    if (prefix === 'desk-status') return 'desk:' + id
    const task = prefix === 'desk' && list(desk?.confirms).find(c => c.id === id)?.task_id
    if (isId(task)) return 'desk:' + task
  }
}
function metricsFrom(bi, watch, warnings) {
  const result = []
  if (bi?.source_warning) warnings.push(plain(bi.source_warning))
  if (bi?.quality === 'complete' && bi.start && bi.end && bi.days === bi.complete_days) {
    const hint = 'API 仓 · ' + plain(bi.start) + ' 至 ' + plain(bi.end)
    const add = (label, key, money) => {
      const value = bi.totals?.[key]
      if (!Number.isFinite(value) || (money && !bi.currency)) return
      const amount = value.toLocaleString('zh-CN',{ maximumFractionDigits: money ? 2 : 0 })
      result.push({ label, value:amount + (money ? ' ' + plain(bi.currency,12) : ''), hint })
    }
    add('销售额','amount',true)
    add('销量','volume')
    add('广告花费','spend',true)
    add('退货量','return_count')
  } else if (bi && bi.quality !== 'missing') {
    warnings.push('API 仓经营数据未齐，本期合计暂不展示')
  }
  if (!result.length && Array.isArray(watch)) {
    const known = watch.filter(w => w.ts && Object.keys(w.metrics || {}).length)
    result.push({ label:'追踪商品', value:String(watch.length), hint:'Sorftime · 本地追踪列表' },
      { label:'已有快照', value:String(known.length), hint:'已存价格、排名等指标的商品' })
  }
  return result
}

export function present({ desk, inbox, sessions, missions, pending, bi, watch }, warnings) {
  if (sessions?.agent_available === false) warnings.push('IvyeaAgent 未连接，部分会话暂时不可用')
  if (Object.keys(inbox?.errors || {}).length > 0) warnings.push('收件箱部分来源未能刷新')
  if (sessions?.has_more) warnings.push('当前显示最近 200 条会话，更早记录请在完整工作台查看')
  const nodes = list(desk?.nodes).filter(n => isId(n?.id)).map(n => nodeView(n, desk.catalog))
  const tasks = [
    ...list(pending?.approvals).filter(p => isId(p?.request_id)).map(agentView),
    ...list(desk?.tasks).filter(t => isId(t?.id)).map(t => deskView(t, nodes.find(n => n.id === t.node_id))),
    ...list(missions?.items).filter(m => isId(m?.id)).map(botView),
  ]
  const messages = list(inbox?.items).filter(m => typeof m?.id === 'string').map(m => {
    const taskId = inboxTask(m,desk)
    if (taskId?.startsWith('ad:')) tasks.push({
      id:taskId, title:plain(m.title), source:'广告工单', summary:plain(m.body),
      status:m.id.startsWith('ticket:') ? 'waiting' : m.id.endsWith(':executed') ? 'done' : 'failed',
      time:date(m.ts),
    })
    if (taskId?.startsWith('bot:') && m.id.includes(':ask:')) {
      const task = tasks.find(t => t.id === taskId)
      if (task?.status === 'running') task.status = 'waiting'
    }
    return { id:m.id, title:plain(m.title) || '工作台消息', text:plain(m.body,1800),
      time:date(m.ts), read:m.read === true, sticky:m.sticky === true, ...(taskId ? {taskId} : {}) }
  })
  const threads = list(sessions?.sessions).filter(t => isId(t?.id)).map(t => ({
    id:t.id, title:plain(t.title || t.preview,120) || '未命名会话',
    time:date(t.updated), summary:plain(t.preview), running:t.running === true,
  }))
  tasks.sort((a,b) => Number(b.status === 'waiting')-Number(a.status === 'waiting') || b.time.localeCompare(a.time))
  return { tasks, threads, messages, nodes, metrics:metricsFrom(bi,watch,warnings), warnings }
}
