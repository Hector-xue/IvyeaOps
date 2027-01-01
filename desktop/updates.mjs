// Only the main process knows the network endpoints. A workspace cannot select
// the update channel or the external destination, even if its renderer is stale.
const repo = 'Hector-xue/IvyeaOps'
const api = 'https://api.github.com/repos/'+repo+'/releases?per_page=50'
const assetName = 'IvyeaOps-Client-Windows-x64.exe'
const maxBytes = 8 * 1024 * 1024
const hour = 3600000
const interval = 12 * hour
const delay = 24 * hour
const endpoint = version => 'https://github.com/'+repo+'/releases/download/client-v'+version+'/'+assetName
const versionOK = value => typeof value === 'string' &&
  /^(0|[1-9]\d{0,14})\.(0|[1-9]\d{0,14})\.(0|[1-9]\d{0,14})$/.test(value)
const digestOK = value => typeof value === 'string' && /^sha256:[0-9a-f]{64}$/.test(value)

function newer(a,b) {
  const left=a.split('.').map(Number), right=b.split('.').map(Number)
  return (left[0]-right[0] || left[1]-right[1] || left[2]-right[2]) > 0
}

class UpdateError extends Error {}

export function selectRelease(releases, current) {
  if (!Array.isArray(releases) || !versionOK(current)) throw new UpdateError('无法核对版本信息，请稍后重试')
  let best=null, invalid=false
  for (const info of releases) {
    if (info?.draft !== false || info.prerelease !== false ||
        typeof info.tag_name !== 'string' || !info.tag_name.startsWith('client-v')) continue
    const version = info.tag_name.slice(8)
    if (!versionOK(version) || !newer(version, best?.version || current)) continue
    const assets = Array.isArray(info.assets) ? info.assets.filter(a=>a?.name===assetName) : []
    if (!assets.length) continue
    const file=assets[0]
    if (assets.length!==1 || file.state!=='uploaded' || file.browser_download_url!==endpoint(version) ||
        !digestOK(file.digest)) {
      invalid=true
      continue
    }
    best={version,digest:file.digest}
  }
  if (invalid && !best) throw new UpdateError('新版安装包的来源或摘要暂时无法核实，请稍后重试')
  return best
}

function limitedMessage(until) {
  const time=new Date(until).toLocaleString('zh-CN',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'})
  return 'GitHub 暂时限制了检查请求，请在 '+time+' 后重试'
}

async function query(fetcher, current, signal, now) {
  const response=await fetcher(api,{
    method:'GET',redirect:'error',credentials:'omit',cache:'no-store',signal,
    headers:{Accept:'application/vnd.github+json','User-Agent':'IvyeaOps-Client'}
  })
  if (response.status===403 || response.status===429) {
    const clock=now()
    const retry=Number(response.headers.get('retry-after')), reset=Number(response.headers.get('x-ratelimit-reset'))
    const until=Math.max(clock+60_000, Number.isInteger(retry)?clock+Math.min(604800,retry)*1000:0,
      Number.isInteger(reset)&&reset*1000<=clock+7*delay ? reset*1000 : 0)
    throw Object.assign(new UpdateError(limitedMessage(until)),{until})
  }
  if (response.status!==200 || response.redirected || response.url && response.url!==api)
    throw new UpdateError('暂时无法访问 GitHub，请稍后重试')
  if (!/^application\/(?:[\w.+-]+\+)?json(?:\s*;|$)/i.test(response.headers.get('content-type')||''))
    throw new UpdateError('GitHub 返回了非预期的内容，请稍后重试')
  const chunks=[]
  let length=0
  for await (const chunk of response.body) {
    length+=chunk.byteLength
    if (length>maxBytes) throw new UpdateError('更新列表过大，请稍后重试')
    chunks.push(chunk)
  }
  let releases
  try { releases=JSON.parse(Buffer.concat(chunks).toString('utf8')) }
  catch { throw new UpdateError('无法读取 GitHub 更新列表，请重试') }
  return selectRelease(releases,current)
}

export class ClientUpdates {
  constructor({vault,current,open,changed=()=>{},fetcher=fetch,now=Date.now}) {
    Object.assign(this,{vault,current,open,changed,fetcher,now})
    this.pending=null
    this.failedAt=this.prefs.failedAt || 0
    this.blocked=this.prefs.blocked || 0
    this.error=this.limited() ? limitedMessage(this.blocked) : this.failedAt?'上次检查未完成，请重试':''
    this.wasDeferred=this.state().deferred
    this.timer=null
    this.controller=null
    this.stopped=false
  }
  get prefs() { return this.vault.data.clientUpdates || {} }
  limited() {
    const left=this.blocked-this.now()
    return left>0 && left<=7*delay
  }
  state() {
    const p=this.prefs, now=this.now()
    const checked=Number.isSafeInteger(p.checked) && p.checked>0 && p.checked<=now ? p.checked : 0
    const saved=p.release
    const release=checked && versionOK(saved?.version) && versionOK(this.current) &&
      newer(saved.version,this.current) && digestOK(saved.digest)
      ? {version:saved.version,digest:saved.digest} : null
    return {auto:p.auto!==false,checked,release,checking:!!this.pending,error:this.error,
      deferred:!!release && p.later===release.version && p.until>now && p.until<=now+delay}
  }
  save(fields) {
    this.vault.update(d=>{d.clientUpdates={...d.clientUpdates,...fields}})
  }
  emit() {
    if (this.stopped) return
    const next=this.state()
    this.wasDeferred=next.deferred
    this.changed(next)
  }
  start() {
    if (this.timer || this.stopped) return
    // Wake from sleep and restart both use the persisted last successful check.
    this.timer=setInterval(()=>this.tick(),5*60_000)
    this.timer.unref()
    this.tick()
  }
  stop() {
    this.stopped=true
    clearInterval(this.timer)
    this.controller?.abort()
  }
  tick() {
    const {checked,auto}=this.state(), now=this.now()
    if (!auto || this.stopped || this.pending) return
    if (this.wasDeferred!==this.state().deferred) this.emit()
    if (this.failedAt && now>=this.failedAt && now-this.failedAt<interval) return
    if (!checked || now-checked>=interval) this.check()
  }
  check() {
    if (this.pending) return this.pending
    if (this.stopped) throw new Error('更新检查已停止')
    if (this.limited()) {
      this.error=limitedMessage(this.blocked)
      this.emit()
      return Promise.resolve(this.state())
    }
    this.error=''
    const controller=this.controller=new AbortController()
    const signal=AbortSignal.any([controller.signal,AbortSignal.timeout(15_000)])
    this.pending=query(this.fetcher,this.current,signal,this.now).then(release=>{
      if (signal.aborted || this.stopped) return
      this.save({release,checked:this.now(),failedAt:0,blocked:0})
      this.blocked=0
      this.failedAt=0
    }).catch(error=>{
      if (this.stopped || controller.signal.aborted) return
      this.failedAt=this.now()
      this.blocked=error instanceof UpdateError && error.until || 0
      try { this.save({failedAt:this.failedAt,blocked:this.blocked}) } catch { /* Keep in-memory backoff when storage is unavailable. */ }
      this.error=error instanceof UpdateError ? error.message :
        signal.aborted ? '检查更新超时，请重试' : '检查未完成，请检查网络连接和本机存储后重试'
    }).then(()=>{
      controller.abort()
      this.pending=null
      this.controller=null
      this.emit()
      return this.state()
    })
    this.emit()
    return this.pending
  }
  async handle(method, body={}) {
    const arg=method==='autoUpdate'?'enabled':['downloadUpdate','laterUpdate'].includes(method)?'version':null
    if (!body || typeof body!=='object' || Array.isArray(body) ||
        Object.keys(body).some(k=>k!==arg)) throw new Error('无效的更新参数')
    if (method==='updateState') return this.state()
    if (method==='checkUpdate') return this.check()
    if (method==='autoUpdate') {
      if (typeof body.enabled!=='boolean') throw new Error('无效的检查选项')
      this.save({auto:body.enabled})
      if (body.enabled) this.tick()
      else this.controller?.abort()
    } else {
      const {release,checking,error}=this.state()
      if (!release || release.version!==body.version || checking) throw new Error('版本已变化，请重新检查')
      if (method==='downloadUpdate') {
        if (error) throw new Error('请先重新检查更新')
        try { await this.open(endpoint(release.version)) }
        catch { throw new Error('无法打开系统浏览器，请检查默认浏览器设置') }
      } else if (method!=='laterUpdate') throw new Error('不支持此更新操作')
      this.save({later:release.version,until:this.now()+delay})
    }
    this.emit()
    return this.state()
  }
}