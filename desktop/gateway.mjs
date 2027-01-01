import {createServer} from 'node:https'
import {randomUUID, X509Certificate} from 'node:crypto'
import {privateIP,endpoint,addresses,label,hash,random,matches,requireValue as need, METHODS,WRITE} from './trust.mjs'

const minute=60_000
const allowed = {
  overview:[], task:['id'], thread:['id'], decide:['id','approvalId','decision'],
  send:['id','text'], read:['id'], dispatch:['nodeId','type','app','goal','mode']
}
export function qrText(obj) {
  // Encode non-ASCII units as JSON escapes so camera apps never guess the encoding.
  return JSON.stringify(obj).replace(/[^\x20-\x7e]/g,x=>'\\u'+x.charCodeAt(0).toString(16).padStart(4,'0'))
}
export async function identity() {
  const {generate}=await import('selfsigned')
  const keys=await generate([{name:'commonName',value:'IvyeaOps Desktop'}],{
    keySize:2048,algorithm:'sha256',notBeforeDate:new Date(Date.now()-600_000),
    notAfterDate:new Date(Date.now()+3*365*86400_000),
    extensions:[{name:'basicConstraints',cA:false},{name:'keyUsage',digitalSignature:true,keyEncipherment:true},
      {name:'extKeyUsage',serverAuth:true}]
  })
  return {cert:keys.cert,key:keys.private}
}
export class Gateway {
  constructor({vault,state,execute,change,port=48631,encode,mdns=true,interfaces=addresses,issue=identity}) {
    Object.assign(this,{vault,state,execute,change,port,encode,mdns,interfaces,issue})
    this.pending=null
    this.activity=new Map()
    this.servers=new Map()
    this.limits=new Map()
    this.errors=[]
    this.active=0
    this.generation=0
  }
  list() {
    const devices=this.vault.data.devices.map(({digest,...d})=>({...d,last:this.activity.get(d.id)||d.last}))
    return {devices,addresses:this.interfaces(),warnings:this.errors}
  }
  async restore() {
    if(!this.vault.data.devices.length) return
    await this.listen()
  }
  listen(){
    if (!this.starting) this.starting=this.bind().finally(()=>{this.starting=null})
    return this.starting
  }
  async bind() {
    const gen=this.generation
    if(!this.vault.data.tls){
      const tls=await this.issue()
      this.vault.update(data=>{data.tls=tls})
    }
    if(gen!==this.generation)return
    const tls=this.vault.data.tls
    this.pin=hash(new X509Certificate(tls.cert).raw)
    const hosts=this.interfaces()
    this.errors=[]
    for (const [host,server] of this.servers) if(!hosts.includes(host)){
      server.close();server.closeAllConnections();this.servers.delete(host)
    }
    for(const host of hosts) {
      if(this.servers.has(host))continue
      const server=createServer({...tls,minVersion:'TLSv1.2',handshakeTimeout:5000,requestTimeout:10000,
        headersTimeout:8000,maxHeaderSize:8192}, (req,res)=>this.handle(req,res))
      server.maxConnections=30
      server.setTimeout(350_000)
      try {
        await new Promise((resolve,reject)=>{
          server.once('error',reject)
          server.listen({host,port:this.port,exclusive:true},resolve)
        })
        if(gen!==this.generation){server.close();return}
        server.removeAllListeners('error')
        server.on('error',()=>{this.errors.push(host+' 监听失败')})
        this.servers.set(host,server)
      } catch { this.errors.push(host+' 的配对端口不可用') }
    }
    if (gen!==this.generation)return
    if(this.mdns && this.servers.size && !this.bonjour) {
      try {
        const {Bonjour}=await import('bonjour-service')
        if(gen!==this.generation)return
        const fail=()=>{if (!this.errors.length)this.errors.push('局域网发现暂不可用，请使用二维码中的地址')}
        this.bonjour=new Bonjour({},fail)
        this.ad=this.bonjour.publish({name:'IvyeaOps-'+this.pin.replace(/[^a-zA-Z0-9]/g,'').slice(0,10),
          type:'ivyeaops',port:this.port,txt:{pin:this.pin}})
        this.ad.on('error',fail)
      } catch {this.errors.push('局域网发现服务启动失败')}
    }
    if(!this.refresh)this.refresh=setInterval(()=>this.listen().catch(()=>{this.errors=['连接服务不可用']}),30000).unref()
  }
  async offer({site,address,write}) {
    const account=this.state().sites.find(s=>s.id===site)
    need(account,'请选择已登录的工作台')
    const url=endpoint(address,this.port)
    const gen=this.generation
    const serial=this.serial=Symbol()
    this.pending=null
    clearTimeout(this.timer)
    await this.listen()
    try {
      need(gen===this.generation && this.servers.size>0 && (!privateIP(address)||this.servers.has(address)),
        '请确认本机连接了局域网或 Tailscale，配对端口 48631 可用')
      const secret=random(),expires=new Date(Date.now()+5*minute).toISOString()
      const routes=[...this.servers.keys()].filter(privateIP).slice(0,6).map(host=>endpoint(host,this.port))
      const code=qrText({v:1,url,routes,pin:this.pin,secret,name:account.name,write:write===true})
      const qr=await this.encode(code)
      need(this.serial===serial && gen===this.generation && this.state().sites.some(s=>s.id===site),'工作台已变化，请重新生成')
      this.pending={digest:hash(secret),expires,site,write:write===true,name:account.name}
      clearTimeout(this.timer)
      this.timer=setTimeout(()=>this.cancel(),5*minute).unref()
      return {code,qr,expires}
    } catch(err){ this.idle(); throw err }
  }
  idle(){if(!this.pending&&!this.vault.data.devices.length)this.close()}
  invalidateOffer() {
    this.serial=null
    this.pending=null
    clearTimeout(this.timer)
  }
  cancel() {this.invalidateOffer();this.idle();return {ok:true}}
  close(){
    this.generation++
    this.invalidateOffer()
    clearInterval(this.refresh);this.refresh=null
    for(const server of this.servers.values()){ server.close();server.closeAllConnections() }
    this.servers.clear()
    if(this.bonjour){
      const old=this.bonjour
      old.unpublishAll(()=>old.destroy())
      this.bonjour=null
    }
  }
  revoke(id) {
    this.vault.update(d=>{d.devices=d.devices.filter(x=>x.id!==id)})
    this.activity.delete(id)
    // The device list change dismisses the QR dialog, even for other sites.
    this.invalidateOffer()
    this.change()
    // Let the disconnect response leave the TLS socket before stopping the last listener.
    setTimeout(()=>this.idle(),300).unref()
    return {ok:true}
  }
  pair({name,secret}) {
    const p=this.pending
    need(p && Date.parse(p.expires)>Date.now() && matches(secret,p.digest),'配对码无效、已使用或已过期',410)
    need(this.state().sites.some(s=>s.id===p.site),'配对的工作台已退出',410)
    need(this.vault.data.devices.length<30,'已达设备上限，请先移除旧设备',409)
    this.pending=null
    clearTimeout(this.timer)
    const token=random(),id=randomUUID(),now=new Date().toISOString()
    this.vault.update(data=>data.devices.push({id,digest:hash(token),site:p.site,
      name:label(name,'Android'),created:now,last:now,write:p.write}))
    this.change()
    return {id,token,name:p.name,site:p.site,write:p.write}
  }
  async call(method,body,auth) {
    if(method==='pair')return this.pair(body)
    const token=/^Bearer ([A-Za-z0-9_-]{43})$/.exec(auth||'')?.[1]
    const d=this.vault.data.devices.find(x=>matches(token,x.digest))
    need(d,'设备授权无效，请重新配对',401)
    if(method==='disconnect')return this.revoke(d.id)
    const state=this.state()
    const site=state.sites.find(s=>s.id===d.site)
    need(site,'工作台已移除',410)
    const last=new Date().toISOString()
    this.activity.set(d.id,last)
    if(Date.parse(last)-Date.parse(d.last)>300_000)
      this.vault.update(v=>{v.devices.find(x=>x.id===d.id).last=last})
    if(method==='state')return {...state,sites:[site]}
    need(METHODS.includes(method) && body.site===d.site && (d.write || !WRITE.includes(method)),'此手机无权执行该操作',403)
    const params={site:d.site}
    for(const k of allowed[method]){
      if(body[k]!==undefined){need(typeof body[k]==='string','参数格式错误');params[k]=body[k]}
    }
    const result=await this.execute(method,params,d.id)
    need(this.vault.data.devices.some(x=>x.id===d.id),'设备已撤销',401)
    return result
  }
  async handle(req,res) {
    const answer=(status,data)=>{
      if(res.destroyed||res.headersSent)return
      res.writeHead(status,{'Content-Type':'application/json; charset=utf-8','Cache-Control':'no-store',
        'X-Content-Type-Options':'nosniff','Connection':'close'})
      res.end(JSON.stringify(data))
    }
    this.active++
    try {
      const ip=req.socket.remoteAddress
      need(this.active<=20 && (privateIP(ip)||ip==='127.0.0.1'),'连接暂不可用',403)
      const now=Date.now()
      for(const [key,item] of this.limits)if(item.until<=now)this.limits.delete(key)
      const rate=this.limits.get(ip)||{count:0,until:now+minute}
      this.limits.set(ip,rate)
      need(++rate.count<=180,'请求过于频繁',429)
      const method=/^\/v1\/([a-z]+)$/.exec(req.url)?.[1]
      need(method && req.method==='POST' && !req.headers.origin && !req.headers.cookie &&
        /^application\/json(;|$)/i.test(req.headers['content-type']||''),'不支持的请求',400)
      const chunks=[]
      let size=0
      for await (const b of req){size+=b.length;need(size<=128*1024,'请求内容过长',413);chunks.push(b)}
      let body
      try {body=JSON.parse(Buffer.concat(chunks))} catch {}
      need(body && typeof body==='object' && !Array.isArray(body),'请求格式错误')
      answer(200,await this.call(method,body,req.headers.authorization))
    }catch(err){
      const status=Number.isInteger(err.status)&&err.status>=400&&err.status<=599 ? err.status : 500
      answer(status,{error:status===500?'连接服务异常，请在电脑核对状态':err.message})
    }finally{this.active--}
  }
}
