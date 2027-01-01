import fs from 'node:fs'
import path from 'node:path'
import {spawn} from 'node:child_process'
import {createInterface} from 'node:readline'
import {setTimeout as wait} from 'node:timers/promises'
import {random,requireValue as need} from './trust.mjs'

export class Runtime {
  constructor(resources,profile,ended){
    this.root=path.join(profile,'private-v1')
    this.exe=path.join(resources,'workbench','IvyBetaEngine.exe')
    this.ended=ended
  }
  info(){
    return {installed:fs.existsSync(this.exe),running:!!this.child && !!this.port,
      port:this.port||0,url:this.port?'http://127.0.0.1:'+this.port:'',name:'本机独立空间'}
  }
  async start(){
    if(this.launching)return this.launching
    this.launching=this.launch().finally(()=>{this.launching=null})
    return this.launching
  }
  async launch(){
    need(this.info().installed,'请使用包含独立空间的 Windows 版本')
    if(this.info().running)return {url:this.info().url,password:this.password}
    need(!this.child,'独立空间正在停止')
    const root=this.root
    fs.mkdirSync(root,{recursive:true,mode:0o700})
    need(!fs.lstatSync(root).isSymbolicLink(),'不支持重定向个人数据目录')
    for(const name of ['Temp','Roaming','Local','.ivyea','.hermes']){
      const dir=path.join(root,name)
      fs.mkdirSync(dir,{recursive:true})
      need(!fs.lstatSync(dir).isSymbolicLink()&&path.dirname(fs.realpathSync(dir))===fs.realpathSync(root),'本机资料目录不能使用重定向')
    }
    const env={PYTHONUTF8:'1',PYTHONIOENCODING:'utf-8',USERPROFILE:root,HOME:root,
      TMP:path.join(root,'Temp'),TEMP:path.join(root,'Temp'),
      APPDATA:path.join(root,'Roaming'),LOCALAPPDATA:path.join(root,'Local'),
      IVYEA_HOME:path.join(root,'.ivyea'),HERMES_HOME:path.join(root,'.hermes'),IVYEA_BETA_ROOT:root}
    for(const k of ['SystemRoot','WINDIR','COMSPEC','ProgramData','ProgramFiles','ProgramFiles(x86)','CommonProgramFiles','PATHEXT','NUMBER_OF_PROCESSORS','PROCESSOR_ARCHITECTURE','USERNAME','COMPUTERNAME','LANG'])
      if (process.env[k])env[k]=process.env[k]
    env.PATH=process.platform==='win32'?[path.join(env.SystemRoot,'System32'),env.SystemRoot,
      path.join(env.SystemRoot,'System32','WindowsPowerShell','v1.0')].join(';'):'/usr/bin:/bin'
    const password=random()
    const fd=fs.openSync(path.join(root,'engine.log'),'a',0o600)
    let p
    try { p=spawn(this.exe,['--private'],{cwd:root,env,windowsHide:true,stdio:['pipe','pipe',fd]}) }
    finally {fs.closeSync(fd)}
    this.child=p
    this.finished=new Promise(resolve=>p.once('close',()=>{
      if(this.child===p){this.port=0;this.password=null;this.child=null;this.ended()}
      resolve()
    }))
    p.stdin.on('error',()=>{})
    p.stdin.write(password+'\n')
    try {
      const port=await new Promise((resolve,reject)=>{
        const timer=setTimeout(()=>reject(new Error('本机服务启动超时，请查看独立空间的 engine.log')),90_000)
        const fail=()=>{clearTimeout(timer);reject(new Error('未能启动独立空间，请查看 engine.log'))}
        p.once('error',fail);p.once('close',fail)
        createInterface({input:p.stdout}).on('line',line=>{
          if(/^IVYEA_PORT=\d+$/.test(line)){clearTimeout(timer);resolve(Number(line.split('=')[1]))}
        })
      })
      const url='http://127.0.0.1:'+port
      for(let i=0;i<120 && this.child===p;i++){
        try{
          const r=await fetch(url+'/api/health',{redirect:'error',signal:AbortSignal.timeout(1200)})
          await r.body?.cancel()
          if(r.ok && this.child===p){
            this.port=port;this.password=password
            return {url,password}
          }
        }catch{}
        await wait(400)
      }
      throw new Error('独立空间没有响应，请检查本机日志')
    }catch(err){await this.stop();throw err}
  }
  async stop(){
    const p=this.child
    if(!p)return
    this.port=0
    p.stdin.end('stop\n')
    const timeout=setTimeout(()=>{if(this.child===p)p.kill()},25_000)
    try{await this.finished}finally{clearTimeout(timeout)}
  }
}
