// A session is tied to exactly one origin. No ambient browser cookies or redirect following.
export class OpsError extends Error {
  constructor(status, message) {
    super(message)
    this.status = status
  }
}
export function check(condition, message = '工作台返回的数据不完整，请刷新核对', status = 502) {
  if (!condition) throw new OpsError(status, message)
}
export function originOf(input) {
  let url
  try { url = new URL(input) } catch { throw new OpsError(400, '请填写完整工作台地址') }
  const local = ['localhost', '127.0.0.1', '[::1]'].includes(url.hostname)
  check(typeof input === 'string' && (input === url.origin || input === url.origin + '/') &&
    (url.protocol === 'https:' || (local && url.protocol === 'http:')),
    '仅支持 HTTPS 工作台或本机回环地址', 400)
  return url.origin
}
export function validSession(session, url) {
  return session && session.url === url && typeof session.cookie === 'string' &&
    /^ivyea_ops_session=[\w.-]{1,8192}$/.test(session.cookie) &&
    typeof session.context === 'string' && /^[a-f0-9]{64}$/.test(session.context) &&
    typeof session.user === 'string' && session.user.length > 0
}
export function expired() {
  return new OpsError(401, '登录状态或权限已变化，请从电脑版重新登录')
}
const errors = {
  400: '工作台无法处理这项请求',
  403: '没有操作权限，或工作台未允许此来源',
  404: '这条记录不存在或已过期，请刷新核对',
  409: '状态已变化，请刷新后重新核对',
  413: '内容超过工作台允许的大小',
  422: '请求内容与工作台要求不一致',
  429: '操作过于频繁，请稍候再试',
  503: '服务暂不可用，请检查工作台与智能体连接'
}
const maxBytes = 12 * 1024 * 1024
const verify = '请在工作台核对结果，勿重复提交'
function failure(status, mutation) {
  const msg = errors[status] || '工作台请求失败（HTTP ' + status + '）'
  return new OpsError(status, status >= 500 && mutation ? msg + '。' + verify : msg)
}
async function* chunks(response) {
  const decoder = new TextDecoder()
  let size = 0
  for await (const chunk of response.body) {
    size += chunk.byteLength
    check(size <= maxBytes, '响应内容过大，请在工作台核对结果', 413)
    yield decoder.decode(chunk, { stream: true })
  }
  yield decoder.decode()
}

// Persisted console ownership and the execution receipt are emitted on the stream.
async function answer(response, requested) {
  check(response.headers.get('content-type')?.startsWith('text/event-stream'), '未收到会话事件。' + verify)
  let buffer = '', text = '', id = requested, finished = false
  function consume(block) {
    const lines = block.split(/\r?\n/)
    const event = lines.find(s => s.startsWith('event:'))?.slice(6).trim()
    if (!['start', 'token', 'answer_reset', 'error', 'cancelled', 'final'].includes(event)) return
    if (event === 'error') throw new OpsError(502, '智能体未完成回复。' + verify)
    if (event === 'cancelled') throw new OpsError(409, '本轮对话已经停止')
    if (event === 'answer_reset') { text = ''; return }
    let data = lines.filter(s => s.startsWith('data:')).map(s => s.slice(5).trimStart()).join('\n')
    try { data = JSON.parse(data) } catch { /* Older engines send plain text tokens. */ }
    if (data?.session_id) {
      check(!id || data.session_id === id, '会话编号不匹配。' + verify)
      id = data.session_id
    }
    const part = typeof data === 'string' ? data : data?.text
    if (event === 'token' && typeof part === 'string') text += part
    if (event === 'final') {
      check(data?.ok !== false && !data?.error, '智能体未完成回复。' + verify)
      if (typeof part === 'string' && part.length) text = part
      finished = true
    }
  }
  for await (const chunk of chunks(response)) {
    const blocks = (buffer + chunk).split(/\r?\n\r?\n/)
    buffer = blocks.pop()
    for (const block of blocks) consume(block)
  }
  if (buffer.trim()) consume(buffer)
  check(finished && typeof id === 'string' && /^[\w-]{1,120}$/.test(id) && text.trim(),
    '尚未收到完整回复，请稍后打开会话查看，勿重复发送')
  return { id, text }
}

export async function request(url, path, session, body, { stream = false, timeout = 14_000 } = {}) {
  const post = body !== undefined
  const mutation = post && path !== '/auth/login'
  const headers = { Origin: url, Accept: stream ? 'text/event-stream' : 'application/json' }
  if (session?.cookie) headers.Cookie = session.cookie
  if (session?.context) headers['X-Ops-Context'] = session.context
  if (post) headers['Content-Type'] = 'application/json'
  try {
    const res = await fetch(url + '/api' + path, {
      method: post ? 'POST' : 'GET', headers, redirect: 'manual',
      signal: AbortSignal.timeout(timeout), body: post ? JSON.stringify(body) : undefined,
    })
    if (!res.ok) {
      await res.body?.cancel().catch(() => {})
      if (res.status === 401 && path === '/auth/login') throw new OpsError(401, '账号或密码错误，或账号暂不可用')
      if (res.status === 401 || res.headers.get('x-ops-context-changed') === '1') throw expired()
      if (res.status >= 300 && res.status < 400) throw new OpsError(502, '请填写工作台最终地址，已拒绝跳转')
      throw failure(res.status, mutation)
    }
    if (stream) return answer(res, body.session_id || '').catch(e => {
      if (e instanceof OpsError) throw e
      throw new OpsError(502, '回复中断，请稍后查看会话，勿重复发送')
    })
    const isJson = res.headers.get('content-type')?.toLowerCase().includes('application/json')
    if (!isJson) {
      await res.body?.cancel().catch(() => {})
      throw new OpsError(502, '该地址未返回工作台数据，请检查服务器地址')
    }
    let raw = ''
    for await (const chunk of chunks(res)) raw += chunk
    const data = JSON.parse(raw)
    check(data && typeof data === 'object' && data.ok !== false,
      mutation ? '操作结果未确认。' + verify : '未能读取工作台数据')
    return { data, headers: res.headers }
  } catch (e) {
    if (e instanceof OpsError) throw e
    const timed = e.name === 'TimeoutError' || e.name === 'AbortError'
    const msg = timed ? '工作台响应超时' : '未能读取工作台响应，请检查网络、地址与 HTTPS 证书'
    throw new OpsError(timed ? 504 : 502, msg + (mutation ? '。' + verify : ''))
  }
}
