import { createHash, randomUUID } from 'node:crypto'
import { check } from './transport.mjs'
import { nodeView, deskView, botView, adView, agentView, isId, validateId, validateText, plain, show, lines, list, date } from './view.mjs'

export const pendingUrl = '/ivyea-agent/console/approvals/pending'
const deskUrl = '/desk', botUrl = '/bots/missions/', adUrl = '/cockpit/ads/adjust/'
const changed = '原步骤已变化或过期，请刷新详情再核对'
function same(ok) { check(ok, changed, 409) }
function identity(item, id) { check(item?.id === id, '工作台返回的任务与所选任务不符', 409) }
function step(title, detail, snapshot, action, { deadline = 0, blocked = '' } = {}) {
  const signature = createHash('sha256').update(JSON.stringify([title, detail, snapshot, blocked])).digest('hex')
  return { title, detail:lines(detail, blocked), signature, action, deadline, blocked }
}

// Keep display and approval eligibility together. A complete long input is
// reviewable. Withheld or shortened evidence must never authorize a write.
function review() {
  let issue = ''
  function text(value) {
    if (value == null) return ''
    // The desk service returns up to forty readback fields of 5,000 characters.
    const displayed = show(value, 256_000)
    if (/（已隐去）|\[redacted\]|<redacted>|\*{3,}/i.test(displayed)) {
      issue = '部分操作参数含敏感信息，已隐去'
      return '（已隐去）'
    }
    if (/(?:…|\.{3})\s*(?:"\s*[,}\]]|$)/u.test(displayed)) issue ||= '操作详情已截断，内容不完整'
    return displayed
  }
  function parameters(raw) {
    // bots/interact.py sends JSON as text. Parse for secret detection, keep
    // the original text for display so large numeric identifiers stay exact.
    if (typeof raw === 'string') {
      if (raw.trimEnd().endsWith('…')) return text('操作参数已截断…')
      let parsed
      try { parsed = JSON.parse(raw) } catch { return text(raw) }
      const checked = text(parsed)
      if (!checked || typeof parsed === 'object' && !Object.keys(parsed).length) return ''
      if (issue) return checked
    } else if (raw && typeof raw === 'object' && !Object.keys(raw).length) return ''
    return text(raw)
  }
  function field(label, value) {
    const visible = text(value)
    return visible && label + '　' + visible
  }
  function warning(missing = '', where = '原工作台') {
    const reason = issue || missing
    return reason ? reason + '。请到' + where + '核对完整操作，此处仅可拒绝。' : ''
  }
  return {text, field, parameters, warning}
}

async function deskTask(api, id) {
  const [desk, row] = await Promise.all([api(deskUrl), api('/desk/tasks/' + id)])
  identity(row, id)
  const node = list(desk.nodes).find(n => n.id === row.node_id)
  const task = deskView(row, node)
  const steps = list(row.steps).map(s => [plain(s.summary || s.line || s.action), plain(s.note)].filter(Boolean).join(' · '))
  task.detail = lines('执行电脑　' + (plain(node?.name) || '已断开') + ' · ' + plain(row.node_id),
    plain(row.params?.goal,2000), ...steps.slice(-60), plain(row.error), show(row.result,12000))
  const pending = []
  if (row.status === 'waiting_confirm') {
    const latest = list(row.confirm_history).at(-1)
    const current = list(desk.tasks).find(t => t.id === id)
    const c = list(desk.confirms).find(c => c.id === latest?.id && c.task_id === id)
    if (latest?.decision === null && isId(c?.id) && c.deadline > Date.now()/1000 &&
        current?.node_id === row.node_id && current?.status === row.status && row.node_id) {
      const {field, warning} = review()
      const detail = lines('执行电脑　' + plain(node?.name || row.node_id) + ' · ' + plain(row.node_id),
        field('应用',row.params?.app), field('任务目标',row.params?.goal),
        field('摘要',c.summary), field('步骤',c.line), field('操作',c.action),
        field('对象',c.target), field('操作值',c.value), field('窗口',c.window),
        field('风险',c.risk), field('说明',c.note), field('回读',c.readback))
      const blocked = warning(!node?.online || node.locked !== false ? '原电脑已离线或锁屏' :
        c.shot ? '此操作包含需要核对的窗口截图' :
        !plain(c.summary) && !(plain(c.action) && plain(c.target)) ? '缺少操作详情' : '')
      pending.push(step(plain(c.summary || c.action) || '核对本次电脑操作', detail,
        [c, latest, row.node_id, node?.name, row.type, row.params],
        approve => ({ url:'/desk/confirms/' + c.id, body:{approve} }),
        { deadline:c.deadline*1000, blocked }))
    } else {
      task.detail = lines(task.detail, '当前确认步骤已结束或状态变化，等待电脑同步。')
    }
  }
  return { task, pending }
}
async function botTask(api, id) {
  const row = await api(botUrl + id)
  identity(row, id)
  const task = botView(row)
  const pending = []
  const cards = list(row.cards).map((card, idx) => {
    const live = isId(card.id) && row.live?.[card.id]
    for (const ask of list(live?.asks)) {
      if (!isId(ask?.id) || !isId(card.id)) continue
      const {text, field, parameters, warning} = review()
      const title = text(ask.title)
      const content = parameters(ask.input)
      const detail = lines(plain(card.title), field('工具',ask.tool), content)
      const blocked = warning(!title || !content ? '缺少工具操作参数' : '')
      pending.push(step(title || '核对 Bot 操作',
        detail, [id,card.id,card.assignee,ask],
        approve => ({ url:botUrl + id + '/cards/' + card.id + '/permission',
          body:{ id:ask.id, decision:approve ? 'approve' : 'deny' } }), { blocked }))
    }
    return lines((idx+1) + '. ' + plain(card.title) + (card.assignee ? ' · ' + plain(card.assignee) : ''),
      plain(card.needs?.text || live?.step || card.summary || card.last_step || card.goal, 1100))
  })
  if (pending.length) task.status = 'waiting'
  task.detail = lines(plain(row.goal,3000), plain(row.error), plain(row.needs?.text),
    ...cards, plain(row.report?.text,16000),
    task.status === 'waiting' && !pending.length && '此工作单需要补充说明或调整计划，请在工作台内继续。')
  return { task, pending }
}
async function agentTask(api, id) {
  const data = await api(pendingUrl)
  const row = list(data.approvals).find(a => a.request_id === id)
  same(row && isId(row.session_id))
  const task = agentView(row)
  const {text, parameters, warning} = review()
  const title = text(row.title)
  const op = text(row.op_type)
  const args = parameters(row.input ?? row.preview)
  task.detail = lines('会话　' + row.session_id, op, title, args && '操作参数　' + args)
  // The pending ledger in v1.14.8 can omit the live SSE preview entirely.
  // A tool name or a summary of a write is not the command or file contents.
  const external = id.startsWith('ext-')
  const needsArgs = external || row.destructive ||
    /write|edit|patch|bash|shell|exec|command|delete|remove|overwrite|append/i.test(op)
  const missing = !title || !op || (!args && (needsArgs || title.toLowerCase() === op.toLowerCase()))
  // console_sessions.record_approval_request stores title[:300] without a marker.
  // Only rely on this title as sole evidence if we can tell it was not clipped.
  const capped = !args && typeof row.title === 'string' && Array.from(row.title).length === 300
  const blocked = warning(capped ? '上游标题可能已截断' :
    missing ? '未提供完整操作详情或工具参数' : '', '原会话')
  return { task, pending:[step(task.title, lines(task.detail, '仅授权这一次操作，不会授权整个会话。'), row,
    approve => ({ url:'/ivyea-agent/chat/permission',
      body:{ request_id:id, session_id:row.session_id, choice:approve ? 'approve' : 'deny' } }), { blocked })] }
}
const adFields = { daily_budget:'日预算', bid:'竞价', defaultBid:'默认竞价', state:'状态' }
async function adTask(api, id) {
  const ticket = await api(adUrl + id)
  identity(ticket, id)
  const task = adView(ticket)
  const x = ticket.intent || {}
  const change = Object.entries(x.change || {})
  const add = ['add_keyword','negate_keyword'].includes(x.op_type)
  const edit = ['campaign_budget','keyword_bid','target_bid','adgroup_bid'].includes(x.op_type)
  const {text, field, warning} = review()
  const complete = !!plain(x.sid) && (add ? plain(x.campaign_id) && plain(x.keyword_text) && plain(x.match_type) &&
    (x.op_type !== 'add_keyword' || plain(x.ad_group_id)) :
    edit && plain(x.target_id) && change.length && change.every(([k,v]) => Object.hasOwn(adFields,k) && plain(v)))
  const detail = lines(
    field('店铺',x.sid), field('店铺名',x.desktop?.shop), field('站点',x.desktop?.site),
    field('操作',x.op_label || x.op_type), field('名称',x.target_name),
    field('对象编号',x.target_id), field('活动编号',x.campaign_id), field('广告组',x.ad_group_id),
    field('关键词',x.keyword_text), field('匹配方式',x.match_type), field('竞价',x.bid),
    ...change.map(([k,v]) => (Object.hasOwn(adFields,k) ? adFields[k] : text(k)) + '　' +
      text(x.before?.[k] ?? (k === 'defaultBid' ? x.before?.default_bid : null) ?? '待核实') + ' → ' + text(v)),
    field('执行通道',x.delivery?.channel || '以工作台为准'), field('执行电脑',x.desktop?.node_id),
    field('执行目标',x.delivery?.target), field('调整原因',x.rationale), plain(ticket.error))
  task.detail = lines(detail, '工单　' + id)
  const pending = []
  if (ticket.status === 'awaiting_human') {
    pending.push(step('广告工单 · ' + id, lines(detail, '批准会启动真实广告调整，可能影响投放与费用。'),
      ticket, approve => ({ url:adUrl + id + (approve ? '/confirm' : '/reject'), body:{}, ticket:id }),
      { blocked:warning(complete ? '' : '调整字段不完整') }))
  }
  return { task, pending }
}
const sources = { desk:deskTask, bot:botTask, agent:agentTask, ad:adTask }
async function inspect(api, id) {
  check(typeof id === 'string' && /^(desk|bot|agent|ad):[\w-]{1,120}$/.test(id), '无效任务编号',400)
  const [source, key] = id.split(':')
  return sources[source](api,key)
}

// Review handles are random, local to this login, bound to the actual payload,
// short-lived and consumed before the final read. They never include an API route.
export class Reviews {
  #seen = new Map()
  #busy = new Set()
  async open(api, id, device) {
    const {task, pending} = await inspect(api,id)
    const now = Date.now()
    for (const [token, item] of this.#seen) if (item.until <= now) this.#seen.delete(token)
    task.approvals = pending.map(s => {
      const until = Math.min(now + 300_000, s.deadline || Infinity)
      const token = randomUUID()
      this.#seen.set(token, { id, until, device, signature:s.signature })
      return { id:token, title:s.title, detail:s.detail, expires:date(until), canApprove:!s.blocked }
    })
    while (this.#seen.size > 500) this.#seen.delete(this.#seen.keys().next().value)
    return task
  }
  async decide(api, {id, approvalId, decision}, device) {
    const saved = this.#seen.get(approvalId)
    same(saved && saved.id === id && saved.device === device && saved.until > Date.now())
    check(['approve','reject'].includes(decision), '请选择批准或拒绝',400)
    const approve = decision === 'approve'
    const {signature} = saved
    same(!this.#busy.has(signature))
    this.#busy.add(signature)
    for (const [token, item] of this.#seen) if (item.signature === signature) this.#seen.delete(token)
    try {
      const {pending} = await inspect(api,id)
      const current = pending.find(s => s.signature === signature)
      same(current && Date.now() < saved.until)
      check(!approve || !current.blocked,current.blocked,409)
      const {url, body, ticket} = current.action(approve)
      const receipt = await api(url,body)
      if (ticket) {
        check(receipt.id === ticket && (approve ? ['executed','desktop_pending'].includes(receipt.status) : receipt.status === 'rejected'),
          '广告调整回执不明，请先在平台核实，勿重发', 409)
        return { ok:true, status:receipt.status }
      }
      check(receipt.ok === true && (!receipt.decision || receipt.decision === decision),
        '未收到匹配回执，请先在工作台核实，勿重发',409)
      return {ok:true}
    } finally {
      this.#busy.delete(signature)
    }
  }
}

export async function dispatch(api, { nodeId, type, app, goal, mode = 'dry' }) {
  validateId(nodeId)
  check(['desk.ping','desk.inspect','desk.goal'].includes(type), '不支持的电脑任务类型', 400)
  const data = await api(deskUrl)
  const rawNode = list(data.nodes).find(n => n.id === nodeId)
  check(rawNode, '执行电脑已移除，请重新选择', 409)
  const node = nodeView(rawNode,data.catalog)
  check(node.online && node.types.includes(type), '电脑离线或不支持该任务，请重新选择', 409)
  const params = {}
  if (type !== 'desk.ping') {
    check(!node.locked && node.apps.includes(app), '电脑已锁屏或不支持所选应用', 409)
    params.app = app
  }
  if (type === 'desk.goal') {
    check(['dry','background'].includes(mode) && list(data.catalog?.modes).includes(mode), '不支持该执行方式', 400)
    params.goal = validateText(goal,2000)
    params.mode = mode
  }
  const task = await api('/desk/tasks', { node_id:node.id, type, params })
  check(isId(task.id) && task.node_id === node.id && task.type === type,
    '派发回执与目标不符，请查看任务记录，勿重发',409)
  return deskView(task,node)
}
