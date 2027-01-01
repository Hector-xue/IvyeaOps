import { expired, check, OpsError, originOf, request, validSession } from './transport.mjs'
import { list, plain, date, present, validateId, validateText } from './view.mjs'
import { Reviews, dispatch, pendingUrl } from './tasks.mjs'

const sessionsUrl = '/ivyea-agent/console/sessions'
const sources = [
  ['inbox', '收件箱', '/inbox', 'items'],
  ['sessions', '智能体会话', sessionsUrl + '?limit=200', 'sessions', 'agents'],
  ['pending', '智能体审批', pendingUrl, 'approvals', 'agents'],
  ['missions', 'Bot 工作单', '/bots/missions', 'items', 'agents'],
  ['desk', '电脑任务', '/desk', 'tasks', 'admin'],
  ['bi', '经营分析', '/bi/overview?source=api&compare=false', 'totals', 'admin'],
  ['watch', '商品追踪', '/home/watch-snapshots', 'array'],
]

async function overview(api, identity) {
  const admin = identity.role === 'admin'
  const failures = [], result = {}
  await Promise.all(sources.map(async ([key, label, path, prop, permission]) => {
    if (permission && !admin && (permission === 'admin' || !list(identity.permissions).includes(permission))) return
    try {
      const value = await api(path, undefined, { timeout:10_000 })
      check(prop === 'array' ? Array.isArray(value) : prop === 'totals' ? value.totals : Array.isArray(value[prop]))
      result[key] = value
    } catch (err) {
      if (err.status === 401 || err.status === 410) throw err
      failures.push(label + '暂时不可用')
    }
  }))
  check(Object.keys(result).length > 0, '工作台暂时没有可用的数据来源，请重新连接', 503)
  return present(result, failures.sort())
}
async function thread(api, id) {
  validateId(id)
  // Apply the console's ownership check before accessing either kind of session.
  await api(sessionsUrl + '/' + id + '/approvals')
  const {session, live} = await api('/ivyea-agent/chat/sessions/' + id + '?turns=40')
  check(session?.id === id && Array.isArray(session.messages),'返回的会话与请求不一致',409)
  const items = []
  let idx = -1
  for (const m of session.messages) {
    if (!['user','assistant'].includes(m.role)) continue
    if (m.role === 'user') idx++
    const text = plain(m.content, 80000)
    if (!text) continue
    const clock = list(session.turn_times)[idx]
    const time = date(m.role === 'user' ? clock?.started_at : clock?.ended_at)
    items.push({role:m.role, text, ...(time ? {time} : {})})
  }
  const title = plain(session.title || session.preview || items.find(m => m.role === 'user')?.text,100)
  if (session.turns?.has_more) items.unshift({role:'system', text:'此处仅显示最近 40 轮，更早记录仍保留在工作台。'})
  if (live?.running) items.push({role:'system',text:'智能体正在工作，稍后刷新查看最新回复。'})
  return {id, title:title || '未命名会话',items}
}

async function markRead(api, id) {
  check(typeof id === 'string' && id.length && id.length <= 512, '无效的消息编号',400)
  const msg = list((await api('/inbox')).items).find(i => i.id === id)
  check(msg, '这条消息已更新，请刷新列表',409)
  check(!msg.sticky, '此消息在处理完成后自动移除',409)
  if (!msg.read) check((await api('/inbox/read',{ids:[id]})).ok === true)
  return {ok:true}
}

export class Ops {
  #url
  #session = null
  #reviews = new Reviews()
  #sending = new Set()
  #authEpoch = 0
  constructor({url, session}) {
    this.#url = originOf(url)
    if (session != null) {
      if (!validSession(session,this.#url)) throw expired()
      this.#session = Object.freeze({...session})
    }
  }
  get session() { return this.#session }
  async login(username, password) {
    const user = validateText(username,320)
    check(typeof password === 'string' && password.length > 0 && password.length <= 4096, '请输入密码',400)
    const epoch = ++this.#authEpoch
    const {headers, data} = await request(this.#url, '/auth/login', this.#session, { username:user, password })
    const cookies = headers.getSetCookie().filter(c => c.startsWith('ivyea_ops_session='))
    check(cookies.length === 1, '未收到工作台登录凭据')
    const cookie = cookies[0].split(';')[0]
    check(/^ivyea_ops_session=[\w.-]{1,8192}$/.test(cookie), '工作台登录凭据格式有误')
    const me = await request(this.#url, '/auth/me', {cookie})
    const state = { url:this.#url, user:me.data.username, cookie, context:me.headers.get('x-ops-context') }
    check(validSession(state,this.#url) && data.username === state.user && data.role === me.data.role,
      '无法核对工作台身份和版本，请使用兼容版本')
    check(this.#authEpoch === epoch,'登录状态已变化',409)
    this.#session = Object.freeze(state)
    this.#reviews = new Reviews()
    return {user:state.user}
  }
  async logout() {
    const session = this.#session
    this.#authEpoch++
    this.#session = null
    this.#reviews = new Reviews()
    if (session) await request(this.#url, '/auth/logout', session, {}, { timeout:6000 })
    return {ok:true}
  }
  async call(method, body = {}, { device = '', active = () => true } = {}) {
    const session = this.#session
    const ensure = () => {
      if (!session || session !== this.#session) throw expired()
      check(active(),'设备授权已撤销',410)
    }
    ensure()
    check(body && typeof body === 'object' && !Array.isArray(body),'请求格式不正确',400)
    const api = async (path, payload, options) => {
      ensure()
      const { data } = await request(this.#url,path,session,payload,options)
      ensure()
      return data
    }
    switch (method) {
      case 'overview': {
        const me = await request(this.#url,'/auth/me',session)
        if (session.user !== me.data.username || session.context !== me.headers.get('x-ops-context')) throw expired()
        return overview(api,me.data)
      }
      case 'task': return this.#reviews.open(api,body.id,device)
      case 'decide': return this.#reviews.decide(api,body,device)
      case 'dispatch': return dispatch(api,body)
      case 'thread': return thread(api,body.id)
      case 'read': return markRead(api,body.id)
      case 'send': {
        const message = validateText(body.text,20000)
        const id = body.id == null || body.id === '' ? '' : validateId(body.id)
        const key = id || device + ':new'
        check(!this.#sending.has(key),'已有对话正在处理中，请稍后查看',409)
        this.#sending.add(key)
        try {
          if (id) await api(sessionsUrl + '/' + id + '/approvals')
          ensure()
          const reply = await request(this.#url, '/ivyea-agent/chat/stream', session, {
            message, session_id:id, source:'console', persist:true, plan_mode:true,
            approval:'none', interactive:false,
          }, {stream:true, timeout:300_000})
          ensure()
          return {id:reply.id, text:plain(reply.text, 200000)}
        } finally { this.#sending.delete(key) }
      }
      default: throw new OpsError(400,'不支持的工作台操作')
    }
  }
}
