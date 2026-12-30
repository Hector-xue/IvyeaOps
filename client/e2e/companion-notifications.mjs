// 仅使用隔离示例，不接真实通知服务或业务账号。
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { runInNewContext } from "node:vm";
import axios from "axios";
import ts from "typescript";

const read = file => readFileSync(new URL("../" + file, import.meta.url), "utf8");
function load(path, deps = {}) {
  const js = ts.transpile(read("src/" + path + ".ts"), {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020,
  });
  const result = {};
  new Function("exports", "require", js)(result, name => {
    assert.ok(name in deps, name);
    return deps[name];
  });
  return result;
}
const events = load("features/companion/notifications/events");
const { scopeKey, advance, safeTarget, deskNotices, botNotices, inboxNotices, sessionChanges } = events;
const admin = {user:"A", admin:true, agents:true};
const user = {user:"B", admin:false, agents:false};
const config = {enabled:true, progress:true, system:false, muted:[]};
const stamp = 1735000000000;

test("两台电脑同名同任务号也要分开，首次不补报，重连仅报一次，静音和过期生效", () => {
  const make = status => ({
    nodes: ["n_1","n_2"].map(id => ({id, name:"同名电脑"})),
    tasks: ["n_1","n_2"].map(node_id => ({id:"t_1", node_id, status, title:"机密正文"})),
    confirms: [],
  });
  const run = deskNotices(make("running"));
  assert.equal(run.length, 2);
  assert.notEqual(run[0].id, run[1].id);
  const initial = advance(null, run, config, stamp);
  assert.deepEqual(initial.fresh, []);
  assert.ok(!JSON.stringify(initial.next).includes("机密正文"));
  const complete = deskNotices(make("done"));
  const recovered = advance(initial.next, complete, {...config, muted:["n_2"]}, stamp+60000);
  assert.equal(recovered.fresh.length, 1);
  assert.equal(recovered.fresh[0].href, "/devices?node=n_1&task=t_1");
  assert.deepEqual(advance(recovered.next, complete, config, stamp+120000).fresh, []);
  assert.deepEqual(advance(initial.next, complete, config, stamp+events.DAY+1).fresh, []);
  assert.equal(deskNotices(make("failed"))[0].kind, "attention");
  assert.equal(deskNotices({...make("done"),nodes:[]}).length, 0);
  const pending = make("waiting_confirm");
  pending.tasks.pop();
  pending.confirms.push({task_id:"t_1", id:"c1", deadline:stamp/1000+5});
  const [ask] = deskNotices(pending, stamp);
  assert.equal(ask.kind, "attention");
  assert.deepEqual(deskNotices(pending, stamp+6000), []);
  pending.confirms[0].id = "c2";
  assert.notEqual(deskNotices(pending, stamp)[0].id, ask.id);
});

test("任务台只能通过运行中到明确结束且出现新记录的转换提醒，缺页和旧记录不冒充完成", () => {
  const row = {source:"console", id:"ext-codex-1", title:"示例", turns:2, updated:100, running:false};
  assert.deepEqual(sessionChanges([row]).items, []);
  const started = sessionChanges([{...row,running:true}]).active;
  for (const rows of [[], [row], [{...row,running:undefined,updated:102}], [{...row,updated:99}]]) {
    const next = sessionChanges(rows, started);
    assert.deepEqual(next.items, []);
    assert.deepEqual(next.active, started);
  }
  const finished = sessionChanges([{...row,updated:102}], started);
  assert.equal(finished.items[0].href, "/console?session=ext-codex-1");
  assert.deepEqual(finished.active, {});
});

test("工作单只按显式状态报结果，审批跳转有效卡，忽略和越权不报", () => {
  const mission = { id:"m1",title:"示例",progress:{done:1,total:3} };
  assert.deepEqual(botNotices([{...mission,status:"reporting"},{...mission,status:"done",manager_busy:true}]), []);
  assert.equal(botNotices([{...mission,status:"done"}])[0].kind, "result");
  assert.equal(botNotices([{...mission,status:"failed"}])[0].kind, "attention");
  const cursor = advance(null, [], config, stamp).next;
  const progress = botNotices([{...mission,status:"running"}]);
  assert.equal(advance(cursor, progress, {...config,progress:false},stamp+1).fresh.length, 0);
  assert.equal(advance(cursor, progress, config,stamp+1).fresh.length, 1);
  const inbox = {items:[{id:"bot:id", kind:"bot", sticky:true, link:"/bots/m1?card=c1"}]};
  assert.equal(inboxNotices(inbox, admin)[0].href, "/bots/m1?card=c1");
  assert.deepEqual(inboxNotices(inbox, user), []);
  assert.deepEqual(inboxNotices({items:[], ignored:inbox.items}, admin), []);
  assert.notEqual(scopeKey(user), scopeKey(admin));
  assert.notEqual(scopeKey(user), scopeKey({...user,user:"another"}));
  for (const href of ["//evil.example", "javascript:void(0)", "/bots/a?next=https://evil.example",
    "/devices?node=a&task=b&approve=1", "/devices?node=../x&task=7", "/console?session=x%2Fy"]) {
    assert.equal(safeTarget(href, admin), "/inbox");
  }
  assert.equal(safeTarget("/devices?node=n_1&task=t_1", user), "/inbox");
});

test("系统通知只传随机票号，禁止载荷决定域名和路径", async () => {
  const handlers = {};
  let url = "";
  const self = {
    addEventListener: (name, fn) => {handlers[name] = fn;},
    clients: {openWindow: async path => {url=path;}},
  };
  runInNewContext(read("public/sw.js"), {self});
  assert.equal(handlers.fetch, undefined);
  for (const [ticket,path] of [["1-22-33-444", "/inbox?opsNotice=1-22-33-444"], ["https://example.org", "/inbox"], ["1-2-3-4&approve=1", "/inbox"]]) {
    let done;
    handlers.notificationclick({notification:{close(){}, data:{ticket,href:"https://example.org"}},waitUntil:p=>{done=p;}});
    await done;
    assert.equal(url, path);
  }
});

test("真实 HTTP 客户端在设备、审批、任务台及工作单绑定原登录，换号后旧请求不能落地", async () => {
  const ctx = load("api/sessionContext");
  const { api } = load("api/client", {axios:{default:axios},"./sessionContext":ctx,"../features/companion/login":{}});
  globalThis.window = new EventTarget();
  try {
    let sent = 0;
    api.defaults.adapter = async cfg => {
      sent++;
      return {status:200, config:cfg, data:cfg.headers.get("X-Ops-Context"), headers:{}};
    };
    ctx.bindContext("test-context");
    const paths = ["/desk","/desk/tasks/t1/cancel","/inbox","/inbox/read","/bots/missions","/ivyea-agent/console/sessions"];
    for (const path of paths) assert.equal((await api.get(path)).data, "test-context");
    assert.equal((await api.get("/auth/me")).data, undefined);
    ctx.bindContext("changed");
    await assert.rejects(api.post("/desk/confirms/c_1",{approve:true}), /登录状态已变化/);
    assert.equal(sent, paths.length+1);
  } finally { delete globalThis.window; }
});

test("跳转票号仅在原账号生效，且只消费一次。系统提示不带任务正文或地址", async () => {
  const storage = new Map();
  let popup;
  const registration = {active: true, showNotification: async (title, options) => {popup={title,...options};}};
  const host = {Notification:{permission:"granted"},window:{Notification:{}},
    navigator:{serviceWorker:{getRegistration:async()=>registration}},
    localStorage:{getItem:k=>storage.get(k),setItem:(k,v)=>storage.set(k,v)},
    crypto:{getRandomValues:a=>a.fill(15)}};
  const js = ts.transpile(read("src/features/companion/notifications/runtime.ts"), {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020,
  });
  const mod = {};
  const require = name => name==="./events" ? events : name.endsWith("sessionContext") ? {currentContext:()=>""} : {};
  runInNewContext(js, {...host, exports:mod, require});
  storage.set(scopeKey(admin),JSON.stringify({...config,system:true}));
  const href="/devices?node=n_1&task=t_7";
  assert.equal(await mod.systemAlert(admin,{href,kind:"attention",label:"任务待确认",detail:"私密内容"}),true);
  const ticket = popup.data.ticket;
  assert.doesNotMatch(JSON.stringify(popup), /私密内容|devices|t_7|n_1/);
  assert.equal(mod.takeLink(user,ticket),"/inbox");
  assert.equal(mod.takeLink(admin,ticket),href);
  assert.equal(mod.takeLink(admin,ticket),"/inbox");
});
