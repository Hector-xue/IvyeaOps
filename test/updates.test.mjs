import test from 'node:test'
import assert from 'node:assert/strict'
import {ClientUpdates,selectRelease} from '../desktop/updates.mjs'

const asset='IvyeaOps-Client-Windows-x64.exe'
const digest='sha256:'+'1a'.repeat(32)
const hour=3600000
const url=v=>'https://github.com/Hector-xue/IvyeaOps/releases/download/client-v'+v+'/'+asset
function release(v,props={},file={}) {
  return {tag_name:'client-v'+v,draft:false,prerelease:false,
    assets:[{name:asset,state:'uploaded',browser_download_url:url(v),digest,...file}],...props}
}

function setup() {
  const env={clock:1700000000000,installed:'0.1.0',requests:[],opened:[],events:[],
    respond:()=>Response.json([release('0.2.0')])}
  const vault={data:{sites:[{id:'room'}],devices:[]},update(fn){fn(this.data)}}
  env.start=()=>new ClientUpdates({
    vault,current:env.installed,now:()=>env.clock,
    fetcher:(address,options)=>{env.requests.push({address,options});return env.respond(options)},
    changed:s=>env.events.push(s),open:async link=>env.opened.push(link)
  })
  return env
}

test('Stable Windows releases use numeric versions, independent of server and mobile tags',()=>{
  const other=[{tag_name:'v99.9.9'}, ...['01.0.0','1.0','2.0.1-beta.2','1.2.3+build','1.2.3/extra','1.2.3 '].map(v=>release(v)),
    release('9.0.0',{draft:true}),release('9.0.0',{prerelease:true}),release('8.0.0',{draft:null}),
    release('7.0.0',{}, {name:'IvyeaOps-Client-Android.apk'}), release('6.0.0',{assets:[]})]
  assert.equal(selectRelease(other,'0.1.0'),null)
  const all=[release('1.0.9'),...other,release('1.0.10'),release('0.11.1'),release('1.0.3')]
  assert.deepEqual(selectRelease(all,'0.1.0'),{version:'1.0.10',digest})
  assert.equal(selectRelease(all,'1.0.10'),null)
  assert.equal(selectRelease(all,'2.0.0'),null)
  assert.throws(()=>selectRelease({},'1.0.0'))
})

test('Accept only one uploaded asset with exact public URL and SHA-256 metadata',()=>{
  for (const bad of [
    {digest:null},{digest:'SHA256:'+'b'.repeat(64)},{digest:digest+'a'},{state:'new'},
    {browser_download_url:url('2.0.0')+'?a=1'},{browser_download_url:url('2.0.1')},
    {browser_download_url:url('2.0.0').replace('github.com','github.com.invalid')}
  ]) {
    const row=release('2.0.0',{},bad)
    assert.throws(()=>selectRelease([row],'0.1.0'))
    assert.equal(selectRelease([row,release('1.0.0')],'0.1.0').version,'1.0.0')
  }
  const duplicate=release('2.0.0')
  duplicate.assets.push({...duplicate.assets[0]})
  assert.throws(()=>selectRelease([duplicate],'0.1.0'))
})

test('Checking anonymously cannot open a browser, pass workspace data or use a renderer destination',async()=>{
  const env=setup(), client=env.start()
  const state=await client.handle('checkUpdate')
  assert.equal(state.release.version,'0.2.0')
  assert.equal(state.release.digest,digest)
  assert.deepEqual(env.events.map(e=>e.checking),[true,false])
  const {address,options}=env.requests[0]
  assert.equal(address,'https://api.github.com/repos/Hector-xue/IvyeaOps/releases?per_page=50')
  assert.equal(options.method,'GET')
  assert.equal(options.redirect,'error')
  assert.equal(options.credentials,'omit')
  assert.deepEqual(Object.keys(options.headers).sort(),['Accept','User-Agent'])
  assert.equal(options.body,undefined)
  assert.equal(JSON.stringify(state).includes('room'),false)
  await assert.rejects(client.handle('downloadUpdate',{url:'https://example.org',version:'0.2.0'}))
  await assert.rejects(client.handle('downloadUpdate',{version:'1.2.3'}))
  assert.deepEqual(env.opened,[])
  await client.handle('downloadUpdate',{version:'0.2.0'})
  assert.deepEqual(env.opened,[url('0.2.0')])
  env.installed='0.2.0'
  const newer=env.start()
  assert.equal(newer.state().release,null)
  await assert.rejects(newer.handle('downloadUpdate',{version:'0.2.0'}))
})

test('Startup coalesces concurrent work and remembers 12-hour checks, 24-hour reminders and opt-out',async()=>{
  const env=setup(), client=env.start()
  client.start()
  try {
    await Promise.all([client.check(),client.check()])
    assert.equal(env.requests.length,1)
    const version='0.2.0'
    await client.handle('laterUpdate',{version})
    env.clock+=12*hour-1
    client.tick()
    assert.equal(env.requests.length,1)
    const restarted=env.start()
    restarted.tick()
    assert.equal(env.requests.length,1)
    env.clock++
    restarted.tick()
    await restarted.pending
    assert.equal(env.requests.length,2)
    assert.equal(restarted.state().deferred,true)
    env.clock+=12*hour
    restarted.tick()
    await restarted.pending
    assert.equal(restarted.state().deferred,false)
    assert.equal(env.requests.length,3)
    await restarted.handle('laterUpdate',{version})
    await restarted.handle('autoUpdate',{enabled:false})
    const off=env.start()
    assert.equal(off.state().auto,false)
    env.clock+=13*hour
    off.tick()
    assert.equal(env.requests.length,3)
    env.respond=()=>Response.json([release('0.2.1')])
    const fresh=await off.handle('checkUpdate')
    assert.equal(fresh.deferred,false)
    assert.equal(fresh.release.version,'0.2.1')
    assert.equal(env.requests.length,4)
    await assert.rejects(off.handle('laterUpdate',{version}))
    assert.deepEqual(env.opened,[])
  } finally { client.stop() }
})

test('Throttling survives restart, respects GitHub reset and permits a retry after the deadline',async()=>{
  const env=setup()
  env.respond=()=>new Response(null,{status:429,headers:{
    'Retry-After':'120','X-RateLimit-Reset':String(env.clock/1000+180)}})
  assert.match((await env.start().check()).error,/限制/)
  env.clock+=120000
  const retry=env.start()
  assert.match((await retry.check()).error,/限制/)
  assert.equal(env.requests.length,1)
  env.clock+=60000
  env.respond=()=>Response.json([])
  assert.equal((await retry.check()).error,'')
  assert.equal(env.requests.length,2)
})

test('Network errors, invalid JSON, non-JSON responses, redirects and oversized feeds remain retryable',async()=>{
  const env=setup(), client=env.start()
  const success=env.respond
  for (const fail of [
    ()=>{throw new Error('private diagnostic')},()=>new Response('[]'),
    ()=>new Response('broken',{headers:{'Content-Type':'application/json'}}),
    ()=>new Response(null,{status:302}),()=>Response.json(['X'.repeat(8*1024*1024)])
  ]) {
    env.respond=fail
    const failed=await client.check()
    assert.ok(failed.error && !failed.error.includes('private diagnostic'))
    assert.equal(failed.checking,false)
    await assert.rejects(client.handle('downloadUpdate',{version:'0.2.0'}))
    env.respond=success
    assert.equal((await client.check()).error,'')
  }
  assert.deepEqual(env.opened,[])
})
