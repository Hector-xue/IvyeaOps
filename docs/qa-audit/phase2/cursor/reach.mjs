// Node >=22.13. Read-only from repo root. No module builds or network.
// The vm receives only deterministic hook adapters and synthetic HTTP responses.
import { readFileSync } from "node:fs";
import { strict as assert } from "node:assert";
import { stripTypeScriptTypes } from "node:module";
import vm from "node:vm";
const fixturePath = new URL("./fixture.json",import.meta.url);
const fixture=JSON.parse(readFileSync(fixturePath,'utf8'));
const legacy=fixture.project;
const driven=fixture.driven;
assert.deepEqual(driven,['claude','codex','hermes','ivyea']);
const read=path=>readFileSync("client/src/agents/"+path,"utf8");
const between=(s,a,b)=>{
  const i=s.indexOf(a),j=s.indexOf(b,i+1);
  assert(i!==-1 && j>i,a);
  return s.slice(i,j);
};
const strip=s=>stripTypeScriptTypes(s.replace(/^import [\s\S]*?;[ \t]*$/gm,"").replace(/^export /gm,""));
const src=[
  strip(read("constants/providers.ts")),
  strip(read("constants/config.ts")),
  read("utils/api.js").split("// API endpoints")[0].replace(/^import .*;$/gm,"").replace(/^export /gm,""),
  strip(read("components/sidebar/utils/utils.ts")),
  strip(read("components/chat/hooks/useChatProviderState.ts"))
].join("\n");
const projectsCode=read("hooks/useProjectsState.ts");
const projectEffect=strip(between(projectsCode,"useEffect(() => {\n    if (!sessionId || projects.length === 0)", "const handleProjectSelect ="));
const click=strip(between(read("components/sidebar/hooks/useSidebarController.ts"),"const handleSessionClick = useCallback(","const resolveProjectStarState ="));
const select=strip(between(projectsCode,"const handleSessionSelect = useCallback(","const handleNewSession ="));
const session=read("components/sidebar/view/subcomponents/SidebarSessionItem.tsx");
const listed=read("components/sidebar/view/subcomponents/SidebarProjectList.tsx");
assert(session.includes("onClick={() => onSessionSelect(session, project.projectId)}"));
assert(listed.includes("sessions={getProjectSessions(project)}"));
assert(read("components/chat/view/ChatInterface.tsx").includes("} = useChatProviderState({"));
const picker=read("components/chat/view/subcomponents/ProviderSelectionEmptyState.tsx");
assert(picker.includes("DRIVEN_PROVIDERS.map((id)") && picker.includes("agents.map((a)"));
const configUrl="/api/agents/cursor/config";
const fresh=()=>({getItem(k){return this[k]??null},setItem(k,v){this[k]=String(v)}});
async function test(entry,pref={},expected=false){
  const localStorage=Object.assign(fresh(),pref), calls=[],errors=[];
  const t={
    projects:[legacy],selectedProject:legacy,selectedSession:null,
    sessionId:entry==="orphan"?"qa-new":"qa-legacy",activeTab:"chat",isMobile:false,
    setSelectedSession:v=>t.selectedSession=v,setSelectedProject:v=>t.selectedProject=v,
    navigate:v=>t.destination=v, useCallback:f=>f, useEffect:f=>f(),
    localStorage,sessionStorage:fresh(),URLSearchParams,FormData,
    console:{error:(...args)=>errors.push(args[0])},
    fetch:async(url,opts)=>{
      const status=url===configUrl?404:200;
      calls.push([opts.method??"GET",url,status]);
      assert(url===configUrl||driven.some(id=>url==='/api/agents/providers/'+id+'/models'),url);
      return new Response(JSON.stringify(url===configUrl?{detail:"Not Found"}:
        {success:true,data:{models:{DEFAULT:"fixture",OPTIONS:[{value:"fixture"}]},cache:{}}}),{status});
    }
  };
  vm.createContext(t);
  const run=s=>vm.runInContext(s,t,{timeout:2000});
  run(src);
  assert.deepEqual([...run('DRIVEN_PROVIDERS')],driven);
  if(entry==="sidebar"){
    run(select+"\nconst onSessionSelect=handleSessionSelect;\n"+click+"\nhandleSessionClick(getAllSessions(selectedProject)[0],selectedProject.projectId);");
    assert.equal(t.destination,"/session/qa-legacy");
    assert.equal(t.selectedSession.__projectId,legacy.projectId);
  }
  if(entry==="url"||entry==="orphan"||entry==="sidebar")run(projectEffect);
  const slots=[];
  let cursor=0,queue=[],changed=false;
  const same=(a,b)=>a&&b&&a.length===b.length&&a.every((v,i)=>Object.is(v,b[i]));
  t.useRef=v=>slots[cursor++]??={current:v};
  t.useState=v=>{
    const i=cursor++;
    if(!(i in slots)) slots[i]=typeof v==="function"?v():v;
    return [slots[i],next=>{
      const now=typeof next==="function"?next(slots[i]):next;
      if(!Object.is(now,slots[i])){slots[i]=now;changed=true;}
    }];
  };
  t.useCallback=(f,deps)=>{
    const i=cursor++;
    if(!same(slots[i]?.deps,deps))slots[i]={deps,f};
    return slots[i].f;
  };
  t.useEffect=(f,deps)=>{
    const i=cursor++;
    if(!same(slots[i],deps)){slots[i]=deps;queue.push(f);}
  };
  let state;
  for(let i=0;i<10;i++){
    cursor=0;queue=[];changed=false;
    state=run("useChatProviderState({selectedSession,selectedProject})");
    for(const f of queue)f();
    await new Promise(resolve=>setImmediate(resolve));
    if(!changed)break;
  }
  assert(!changed);
  assert.equal(state.provider,expected?"cursor":"claude");
  assert.equal(state.cursorModel,pref["cursor-model"]??run("FALLBACK_DEFAULT_MODEL.cursor"));
  assert.equal(localStorage.getItem("cursor-model"),pref["cursor-model"]??null);
  assert.deepEqual(calls.filter(([,url])=>url===configUrl),expected?[["GET",configUrl,404]]:[]);
  assert.equal(calls.length,driven.length+Number(expected));
  assert.equal(errors.length,0);
  return {entry,initial:pref,selected:t.selectedSession?.__provider??null,provider:state.provider,
    preferred:localStorage.getItem("selected-provider"),cursorModel:state.cursorModel,
    persisted:localStorage.getItem("cursor-model"),errorLogs:errors.length,configCalls:calls.filter(([,url])=>url===configUrl)};
}
const results=[
  await test("new"),
  await test("new",{"selected-provider":"cursor"}),
  await test("sidebar",{},true),
  await test("url",{},true),
  await test("url",{"selected-provider":"cursor"},true),
  await test("url",{"selected-provider":"cursor","cursor-model":"fixture-stored"},true),
  await test("orphan",{},false),
  await test("orphan",{"selected-provider":"cursor"},true)
];
console.log(JSON.stringify({kind:"Offline source replay, synthetic browser APIs and hook scheduler, no rendering",node:process.version,
  project:"Synthetic SQLite via project_service._project_item, simulated response status 404",driven,results},null,2));
