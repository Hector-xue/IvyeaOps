/** 数字员工验证台。只在本页内存中推进，不连接任何真实店铺。 */
const mid="m0123456789";
const report="abc123de4567";
const sampleReports=[
  {id:report,site:"US",title:"产品定义 · 收纳包",query:"travel organizer",at:"2026-02-02T04:00:00Z"},
  {id:"bcd234ef5678",site:"DE",title:"产品定义 · 电热水壶",query:"Wasserkocher",at:"2026-01-28T13:00:00Z"},
  {id:"cde345fa6789",site:"UK",title:"产品定义 · 笔记本支架",query:"laptop stand",at:"2026-01-18T09:00:00Z"},
];
const reportMode=new URLSearchParams(location.search).get("specDemo");
export function sampleSpec(id:string){
  const item=sampleReports.find(o=>o.id===id);
  if(!item)return null;
  const title=item.title;
  const definition=item.site==="US"?mission().workflow.definition:{positioning:title,specs:[{name:"材质",value:"不锈钢"}]};
  return {id,title,params:{site:item.site,query:item.query},created_at:item.at,status:"done",steps:[],kind:"deep_spec",group:"deep",
    result:{definition,listing_handoff:reportMode==="broken"?null:{asin:"B0SAMPLE01",marketplace:item.site},
      doc:{title,sections:[{title:"产品定义书",blocks:[{t:"md",text:definition.positioning}]}]}}};
}
const staff=[
  ["scout","选品员","关注市场异动","数据网关与监控","2 个市场，1 条异动"],
  ["listing","上架员","核对刊登与可见状态","商品平台、授权电脑","跟踪 5 个刊登，1 条需要核对"],
  ["ads","广告员","对账并核算投放效果","广告接口、领星","1 家店已开启逐日对账，记录 2 笔执行"],
  ["data","数据员","检查连接、剧本和过期数据","数据仓与节点","2 台电脑，清理 3 条过期缓存与观测"],
];
const titles=["选品与产品定义书","决定是否做、按哪个规格做","打样、采购与发货","Listing 文案与套图","刊登预校验与确认","发布后回查",
  "预算与起步广告","启用活动与逐日对账","第 14 天复盘","第 30 天复盘"];
const steps=["selection","spec","supply","content","publish","verify","ads","activate","day14","day30","done"];
const desc=["选品中","请判断是否做这款商品。确认前可以调整规格，不做可终止工作单","已挂起。请线下完成打样、采购、发货，并在项目中上传有使用权的实拍",
  "请在项目中补全实拍、文案、套图和检查。","请在刊登页审核图片、补齐属性和库存，预校验通过后本人确认发布","等待平台回查",
  "请确认起步预算与结构，创建暂停的广告活动。","活动初始暂停，核实预算后可申请启用。请开启本店日报对账。","等待日报","等待第 30 天数据","已生成 14 天和 30 天复盘，有缺失的活动日报，请核对"];
let scheduled=false, checked=false, choice="", paused=false, phase=1, version=1, tickets={}, opened=false, backfilled=false;
const today=Date.now()/1000;

// 内置岗位在真实的 Bot 名册里也有同 id 的分身。每个分身只续自己的记录。
export function employeePersonas() {
  return staff.map(([key,label,role])=>({
    id:"p_"+key,label,role,brief:role,engine:"",created_by:"you",auto:false,created_at:today,
  }));
}
export const employeeHistory = new Map<string,{role:string;content:string}[]>();
export function employeeHome(bot:string) {
  const people=employeePersonas();
  const index=people.findIndex(p=>p.id===bot);
  if(index<0)return;
  const session_id="ext-ivyea-1234567"+index;
  const isNew=!employeeHistory.has(session_id);
  if(isNew)employeeHistory.set(session_id,[]);
  return {session_id,bot,label:people[index].label,engine:"ivyea",new:isNew};
}
const product={order:"flow-1",site:"US",sku:"CASE-8L",brand:"West",price:"29.99",sid:"7",shop:"West",asin:"B0EXAMPLE1",verified:"platform",status:"verified"};
const campaigns=["自动","手动精准","手动词组","品牌防御"].map((v,i)=>({id:"order"+i,campaign:"1223"+i,status:"paused",name:"CASE-8L · SP · "+v,budget:12-i*3}));
const metrics=(n:number)=>({cost:n*5,sales:n*20,orders:n,clicks:n*12,acos:25,conversion:8.33});
const recap=(window:number)=>{
  const rows=window*4-(backfilled?0:1);
  return {window, start:"2026-02-01",end:window===14?"2026-02-14":"2026-03-02",rows,expected_rows:window*4,
    targets:{target_acos_pct:25,conversion_pct:10,currency:"USD"},metrics:metrics(rows),
    partial:!backfilled,absent:[],incomplete:backfilled?[]:["2026-02-12"],details:campaigns.map((v,i)=>{
      const missing=i===1&&!backfilled;
      return {...v,rows:window-(missing?1:0),incomplete:missing?["2026-02-12"]:[],metrics:metrics(window-(missing?1:0))};
    })};
};

function mission(){
  const workflow={kind:"new_product",phase:steps[phase],version,query:"travel organizer",site:"US",message:paused?"已暂停":backfilled?"已生成 14 天和 30 天复盘":desc[phase],
    reference:"B0SAMPLE01",report_id:report,reused:true,definition:{positioning:"收纳包 · 轻量硬壳设计",specs:[
      {name:"容量",value:"8",unit:"L",why:"适合短途出行"},{name:"主袋数量",value:2,unit:"个",why:"便于分类"}],
      price:{target:29.99},risks:["核实实物尺寸与拉链耐久性"]},
    choice,project:phase>=2?"p-demo":"",product:phase>=6?product:undefined,campaigns:phase>=7?campaigns:[],tickets,
    recaps:phase===10?{14:recap(14),30:recap(30)}:{},tracking:phase>=7?{active:phase>7,permitted:false,error:""}:undefined};
  const cards=titles.map((title,i)=>({title,step:steps[i],employee:staff[[0,0,1,1,1,1,2,2,2,3][i]][0],id:"card"+i,deps:i?["card"+(i-1)]:[],
    status:i<phase?"done":i===phase?"needs_you":"ready",summary:i<phase?title+"已核对":"",reviews:[{by:"程序核对"}],finished_at:today}));
  return {id:mid,workflow,title:"新品上市 · travel organizer · US",status:phase===10?"done":paused?"paused":"needs_you",
    owner:"admin",progress:{done:phase,total:10},cards,seq:version,live:{},report:null,followups:[],budget:{runs:0,max_runs:0}};
}

export function digitalMock(path:string,body:any) {
  if(path.startsWith("/bots/missions/"+mid))
    return path.endsWith("/events")?{events:[],seq:version,live:{}}:mission();
  if(path==="/digital/schedule") scheduled=body.enabled;
  if(path==="/digital/check") checked=true;
  if(path==="/digital/launch"){(window as any).__launch=body;opened=true;return {id:mid};}
  if(path==="/digital/launch/"+mid){
    if(body.version!==version)throw Error("过期");
    if(body.action==="spec"){choice=body.choice;phase=2;}
    if(body.action==="pause")paused=true;
    if(body.action==="resume")paused=false;
    if(body.action==="supply")phase=4;
    if(body.action==="refresh" && phase===10) backfilled=true;
    if(body.action==="refresh")phase=phase===4?6:phase===6?7:phase===7?10:phase;
    if(body.action==="propose") tickets=Object.fromEntries(campaigns.map(c=>[c.campaign,{id:c.id,status:"reviewing"}]));
    version++;
    return {id:mid,version};
  }
  return {scheduled,employees:staff.map(([key,name,daily,channels,summary])=>({key,name,id:"p_"+key,role:daily,enabled:true,daily,channels,
    last:checked?{day:"2026-02-12",checked:today,summary,notes:["近期检查记录，等待核对"]}:null})),
    reports:reportMode==="empty"?[]:sampleReports};
}

export function flowListing() {
  return opened&&phase>=6?{id:product.order,status:"verified",payload:{site:"US",draft:{...product,node_id:""}},receipt:{}}:null;
}
