import test from 'node:test'
import assert from 'node:assert/strict'
import {Gateway,qrText} from '../desktop/gateway.mjs'
import {Hub} from '../desktop/hub.mjs'
import {Vault} from '../desktop/vault.mjs'
import {hash,endpoint,siteUrl,privateIP} from '../desktop/trust.mjs'
import {execFileSync} from 'node:child_process'
import {mkdtempSync,readFileSync} from 'node:fs'
import {tmpdir} from 'node:os'
import path from 'node:path'
import {request} from 'node:https'
import {once} from 'node:events'
import {X509Certificate} from 'node:crypto'

const box=()=>({
  data:{sites:[],devices:[]},
  update(fn){const next=structuredClone(this.data);fn(next);this.data=next}
})
const state=()=>({sites:[{id:'s',name:'办公室'},{id:'b',name:'出差'}]})
const gateway=()=>new Gateway({state,vault:box(),change(){},execute:async(m,b,device)=>({m,b,device})})

test('IP selection and human-readable Chinese QR round trip',()=>{
  assert.equal(endpoint('100.64.1.2',48631),'https://100.64.1.2:48631')
  assert.equal(endpoint('room.my-net.ts.net',48631),'https://room.my-net.ts.net:48631')
  for (const ip of ['1.1.1.1','169.254.1.1','192.169.0.1','172.32.0.1','100.128.0.1','0.0.0.0','127.0.0.1']){
    assert(!privateIP(ip));assert.throws(()=>endpoint(ip,48631))
  }
  assert.equal(siteUrl('http://127.0.0.1:8001/'),'http://127.0.0.1:8001')
  assert.equal(siteUrl('home.example'),'https://home.example')
  for(const url of ['http://192.168.0.1:8001','https://a:b@host/','https://test.com/a','https://test.com/#foo'])assert.throws(()=>siteUrl(url))
  const obj={name:'中文 📦',site:'s'}
  assert.equal(/[^ -~]/.test(qrText(obj)),false)
  assert.deepEqual(JSON.parse(qrText(obj)),obj)
})
test('grant is single-use, scoped to one workspace, read-only by default and revocable',async()=>{
  const g=gateway(),secret='a'.repeat(43)
  const offer={digest:hash(secret),expires:new Date(Date.now()+60000).toISOString(),write:false,site:'s',name:'A'}
  g.pending={...offer,expires:new Date(1000).toISOString()}
  assert.throws(()=>g.pair({secret}))
  g.pending=offer
  assert.throws(()=>g.pair({secret:secret.slice(1)}))
  const session=g.pair({secret,name:'phone'})
  assert.throws(()=>g.pair({secret}))
  const auth='Bearer '+session.token
  assert(!JSON.stringify(g.list()).includes(session.token))
  assert(!JSON.stringify(g.list()).includes('digest'))
  assert.deepEqual((await g.call('state',{},auth)).sites.map(s=>s.id),['s'])
  await assert.rejects(g.call('overview',{site:'b'},auth),{status:403})
  for(const m of ['connect','open','start','revoke','decide','send','read','dispatch','__proto__'])
    await assert.rejects(g.call(m,{site:'s'},auth),{status:403})
  const v=await g.call('thread',{site:'s',id:'t',password:'x',url:'https://fake'},auth)
  assert.deepEqual(v,{m:'thread',b:{site:'s',id:'t'},device:session.id})
  await g.call('disconnect',{},auth)
  await assert.rejects(g.call('thread',{site:'s'},auth),{status:401})
})
test('hidden offers are invalidated when another phone disconnects or the local workspace stops',()=>{
  const secret='p'.repeat(43)
  const pending={site:'s',name:'示例',expires:new Date(Date.now()+60000).toISOString(),digest:hash(secret),write:true}
  const g=gateway()
  g.vault.update(v=>v.devices.push({site:'s',id:'prior'}))
  g.pending=pending
  g.revoke('prior')
  assert.throws(()=>g.pair({secret}),{status:410})
  const vault=box()
  vault.update(v=>v.sites.push({id:'s',name:'本机',local:true}))
  const h=new Hub({vault,runtime:{info:()=>({url:''})}})
  h.gateway.pending=pending
  h.stopped()
  assert.throws(()=>h.gateway.pair({secret}),{status:410})
})

test('vault rejects broken secure storage, failure preserves previous state',()=>{
  const path=mkdtempSync(tmpdir()+'/vault-')
  assert.throws(()=>new Vault(path,{isEncryptionAvailable:()=>false}))
  const codec={isEncryptionAvailable:()=>true,encryptString:s=>Buffer.from(s).reverse(),decryptString:v=>v.reverse().toString()}
  const v=new Vault(path,codec)
  v.update(d=>{d.sites.push({name:'alpha'})})
  codec.encryptString=()=>{throw new Error('test failure')}
  assert.throws(()=>v.update(d=>{d.sites=[]}))
  assert.deepEqual(v.data.sites,new Vault(path,codec).data.sites)
  assert.equal(v.data.sites.length,1)
})
test('site changes invalidate old grants and isolate in-flight responses',async()=>{
  let release
  class Client {
    async login(user){this.session={user};return {user}}
    async logout(){}
    async call(){return new Promise(resolve=>{release=resolve})}
  }
  const vault=box(),h=new Hub({vault,runtime:{info(){return {}}},Client})
  const [s]=(await h.call('connect',{name:'A',url:'https://a.com',user:'Alice',password:'test'})).sites
  assert(!JSON.stringify(vault.data).includes('password'))
  vault.update(v=>v.devices.push({site:s.id,id:'d'}))
  const job=h.execute('overview',{site:s.id},'d')
  await h.call('connect',{site:s.id,url:'https://b.com',user:'Alice'})
  assert.equal(vault.data.devices.length,0)
  release({})
  await assert.rejects(job,{status:409})
  await h.call('remove',{site:s.id})
  assert.equal(h.state().sites.length,0)
})

test('real TLS listener verifies leaf and serves only authenticated phone requests',async t=>{
  const g=gateway()
  t.after(()=>g.close())
  g.port=0;g.mdns=false;g.interfaces=()=>['127.0.0.1'];g.encode=s=>s
  if(process.env.IVYEA_RUN){
    const temp=mkdtempSync(tmpdir()+'/cert-')
    execFileSync('openssl',['req','-nodes','-x509','-newkey','rsa:2048','-keyout','key','-out','cert',
      '-days','1','-subj','/CN=127.0.0.1','-addext','subjectAltName=IP:127.0.0.1'],{cwd:temp,stdio:'ignore'})
    g.issue=async()=>({cert:readFileSync(path.join(temp,'cert'),'utf8'),key:readFileSync(path.join(temp,'key'),'utf8')})
  }
  const offer=await g.offer({site:'s',address:'host.local',write:true})
  const code=JSON.parse(offer.code)
  const port=g.servers.get('127.0.0.1').address().port
  const tls=g.vault.data.tls
  assert.equal(hash(new X509Certificate(tls.cert).raw),code.pin)
  const call=async(m,body,token,headers={})=>{
    const req=request({hostname:'127.0.0.1',port,path:'/v1/'+m,agent:false,ca:tls.cert,
      checkServerIdentity(_host,cert){if(hash(cert.raw)!==code.pin)return new Error('Pin mismatch')},
      method:'POST',headers:{'content-type':'application/json',...(token?{authorization:'Bearer '+token}:{}),...headers}})
    const response=once(req,'response')
    req.end(JSON.stringify(body))
    const [res]=await response
    let s='';for await(const b of res)s+=b
    return [res.statusCode,JSON.parse(s)]
  }
  const [status,pair]=await call('pair',{secret:code.secret,name:'测试'})
  assert.equal(status,200)
  assert.equal((await call('pair',{secret:code.secret}))[0],410)
  assert.equal((await call('overview',{site:'s'}))[0],401)
  assert.equal((await call('overview',{site:'s'},pair.token,{Origin:'https://web.example'}))[0],400)
  assert.equal((await call('send',{site:'s',text:'你好'},pair.token))[0],200)
  assert.equal((await call('disconnect',{},pair.token))[0],200)
  assert.equal(g.list().devices.length,0)
})

test('personal engine keeps the same identity across pause and renews reads without replaying writes',async()=>{
  let count=0, attempts=0, running=false
  const runtime={
    info:()=>({running,name:'本机',url:running?'http://127.0.0.1:49001':''}),
    async start(){running=true;return {url:this.info().url,password:'transient'}},
    async stop(){running=false}
  }
  class Fake{
    async login(user){count++;return {user}}
    async logout(){}
    async call(method){
      if(method==='send')attempts++
      if(count===1 || method==='send')throw Object.assign(new Error('expired'),{status:401})
      return {ok:true}
    }
  }
  const vault=box(),hub=new Hub({vault,runtime,Client:Fake})
  const site=(await hub.call('start')).sites[0].id
  assert.deepEqual(await hub.call('overview',{site}),{ok:true})
  assert.equal(count,2)
  await assert.rejects(hub.call('send',{site,text:'不重发'}),{status:401})
  assert.equal(attempts,1)
  assert.equal(count,3)
  await hub.call('stop')
  assert.equal(hub.state().sites[0].url,'')
  assert.equal((await hub.call('start')).sites[0].id,site)
  assert(!JSON.stringify(vault.data).includes('transient'))
})
