// 真实设置页，内存节点。?noDesk=1 用于测试首次配对，所有操作都在本页内。
const now = Date.now() / 1000;
const nodes = [{id: "n1", name: "办公室电脑", online: true, last_seen: now, locked: false, platform: "Windows 11",
  version: "预览", drivers: ["uia"], apps: ["lingxing","seller_central","ads_console"], types: ["desk.ping","desk.goal","desk.inspect"]}];
const multi = new URLSearchParams(location.search).get("multiDesk") === "1";
if (multi) {
  nodes.push({...nodes[0], id:"n2", name:"家中电脑"},
    {...nodes[0], id:"n3", name:"仓库电脑", online:false, last_seen:now-1600},
    {...nodes[0], id:"n4", name:"设计室电脑", locked:true});
}
const catalog = {modes: ["dry","background","takeover"], types: [
  {key: "desk.ping", label: "测连通", hint: "查看电脑是否在线和锁屏状态"},
  {key: "desk.inspect", label: "读窗口", hint: "读取应用当前页面的控件"},
  {key: "desk.goal", label: "按目标操作", hint: "提交、发布、付款时会等你确认"}],
  apps: [{key: "lingxing", label: "领星 ERP（网页）"}, {key: "seller_central", label: "亚马逊卖家后台"}, {key: "ads_console", label: "亚马逊广告控制台"}]};
const tasks: any[] = [{id:"t1",node_id:"n1",type:"desk.goal",title:"按目标操作 · 亚马逊广告控制台 · 检查广告活动",status:"waiting_confirm",
  confirm_history:[{id:"c1",decision:null}],params:{mode:"background"},created_at:now-125,steps:[{seq:1,kind:"act",summary:"填写「活动名称」",ok:true,
    note:"已核对读回值",times:{observe:187,transport:95,inference:593,dispatch:28,response:141,feedback:50}}]},
  {id:"t2",node_id:multi?"n2":"n1",type:"desk.inspect",title:"读窗口 · 领星 ERP（网页）",status:"done",params:{},created_at:now-441,steps:[],
   result:{summary:"已读取窗口",controls:"[1] 文本 广告数据\n[2] 输入框 ASIN",elapsed_ms:145,model_calls:0,screenshots:0}}];
const confirms = [{id:"c1",task_id:"t1",deadline:now+270,summary:"点击「创建活动」",window:"广告控制台",readback:{"店铺":"West","日预算":"12.50","广告活动状态":"已暂停"}}];
if (new URLSearchParams(location.search).get("noDesk")) { nodes.length = tasks.length = confirms.length = 0; }

let phoneDeadline=0;
const phones=[{id:"qa1",name:"随行手机",last_seen:now-45,created_at:now-3600,expires_at:now+603600}];
export function phoneMock(path:string,method:string) {
  if (path==="/companion/devices") return {devices:phones.slice(),pair_expires_at:phoneDeadline||undefined};
  if (path==="/companion/pair" && method==="post") {
    phoneDeadline=Math.floor(Date.now()/1000)+300;
    return {code:"TESTABCD2345",expires_at:phoneDeadline};
  }
  if (path==="/companion/pair" && method==="delete") phoneDeadline=0;
  if (path==="/companion/devices/qa1" && method==="delete") phones.length=0;
  return {ok:true};
}

export function deskMock(path: string, method: string, body: any) {
  const parts = path.split("/");
  if (path === "/desk") return {nodes:[...nodes],tasks:[...tasks],confirms:[...confirms],catalog};
  if (path === "/desk/nodes" && method === "post") {
    const node = {id: "new", name: body.name, online:false, locked:false, last_seen:0, drivers:[], apps:[], types:[],platform:"", version:""};
    nodes.push(node);
    return {node, token:"仅为界面测试"};
  }
  if (parts[2] === "nodes") nodes.splice(nodes.findIndex(n => n.id===parts[3]),1);
  if (parts[2] === "confirms") {
    confirms.length = 0;
    const t=tasks.find(t=>t.id==="t1");
    t.confirm_history[0].decision = body.approve ? "approve" : "reject";
    t.status = body.approve ? "waiting_confirm" : "failed";
  }
  if (path === "/desk/tasks" && method === "post") {
    const t = {id:"t_"+tasks.length,node_id:body.node_id,type:body.type,title:body.params.goal || "测连通",status:"queued",params:body.params,created_at:now,steps:[]};
    tasks.unshift(t);
    return t;
  }
  const task = tasks.find(t => t.id === parts[3]);
  if (task && parts[4] === "cancel") { task.status = "cancelled"; if (task.id === "t1") confirms.length = 0; }
  return task || {ok:true};
}
