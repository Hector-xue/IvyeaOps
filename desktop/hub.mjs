import {randomUUID} from 'node:crypto'
import {hostname} from 'node:os'
import {Ops} from '../ops/index.mjs'
import {Gateway} from './gateway.mjs'
import {METHODS, WRITE, siteUrl, label, requireValue as need} from './trust.mjs'

export class Hub {
  constructor({vault,runtime,version,change=()=>{},open,encode,Client=Ops}) {
    Object.assign(this,{vault,runtime,version,change,open,Client})
    this.name=label(hostname(),'电脑')
    this.clients=new Map()
    this.online=new Set()
    this.gateway=new Gateway({vault,state:()=>this.state(),execute:(...a)=>this.execute(...a),change,encode})
    for(const s of vault.data.sites){
      if(!s.local&&s.session)this.clients.set(s.id,new Client({url:siteUrl(s.url),session:s.session}))
    }
  }
  state() {
    return {name:this.name,version:this.version,sites:this.vault.data.sites
      .map(({id,name,url,user,local})=>({id,name,url:local?this.runtime.info().url:url,user,local,online:this.online.has(id)}))}
  }
  async connect({site,name,url,user,password},local=false){
    const address=siteUrl(url)
    const old=this.vault.data.sites.find(x=>x.id===site)
    if(site)need(old && old.local===local,'工作台已变化，请刷新')
    need(local || address!==this.runtime.info().url,'这是本机独立空间的临时地址，请使用本机启动')
    const duplicate=s=>!local && s.id!==site && s.url===address && s.user===user
    need(!this.vault.data.sites.some(duplicate),'该账号已经添加，请在设置中重新登录')
    const client=new this.Client({url:address})
    const login=await client.login(user,password)
    user=login.user
    const id=site||randomUUID()
    const changed=old && (!local&&old.url!==address||old.user!==user)
    try {
      this.vault.update(v=>{
        need(!v.sites.some(duplicate),'该账号已连接')
        const info={id,local,name:label(name,new URL(address).hostname),user,
          ...(!local?{url:address,session:client.session}:{})}
        if(site){
          const prev=v.sites.find(x=>x.id===id)
          need(prev && prev.url===old.url && prev.user===old.user,'工作台已变更，请重新登录')
          Object.assign(prev,info)
          if(changed)v.devices=v.devices.filter(x=>x.site!==site)
        }else v.sites.push(info)
      })
    }catch(e){await client.logout().catch(()=>{});throw e}
    if(changed)this.gateway.cancel()
    const previous=this.clients.get(id)
    this.clients.set(id,client)
    this.online.add(id)
    if(previous)previous.logout().catch(()=>{})
    return this.state()
  }
  async remove(id){
    need(this.vault.data.sites.some(s=>!s.local && s.id===id),'找不到可移除的工作台')
    const client=this.clients.get(id)
    this.vault.update(v=>{
      v.sites=v.sites.filter(s=>s.id!==id)
      v.devices=v.devices.filter(s=>s.site!==id)
    })
    this.clients.delete(id);this.online.delete(id)
    this.gateway.cancel()
    if(client)await client.logout().catch(()=>{})
    return this.state()
  }
  async start(){
    if(!this.boot)this.boot=(async()=>{
      const prior=this.vault.data.sites.find(s=>s.local)
      if(prior&&this.runtime.info().running&&this.clients.has(prior.id))return this.state()
      const {url,password}=await this.runtime.start()
      try{
        return await this.connect({site:prior?.id,name:this.runtime.info().name,url,user:'admin',password},true)
      }catch(err){await this.runtime.stop();throw err}
    })().finally(()=>{this.boot=null})
    return this.boot
  }
  stopped(){
    const site=this.vault.data.sites.find(s=>s.local)
    if(site){this.clients.delete(site.id);this.online.delete(site.id)}
    this.gateway.cancel()
    this.change()
  }
  async stop(){
    await this.runtime.stop()
    this.stopped()
    // Keep workspace IDs stable across launches, including paired devices.
    this.vault.update(v=>{v.paused=true})
    return this.state()
  }
  async execute(method,body,device='',renew=true){
    need(METHODS.includes(method),'不支持此操作')
    const {site}=body
    const client=this.clients.get(site)
    need(client,'请在电脑上启动工作台或重新登录',503)
    const active=()=>this.clients.get(site)===client && (!device||this.vault.data.devices.some(d=>d.id===device&&d.site===site))
    try{
      const response=await client.call(method,body,{device,active})
      need(active(),'设备或账号已变更，请核对最新状态',409)
      this.online.add(site)
      return response
    }catch(e){
      if(method==='overview'||e.status===401)this.online.delete(site)
      // A private engine has its own temporary login. Never replay writes or revive a revoked grant.
      if(renew && e.status===401 && active() && this.vault.data.sites.some(s=>s.id===site&&s.local)
         && this.runtime.info().running){
        this.clients.delete(site)
        await this.start()
        if(!WRITE.includes(method) && (!device || this.vault.data.devices.some(d=>d.id===device&&d.site===site)))
          return this.execute(method,body,device,false)
      }
      throw e
    }
  }
  async call(method,b={}){
    need(b&&typeof b==='object'&&!Array.isArray(b),'无效请求')
    switch(method){
      case 'state':return this.state()
      case 'local':return this.runtime.info()
      case 'start':{
        const state=await this.start()
        this.vault.update(d=>{d.paused=false})
        return state
      }
      case 'stop':return this.stop()
      case 'connect':return this.connect(b)
      case 'remove':return this.remove(b.site)
      case 'devices':return this.gateway.list()
      case 'offer':
        need(this.clients.has(b.site),'请先启动工作台')
        return this.gateway.offer(b)
      case 'revoke':return this.gateway.revoke(b.id)
      case 'cancelOffer':return this.gateway.cancel()
      case 'open':{
        const s=this.state().sites.find(x=>x.id===b.site)
        need(s?.url&&['/','/console','/bots','/hub-settings','/devices','/warehouse','/inbox'].includes(b.path),'请先启动工作台并选择页面')
        return this.open(s,b.path,this.clients.get(s.id)?.session)
      }
      default:return this.execute(method,b)
    }
  }
}
