import assert from 'node:assert/strict'
import { test } from 'node:test'
import { createServer } from 'node:http'
import { once } from 'node:events'
import { Ops } from './index.mjs'
import { present } from './view.mjs'

const context = 'a'.repeat(64)
const cookie = 'ivyea_ops_session=bound-to-origin'
const account = {username:'admin', role:'admin'}
const now = 1700000000
async function fixture(t) {
  const writes = []
  const row = {
    id:'t1', node_id:'n1', type:'desk.goal', title:'演练',
    status:'waiting_confirm', updated_at:now, params:{app:'lingxing'},
    confirm_history:[{id:'c1',decision:null}],
  }
  const node = {id:'n1',name:'电脑 1',platform:'Win',locked:false,online:true,apps:['lingxing'],types:['desk.goal','desk.ping']}
  const confirm = {id:'c1',task_id:'t1',summary:'核对提交',readback:{name:'示例'},deadline:Date.now()/1000+900}
  const desk = {nodes:[node], tasks:[row],confirms:[confirm],catalog:{apps:[{key:'lingxing'}],types:[{key:'desk.goal'},{key:'desk.ping'}],modes:['dry','background']}}
  const msg = {id:'desk:c1',kind:'desk_confirm',title:'原电脑等待批准',sticky:true,ts:now*1000}
  const ad = {id:'ad1',status:'awaiting_human',intent:{sid:12,op_type:'campaign_budget',target_id:'345',target_name:'演示活动',change:{daily_budget:12},before:{daily_budget:10}}}
  const ask = {id:'a1',title:'保存文档',at:now,tool:'write',input:{token:'must-not-return',file:'report.txt'}}
  const bot = {id:'b1',title:'测试任务',goal:'核对文档',status:'running',cards:[{id:'cc',title:'文档'}],live:{cc:{asks:[ask]}}}
  const routes = {
    '/inbox':{items:[msg,{id:'read_1',title:'更新',ts:now*1000},{id:'ticket:ad1',kind:'ticket',ts:now*1000},{id:'bot:b1:cc:ask:a1',kind:'bot',ts:now*1000}]},
    '/desk':desk, '/desk/tasks/t1':row, '/bots/missions':{items:[bot]}, '/bots/missions/b1':bot,
    '/ivyea-agent/console/approvals/pending':{approvals:[{request_id:'aa',session_id:'s1',title:'确认一步',op_type:'read',requested_at:now}]},
    '/ivyea-agent/console/sessions':{sessions:[{id:'s1',title:'任务单',updated:now}]},
    '/ivyea-agent/console/sessions/s1/approvals':{approvals:[]},
    '/ivyea-agent/chat/sessions/s1':{session:{id:'s1',messages:[
      {role:'system',content:'hidden'}, {role:'user',content:'测试'}, {role:'tool',content:'hidden'}, {role:'assistant',content:'答复'},
    ],turn_times:[{started_at:now,ended_at:now+2}]}},
    '/bi/overview':{source:'api',quality:'complete',start:'2026-03-01',end:'2026-03-02',days:2,complete_days:2,
      currency:'USD',totals:{amount:1500.5,volume:0,spend:null}},
    '/home/watch-snapshots':[],
    '/cockpit/ads/adjust/ad1':ad,
    '/inbox/read':{ok:true}, '/desk/confirms/c1':{ok:true},
    '/ivyea-agent/chat/permission':{ok:true}, '/bots/missions/b1/cards/cc/permission':{ok:true},
    '/cockpit/ads/adjust/ad1/confirm':{id:'ad1',status:'executed'},
    '/desk/tasks':{id:'t2',title:'演练',type:'desk.goal',node_id:'n1',status:'queued'},
    '/auth/logout':{ok:true},
  }
  const custom = {}
  let url
  const reject = (res,status) => {
    res.writeHead(status,{'content-type':'application/json'})
    res.end(JSON.stringify({detail:'do not echo private server response'}))
  }
  const server = createServer(async (req,res) => {
    const path = req.url.split('?')[0].slice(4)
    if (req.headers.origin !== url || !req.url.startsWith('/api/')) return reject(res,403)
    let raw = ''
    for await (const c of req) raw+=c
    const body = raw ? JSON.parse(raw) : null
    res.setHeader('Content-Type','application/json')
    if (custom[path]) return custom[path](req,res,body)
    if (path === '/auth/login') {
      if (body.username !== 'admin' || body.password !== 'synthetic') return reject(res,401)
      res.setHeader('Set-Cookie',['another=ignore; Path=/',cookie+'; HttpOnly; Path=/'])
      return res.end(JSON.stringify(account))
    }
    if (req.headers.cookie !== cookie) return reject(res,401)
    if (path === '/auth/me') {
      res.setHeader('X-Ops-Context',context)
      return res.end(JSON.stringify(account))
    }
    if (req.headers['x-ops-context'] !== context) return reject(res,409)
    if (req.method === 'POST') writes.push({path,body})
    if (!Object.hasOwn(routes,path)) return reject(res,404)
    return res.end(JSON.stringify(routes[path]))
  })
  server.listen(0,'127.0.0.1')
  await once(server,'listening')
  t.after(()=>{server.close();server.closeAllConnections()})
  url='http://127.0.0.1:'+server.address().port
  const client = new Ops({url})
  await client.login('admin','synthetic')
  return {client,url,writes,node,confirm,row,ad,bot,custom,routes}
}

test('Accept only canonical HTTPS or loopback roots and reject unrelated session credentials', () => {
  for (const url of ['file:///foo','https://a/b','http://office','http://127.1','http://localhost@evil',
    'https://u:p@office.test','https://office.test/?q=42','http://192.168.0.2:8001','https://example.org/#id']) {
    assert.throws(()=>new Ops({url}),{status:400})
  }
  new Ops({url:'https://192.168.0.2:8443'})
  new Ops({url:'http://[::1]:8001'})
  assert.throws(()=>new Ops({url:'https://a.test',session:{url:'https://b.test',user:'admin',cookie,context}}),{status:401})
})

test('Session persistence excludes password and foreign cookies. Context mismatch or expiry invalidates all data', async t => {
  const {client,url,custom} = await fixture(t)
  const session = JSON.parse(JSON.stringify(client.session))
  assert.deepEqual(session,{cookie,user:'admin',context,url})
  const restored = new Ops({url,session})
  assert.equal((await restored.call('overview')).tasks.length,4)
  custom['/desk'] = (req,res) => {res.writeHead(409,{'X-Ops-Context-Changed':'1'});res.end('{}')}
  await assert.rejects(restored.call('overview'),{status:401})
  delete custom['/desk']
  custom['/auth/me'] = (req,res) => {res.setHeader('X-Ops-Context','e'.repeat(64));res.end(JSON.stringify(account))}
  await assert.rejects(restored.call('overview'),{status:401})
  await restored.logout()
  assert.equal(restored.session,null)
  await assert.rejects(restored.call('thread',{id:'s1'}),{status:401})
})

test('Redirects do not receive credentials. Backend errors do not leak their bodies', async t => {
  const {url,custom} = await fixture(t)
  const client = new Ops({url})
  let redirected = false
  custom['/auth/login'] = (req,res) => {res.writeHead(307,{Location:url+'/api/wrong'});res.end()}
  custom['/wrong'] = (req,res) => {redirected=true;res.end('{}')}
  await assert.rejects(client.login('admin','synthetic'),{status:502})
  assert.equal(redirected,false)
  delete custom['/auth/login']
  await assert.rejects(client.login('admin','wrong'), err=>err.status===401 && !err.message.includes('private'))
})

test('Overview links pending work by stable ids. Partial results and zero vs missing amounts stay distinct', async t => {
  const {client,routes} = await fixture(t)
  const view = await client.call('overview')
  assert.deepEqual(view.warnings,[])
  assert.deepEqual(view.nodes[0].types,['desk.ping','desk.goal'])
  assert.equal(view.messages[0].taskId,'desk:t1')
  assert.equal(view.tasks.find(task=>task.id==='bot:b1').status,'waiting')
  assert.deepEqual(view.metrics.map(m=>m.value),['1,500.5 USD','0'])
  assert.equal(view.threads[0].time,view.messages[0].time)
  assert.ok(!JSON.stringify(view).includes('must-not-return'))
  delete routes['/desk']
  const partial = await client.call('overview')
  assert.ok(partial.warnings.some(w=>w.includes('电脑任务')))
  assert.equal(partial.nodes.length,0)
  assert.equal(partial.tasks.length,3)
  assert.equal(present({bi:{quality:'partial',totals:{amount:300.50}}},[]).metrics.length,0)
})

test('Reject unreviewed, cross-device, stale, duplicated and locked desktop approvals', async t => {
  const {client,writes,node,confirm} = await fixture(t)
  const device = {device:'phone'}
  const open = async()=>({id:'desk:t1',decision:'approve',approvalId:(await client.call('task',{id:'desk:t1'},device)).approvals[0].id})
  await assert.rejects(client.call('decide',{id:'desk:t1',decision:'approve',approvalId:'c1'},device),{status:409})
  const first = await open()
  await assert.rejects(client.call('decide',first,{device:'other'}),{status:409})
  confirm.readback.name='变更'
  await assert.rejects(client.call('decide',first,device),{status:409})
  const second=await open()
  node.locked=true
  await assert.rejects(client.call('decide',second,device),{status:409})
  node.locked=false
  const third=await open()
  confirm.deadline=now
  await assert.rejects(client.call('decide',third,device),{status:409})
  assert.equal(writes.length,0)
  confirm.deadline=Date.now()/1000+10
  const next=await open()
  const both=await Promise.allSettled([client.call('decide',next,device),client.call('decide',next,device)])
  assert.equal(both.filter(r=>r.status==='fulfilled').length,1)
  assert.deepEqual(writes,[{path:'/desk/confirms/c1',body:{approve:true}}])
})

test('Bot and Agent are single-step approvals. Ad requires matching requested values and explicit receipt', async t => {
  const {client,writes,ad,routes}=await fixture(t)
  async function open(id) {
    const details = await client.call('task',{id})
    assert.ok(!JSON.stringify(details).includes('must-not-return'))
    return {id,approvalId:details.approvals[0].id,decision:'reject'}
  }
  await client.call('decide',await open('bot:b1'))
  await client.call('decide',await open('agent:aa'))
  assert.deepEqual(writes[0],{path:'/bots/missions/b1/cards/cc/permission',body:{id:'a1',decision:'deny'}})
  assert.deepEqual(writes[1],{path:'/ivyea-agent/chat/permission',body:{request_id:'aa',session_id:'s1',choice:'deny'}})
  const choice=await open('ad:ad1')
  ad.intent.change.daily_budget=23
  await assert.rejects(client.call('decide',choice),{status:409})
  assert.equal(writes.length,2)
  routes['/cockpit/ads/adjust/ad1/confirm'].status='uncertain'
  await assert.rejects(client.call('decide',{...await open('ad:ad1'),decision:'approve'}),{status:409})
  assert.equal(writes.length,3)
})

test('Dispatch binds an online capable node, defaults to rehearsal. Do not submit after revocation', async t => {
  const {client,writes,node,custom,routes}=await fixture(t)
  const body={nodeId:'n1',type:'desk.goal',goal:'检查数据',app:'lingxing',extra:'ignore'}
  await assert.rejects(client.call('dispatch',{...body,mode:'takeover'}),{status:400})
  node.locked=true
  await assert.rejects(client.call('dispatch',body),{status:409})
  node.locked=false
  const answer = await client.call('dispatch',body)
  assert.equal(answer.id,'desk:t2')
  assert.deepEqual(writes[0].body,{node_id:'n1',type:'desk.goal',params:{goal:'检查数据',app:'lingxing',mode:'dry'}})
  let active=true
  custom['/desk']=(req,res)=>{active=false;res.end(JSON.stringify(routes['/desk']))}
  await assert.rejects(client.call('dispatch',body,{active:()=>active}),{status:410})
  assert.equal(writes.length,1)
})

test('Sticky messages are protected. Unknown records never turn into arbitrary requests', async t => {
  const {client,writes}=await fixture(t)
  await assert.rejects(client.call('read',{id:'desk:c1'}),{status:409})
  await assert.rejects(client.call('read',{id:'unknown'}),{status:409})
  assert.deepEqual(await client.call('read',{id:'read_1'}),{ok:true})
  for (const id of ['../admin', 'desk:..', 'bot:%2F..', 'constructor:session', 'desk:abc?list']) {
    await assert.rejects(client.call('task',{id}),{status:400})
    await assert.rejects(client.call('thread',{id}),{status:400})
  }
  assert.deepEqual(writes,[{path:'/inbox/read',body:{ids:['read_1']}}])
})

test('Only human and assistant history is shown. SSE handles segmented Chinese text, reset and final receipt', async t => {
  const {client,custom}=await fixture(t)
  const thread=await client.call('thread',{id:'s1'})
  assert.deepEqual(thread.items.map(i=>i.text),['测试','答复'])
  const sent=[]
  custom['/ivyea-agent/chat/stream'] = (req,res,body)=>{
    sent.push(body)
    res.writeHead(200,{'Content-Type':'text/event-stream'})
    const data=Buffer.from('event: start\r\ndata: {"session_id":"s1"}\r\n\r\nevent: token\ndata: "旧"\n\nevent: answer_reset\ndata: {}\n\nevent: token\ndata: {"text":"新回复"}\n\nevent: final\ndata: {"ok":true}')
    const pos=data.indexOf(Buffer.from('新'))+1
    res.write(data.subarray(0,pos))
    setImmediate(()=>res.end(data.subarray(pos)))
  }
  assert.deepEqual(await client.call('send',{id:'s1',text:'工作',approval:'auto'}),{id:'s1',text:'新回复'})
  assert.equal(sent[0].approval,'none')
  assert.equal(sent[0].plan_mode,true)
  assert.equal(sent[0].persist,true)
  custom['/ivyea-agent/chat/stream']=(req,res,body)=>{
    sent.push(body)
    res.writeHead(200,{'Content-Type':'text/event-stream'})
    res.end('event: start\ndata: {"session_id":"s2"}\n\n')
  }
  await assert.rejects(client.call('send',{text:'新任务'}),{status:502})
  assert.equal(sent.length,2)
})

async function blockedReview(client, writes, id, reason) {
  const before = writes.length
  const open = async () => (await client.call('task',{id})).approvals[0]
  const entry = await open()
  assert.equal(entry.canApprove,false)
  assert.match(entry.detail,reason)
  assert.match(entry.detail,/拒绝/)
  assert.doesNotMatch(JSON.stringify(entry),/must-not-return/)
  await assert.rejects(client.call('decide',{id,approvalId:entry.id,decision:'approve'}),{status:409})
  assert.equal(writes.length,before)
  await client.call('decide',{id,approvalId:(await open()).id,decision:'reject'})
  assert.equal(writes.length,before+1)
}

test('Desktop approvals include values, risk and full multiline readback. Hidden or clipped values allow refusal only', async t=>{
  const {client,confirm,writes}=await fixture(t)
  const id='desk:t1'
  Object.assign(confirm,{action:'输入',target:'备注',value:'可见内容',risk:'R3',note:'操作说明',
    readback:{a:'A'.repeat(3900),b:'B'.repeat(3000)+'回读尾部'}})
  const [entry]=(await client.call('task',{id})).approvals
  assert.equal(entry.canApprove,true)
  for(const value of ['输入','备注','可见内容','R3','操作说明','回读尾部']) assert.ok(entry.detail.includes(value))
  await client.call('decide',{id,approvalId:entry.id,decision:'approve'})
  confirm.readback.b='后半段已截断…'
  await blockedReview(client,writes,id,/截断|不完整/)
  confirm.readback={password:'must-not-return'}
  await blockedReview(client,writes,id,/隐去|敏感/)
  assert.deepEqual(writes.map(w=>w.body.approve),[true,false,false])
})

test('Bot approvals distinguish complete, withheld, empty and server-truncated input even after redaction', async t=>{
  const {client,bot,writes}=await fixture(t)
  const ask=bot.live.cc.asks[0], id='bot:b1'
  await blockedReview(client,writes,id,/隐去|敏感/)
  ask.input=JSON.stringify({secret:'must-not-return',file:'a.txt'})
  await blockedReview(client,writes,id,/隐去|敏感/)
  ask.input='null'
  await blockedReview(client,writes,id,/缺少|未提供/)
  ask.input='A'.repeat(1500)+'…'
  await blockedReview(client,writes,id,/截断|不完整/)
  ask.input='B'.repeat(1500)
  const [entry]=(await client.call('task',{id})).approvals
  assert.equal(entry.canApprove,true)
  assert.ok(entry.detail.includes(ask.input))
  await client.call('decide',{id,approvalId:entry.id,decision:'approve'})
  assert.deepEqual(writes.map(w=>w.body.decision),['deny','deny','deny','deny','approve'])
})

test('An external Agent title is not its tool preview. Missing or masked details cannot be approved', async t=>{
  const {client,routes,writes}=await fixture(t)
  const row=routes['/ivyea-agent/console/approvals/pending'].approvals[0]
  Object.assign(row,{request_id:'ext-p-ee',title:'Bash：整理工作目录',op_type:'Bash'})
  await blockedReview(client,writes,'agent:ext-p-ee',/原会话|参数/)
  Object.assign(row,{request_id:'aa',title:'更新 report.txt',op_type:'write_file'})
  await blockedReview(client,writes,'agent:aa',/参数|操作详情/)
  Object.assign(row,{title:'read',op_type:'read'})
  await blockedReview(client,writes,'agent:aa',/参数|操作详情/)
  row.title='读取 token=must-not-return'
  await blockedReview(client,writes,'agent:aa',/隐去|敏感/)
  row.title='读取 report.txt'
  const [entry]=(await client.call('task',{id:'agent:aa'})).approvals
  assert.equal(entry.canApprove,true)
  await client.call('decide',{id:'agent:aa',approvalId:entry.id,decision:'approve'})
  assert.deepEqual(writes.map(w=>w.body.choice),['deny','deny','deny','deny','approve'])
})

test('Advertising review must show the actual keyword, group and complete target before approving', async t=>{
  const {client,ad,routes,writes}=await fixture(t)
  const id='ad:ad1'
  routes['/cockpit/ads/adjust/ad1/reject']={id:'ad1',status:'rejected'}
  ad.intent={sid:12,op_type:'add_keyword',campaign_id:'C1',target_name:'原活动',keyword_text:'目标词',match_type:'EXACT',bid:3}
  await blockedReview(client,writes,id,/不完整|广告组/)
  ad.intent.ad_group_id='G1'
  const [entry]=(await client.call('task',{id})).approvals
  assert.equal(entry.canApprove,true)
  for (const value of ['目标词','G1','EXACT','C1']) assert.ok(entry.detail.includes(value))
  ad.intent.keyword_text='口令 token=must-not-return'
  await blockedReview(client,writes,id,/隐去|敏感/)
})

test('Review preserves exact upstream identifiers and treats an empty preview as missing', async t=>{
  const {client,bot,routes,writes}=await fixture(t)
  const raw='{"id":1234567890123456789,"operation":"copy"}'
  bot.live.cc.asks[0].input=raw
  const [entry]=(await client.call('task',{id:'bot:b1'})).approvals
  assert.equal(entry.canApprove,true)
  assert.ok(entry.detail.includes('1234567890123456789'))
  const row=routes['/ivyea-agent/console/approvals/pending'].approvals[0]
  Object.assign(row,{title:'执行命令',op_type:'Bash',preview:{}})
  await blockedReview(client,writes,'agent:aa',/操作详情|参数/)
  Object.assign(row,{title:'读取'+'a'.repeat(298),op_type:'read'})
  await blockedReview(client,writes,'agent:aa',/截断|不完整/)
})
