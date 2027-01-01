import {app,Menu,Tray,BrowserWindow,ipcMain,Notification,dialog,shell,safeStorage,session,nativeImage} from 'electron'
import {randomUUID} from 'node:crypto'
import path from 'node:path'
import fs from 'node:fs'
import {fileURLToPath,pathToFileURL} from 'node:url'
import {encode} from './qr.mjs'
import {Ops} from '../ops/index.mjs'
import {Vault} from './vault.mjs'
import {ClientUpdates} from './updates.mjs'
import {Runtime} from './runtime.mjs'
import {Hub} from './hub.mjs'
import {label,requireValue as need} from './trust.mjs'

const here=path.dirname(fileURLToPath(import.meta.url))
const page=path.join(here,'../dist/index.html')
const icon=path.join(here,'ivy.png')
const locked={nodeIntegration:false,contextIsolation:true,sandbox:true,webSecurity:true,webviewTag:false,
  allowRunningInsecureContent:false,devTools:!app.isPackaged}
let win,tray,hub,runtime,updates,closing=false,finished=false
const extras=new Set()
const smoke=process.env.IVY_BETA_SMOKE==='1'&&process.env.GITHUB_ACTIONS==='true'
if(smoke){
  app.disableHardwareAcceleration()
  app.commandLine.appendSwitch('disable-renderer-backgrounding')
  app.commandLine.appendSwitch('disable-backgrounding-occluded-windows')
  app.commandLine.appendSwitch('disable-features','CalculateNativeWinOcclusion')
}
app.setName('IvyeaOps 桌面端')
app.setAppUserModelId('com.ivyea.ops.desktop.beta')
const userSpace=path.join(app.getPath('appData'),smoke?'IvyeaOps-Beta-CI':'IvyeaOps-Beta')
fs.mkdirSync(userSpace,{recursive:true,mode:0o700})
app.setPath('userData',userSpace)
if(!app.requestSingleInstanceLock())app.exit(0)
app.on('second-instance',()=>reveal())
app.on('before-quit',e=>{
  if(finished||!hub)return
  e.preventDefault()
  if(closing)return
  closing=true
  updates?.stop()
  hub.gateway.close()
  runtime.stop().finally(()=>{finished=true;app.quit()})
})
function reveal(page){
  if(!win||win.isDestroyed())return
  if(win.isMinimized())win.restore()
  win.show();win.focus()
  if(page)win.webContents.send('ivy:nav',page)
}
function guard(s){
  s.setPermissionRequestHandler((_wc,_name,done)=>done(false))
  s.setPermissionCheckHandler(()=>false)
}
function localClosed(){
  for(const w of extras)if(!w.isDestroyed())w.destroy()
  hub?.stopped()
}
async function open(s,route,login){
  if(!s.local){await shell.openExternal(s.url+route);return {ok:true}}
  need(login?.url===s.url && runtime.info().url===s.url,'请重新启动本机服务')
  const own=new Ops({url:s.url})
  await own.login('admin',runtime.password)
  need(runtime.info().url===s.url,'工作台已停止')
  const isolated=session.fromPartition('beta-'+randomUUID(),{cache:false})
  guard(isolated)
  const origin=s.url
  isolated.webRequest.onBeforeRequest((d,cb)=>{
    const u=new URL(d.url)
    const same=u.origin===origin||u.origin===origin.replace('http:','ws:')
    cb({cancel:!same||runtime.info().url!==origin})
  })
  await isolated.cookies.set({url:origin,name:'ivyea_ops_session',value:own.session.cookie.split('=')[1],
    path:'/',sameSite:'strict',httpOnly:true})
  const extra=new BrowserWindow({width:1300,height:860,minWidth:850,minHeight:580,title:'独立空间 · IvyeaOps 桌面端',
    backgroundColor:'#ffffff',icon,webPreferences:{...locked,session:isolated}})
  extras.add(extra)
  extra.on('closed',()=>{extras.delete(extra);if(runtime.info().url===origin)own.logout().catch(()=>{});isolated.clearStorageData().catch(()=>{})})
  extra.webContents.on('will-navigate',(e,target)=>{if(new URL(target).origin!==origin)e.preventDefault()})
  extra.webContents.setWindowOpenHandler(()=>({action:'deny'}))
  extra.on('page-title-updated',e=>e.preventDefault())
  try{await extra.loadURL(origin+route)}catch{extra.destroy();throw new Error('无法打开完整工作台')}
  return {ok:true}
}
async function desktop(method,b){
  if (['updateState','checkUpdate','autoUpdate','laterUpdate','downloadUpdate'].includes(method)) {
    if (!updates && method==='updateState') return null
    need(updates,'当前运行环境未启用版本检查')
    return updates.handle(method,b)
  }
  if(method==='notify'){
    if(!Notification.isSupported())return {ok:false}
    const n=new Notification({title:'IvyeaOps 桌面端',body:label(b.text,'有新的工作动态'),icon})
    n.on('click',()=>reveal('messages'))
    n.show()
    return {ok:true}
  }
  if(method==='export'){
    need(typeof b.text==='string' && b.text.length<=8*1024*1024,'导出内容无效或过大')
    const title=label(b.title,'工作记录').replace(/[<>:"/\\|?*]/g,'_')
    const target=await dialog.showSaveDialog(win,{title:'保存工作记录',defaultPath:'IvyeaOps - '+title+'.txt',
      filters:[{name:'文本文件',extensions:['txt']}]})
    if(target.canceled)return {ok:false}
    need(/\.txt$/i.test(target.filePath),'仅可另存为文本文件')
    await fs.promises.writeFile(target.filePath,'\ufeff'+b.text,{mode:0o600})
    return {ok:true}
  }
  return hub.call(method,b)
}
async function init(){
  Menu.setApplicationMenu(null)
  const profile=app.getPath('userData')
  const vault=new Vault(profile,safeStorage)
  runtime=new Runtime(process.resourcesPath,profile,localClosed)
  const change=()=>{if(win&&!win.isDestroyed())win.webContents.send('ivy:change')}
  hub=new Hub({vault,runtime,version:app.getVersion(),change,open,encode})
  const launch=vault.data.sites.some(x=>x.local)&&!vault.data.paused ? hub.start().catch(e=>dialog.showErrorBox('独立空间启动失败',e.message)) : null
  guard(session.defaultSession)
  win=new BrowserWindow({width:1380,height:900,minWidth:1024,minHeight:690,title:'IvyeaOps 桌面端',
    backgroundColor:'#f8faf8',icon,show:false,webPreferences:{...locked,backgroundThrottling:false,preload:path.join(here,'preload.cjs')}})
  win.webContents.on('will-navigate',e=>e.preventDefault())
  win.webContents.setWindowOpenHandler(()=>({action:'deny'}))
  win.on('close',e=>{
    if(!closing && tray){e.preventDefault();win.hide()
      if(!vault.data.trayHint){
        vault.update(d=>{d.trayHint=true})
        if(Notification.isSupported())new Notification({title:'IvyeaOps 桌面端',body:'已最小化到托盘。右键托盘图标可完全退出。',icon}).show()
      }}
  })
  tray=new Tray(nativeImage.createFromPath(icon).resize({width:24,height:24}))
  tray.setToolTip('IvyeaOps 桌面端 · 双击打开')
  tray.on('click',()=>reveal())
  tray.setContextMenu(Menu.buildFromTemplate([
    {label:'打开工作台',click:()=>reveal('home')},{label:'新对话',click:()=>reveal('new')},
    {label:'收件箱',click:()=>reveal('messages')},{label:'设置',click:()=>reveal('settings')},
    {type:'separator'},{label:'退出 IvyeaOps 桌面端',click:()=>app.quit()}]))
  ipcMain.handle('ivy:call',async(e,method,b)=>{
    try{
      need(!closing && e.sender===win.webContents && e.senderFrame===win.webContents.mainFrame &&
        e.senderFrame.url===pathToFileURL(page).href,'无权访问本机接口')
      if(['state','local','start','stop'].includes(method))await launch
      return {value:await desktop(method,b)}
    }catch(err){return {error:err.code?'操作未完成，请检查本机权限或连接状态':err.message||'操作未完成'}}
  })
  if (app.isPackaged && process.platform==='win32') {
    updates=new ClientUpdates({
      vault,current:app.getVersion(),open:url=>shell.openExternal(url),
      ...(smoke ? {fetcher:async()=>Response.json([])} : {}),
      changed:value=>{if(!closing&&!win.isDestroyed())win.webContents.send('ivy:update',value)}
    })
  }
  await win.loadFile(page)
  win.show()
  updates?.start()
  hub.gateway.restore().catch(()=>dialog.showErrorBox('手机连接','恢复服务失败，请在手机配对中检查可用地址'))
  if(smoke)await packagedTest()
}
async function packagedTest(){
  const dir=process.env.RUNNER_TEMP
  const check=(value)=>{if(!value)throw new Error('Installed app check failed')}
  await new Promise(r=>setTimeout(r,1100))
  const checkRender=()=>win.webContents.executeJavaScript("document.body.innerText.length > 8 && !!window.ivy && !window.require")
  check(await checkRender())
  const versionState=await win.webContents.executeJavaScript("window.ivy.call('checkUpdate')")
  check(versionState.checked>0 && !versionState.error && !versionState.release)
  check(/^\d+\.\d+\.\d+$/.test(app.getVersion()))
  const state=await win.webContents.executeJavaScript("window.ivy.call('start')")
  check(state.sites.length===1&&state.sites[0].local)
  const site=state.sites[0].id
  const {url,cookie,context}=hub.clients.get(site).session
  let agentReady=false
  for(let n=0;n<35 && !agentReady;n++){
    const r=await fetch(url+'/api/ivyea-agent/status',{headers:{Cookie:cookie,'X-Ops-Context':context},redirect:'error',signal:AbortSignal.timeout(12000)})
    const data=await r.json()
    agentReady=r.ok&&data.available===true&&data.token_configured===true&&!data.base_url?.endsWith(':8765')
    if(!agentReady)await new Promise(resolve=>setTimeout(resolve,1200))
  }
  if(!agentReady)throw new Error('Personal Agent did not start in isolation')
  // Exercise the packaged certificate and QR dependencies on loopback only.
  hub.gateway.interfaces=()=>['127.0.0.1']
  hub.gateway.mdns=false
  const offer=await hub.gateway.offer({site,address:'smoke.local',write:false})
  check(offer.qr.startsWith('data:image/') && JSON.parse(offer.code).write===false)
  hub.gateway.cancel()
  const data=await hub.call('overview',{site})
  check(Array.isArray(data.tasks)&&Array.isArray(data.messages))
  await hub.call('open',{site,path:'/hub-settings'})
  await new Promise(r=>setTimeout(r,2400))
  const extra=[...extras][0]
  check(await extra.webContents.executeJavaScript("location.pathname !== '/login' && document.body.innerText.length > 8 && !window.ivy"))
  extra.destroy()
  win.show()
  win.focus()
  await win.loadFile(page)
  await new Promise(r=>setTimeout(r,2800))
  check(await checkRender())
  const wc=win.webContents
  let capture
  for(let attempt=0;attempt<3&&!capture;attempt++){
    wc.invalidate()
    await new Promise(r=>setTimeout(r,500))
    const img=await wc.capturePage(undefined,{stayAwake:true}).catch(()=>null)
    if(img&&!img.isEmpty())capture=img.toPNG()
  }
  if(!capture){
    // The hosted Windows runner may have no visible hardware compositor.
    wc.debugger.attach('1.3')
    try{
      const result=await wc.debugger.sendCommand('Page.captureScreenshot',{format:'png',captureBeyondViewport:true})
      capture=Buffer.from(result.data,'base64')
    } finally {wc.debugger.detach()}
  }
  check(capture.length>8000 && nativeImage.createFromBuffer(capture).getSize().width>=800)
  fs.writeFileSync(path.join(dir,'workspace.png'),capture)
  await hub.call('stop')
  await hub.call('start')
  check(hub.state().sites[0].id===site)
  await hub.call('stop')
  fs.writeFileSync(path.join(dir,'desktop-pass.txt'),'Windows '+app.getVersion()+' launch, update check, IPC, personal instance, dashboard, settings, stop, restart OK')
  app.quit()
}
app.whenReady().then(init).catch(e=>{
  if(smoke){console.error(e);app.exit(1);return}
  dialog.showErrorBox('IvyeaOps 桌面端 启动失败',e.message)
  app.quit()
})
