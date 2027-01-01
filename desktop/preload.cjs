const { contextBridge,ipcRenderer }=require('electron')
const subscribe=(event,callback)=>{
  const listener=(_,value)=>callback(value)
  ipcRenderer.on(event,listener)
  return ()=>ipcRenderer.removeListener(event,listener)
}
contextBridge.exposeInMainWorld('ivy',{
  async call(method,body={}){
    const result=await ipcRenderer.invoke('ivy:call',method,body)
    if(result.error)throw new Error(result.error)
    return result.value
  },
  onNavigate:callback=>subscribe('ivy:nav',callback),
  onUpdate:callback=>subscribe('ivy:update',callback),
  onChange:callback=>subscribe('ivy:change',callback)
})
