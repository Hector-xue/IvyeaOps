# IvyeaOps client protocol 1

Desktop renderer -> window.ivy.call(method, body={}) resolves object, rejects Error with human .message.
Mobile -> POST /v1/{method} application/json with same body, Authorization Bearer token, returns same object (no envelope), errors {error:string} HTTP 4xx/5xx. No arbitrary proxy. All dates ISO 8601. All IDs strings. UI should show unknown/unavailable when omitted. Every method below except state, pair, mobile register, or desktop-only methods takes site (string, id from state). Mobile aggregates via loop per site. No implicit retries on mutations.

- state {} => {name:string,sites:[{id,name,url,user,online:boolean,local:boolean}],version:string}. No secrets.
- overview {site} => {tasks:Task[],threads:Thread[],messages:Message[],nodes:Node[],metrics:[{label,value:string,hint?:string}],warnings:string[]}. Nonblocking partial ok, warnings if unavailable, reject expired session.
- task {site,id} => Task (with detail and approvals array)
- decide {site,id,approvalId,decision:"approve"|"reject"} => {ok:true,status?:"executed"|"desktop_pending"|"rejected"} (must bind to exact pending step, pending execution is not completion)
- thread {site,id} => {id,title,items:[{role:"user"|"assistant"|"system",text,time?}]}
- send {site,id?:threadId,text} => {id:threadId,text:string} (no id for new. Timeout 5 min, read thread after)
- read {site,id:messageId} => {ok:true}
- disconnect {} mobile only (self revoke) => {ok:true}
- Task {id,title,status:"running"|"waiting"|"done"|"failed"|"cancelled"|"queued"|"other",summary,time,source:string,detail?:string,approvals?:[{id,title,detail,expires?:ISO,canApprove?:boolean}]}
- Thread {id,title,time,summary}
- Message {id,title,text,time,read:boolean,taskId?:string}
- Node {id,name,online:boolean,detail:string}

Desktop only
- connect {name,url,user,password} => state, name optional, if editing existing supply site. Suggest http://127.0.0.1:8001 local, HTTPS remote.
- remove {site} => state. Forget credentials.
- devices {} => {devices:[{id,name,created,last,site,write:boolean}],addresses:string[]}. addresses are IPs or DNS names, can also enter custom hostname (e.g. Tailscale). Show no LAN server unless requested.
- offer {site,address:string,write:boolean} => {qr:string (image data URL),code:string,expires:ISO}. One site per device grant. QR/manual paste for phone. User must choose whether to grant approval/chat access. Keep QR private.
- cancelOffer {} => {ok:true}
- revoke {id} => {ok:true}
- open {site,path:"/"|"/console"|"/devices"|"/bots"|"/warehouse"|"/inbox"|"/hub-settings"} => {ok:true} private engine uses isolated authenticated window, external sites use system browser without auth transfer
- local {} => {installed:boolean,running:boolean,port:number,url:string,name:string} bundled isolated personal instance.
- start {} => state (start bundled isolated local service, connect automatically)
- stop {} => state
- export {title,text} => {ok:boolean} save txt
- notify {title,text} => {ok:boolean}
- window.ivy.onNavigate((page)=>{}) where page = "home"|"messages"|"new"|"settings". Returns cleanup.
- window.ivy.onChange(()=>{}) updates for pairing/device changes. Returns cleanup.

Mobile:
QR/clipboard string is JSON {"v":1,"url":"https://192.168.1.10:48631","pin":"base64 sha256 of leaf DER with standard padding","secret":"base64url","name":"办公室","write":true,"routes":[]}. Pair via pinned TLS POST /v1/pair {secret,name:phoneName} no Authorization => {token:string,id:string,name:string,site:string,write:boolean}. Use exact pin for all /v1 requests even custom host, never follow redirects. Session only sees granted site in state. Persist encrypted. Poll overview, local notifications. Allow editing host with same pin.

Internal: ops/index.mjs export class Ops, new Ops({url:string,session?:object}) where url has no trailing slash, externally validated HTTPS or loopback only. await ops.login(user,password) => {user:string}; ops.session serializable object for encrypted persistence including username, cookies, context etc. await ops.call(method,body) for overview/task/decide/thread/send/read above; await ops.logout(). Errors with message and .status HTTP code. ops handles transport and normalisation. No credential persistence inside ops.

### Execution nodes
dispatch {site,nodeId,type:"desk.ping"|"desk.inspect"|"desk.goal",app?,goal?,mode?:"dry"|"background"} returns a Task. Respect node.locked, node.apps and node.types. Dry run by default. Approvals may have canApprove=false while rejection is still allowed. An inbox item may be sticky and require its underlying action. The server confirms all operations.

### Direct HTTPS connection
A Web QR contains only an HTTPS origin or the workbench /devices URL. It never supplies identity or a token. Prompt for explicit login, bind the returned cookie to one origin and to /api/auth/me, check X-Ops-Context and never follow redirects. Store the session in encrypted storage only. Do not send server credentials to the desktop gateway or use alternate hosts. Read-only task inspection, explicit inbox reads and plan-mode chat use the existing server API. This connection cannot authorize desktop actions. To revoke the mobile session after a permission change, verify the same cookie and username again and use the refreshed context for logout only. A context conflict is not evidence of revocation. A desktop QR still follows the pinned transport described above.

### Network
Only registered devices can access /v1 methods. QR routes are additional private HTTPS URLs bound to the same leaf pin. Never send another site's token. Auto-recovery changes address only on overview, task and thread reads. Notifications target the local device key digest, never a URL or a credential. Never replay a mutation after network loss.

### Client releases
Both clients use the public GitHub Releases API for Hector-xue/IvyeaOps, requesting the most recent 50 releases without cookies or account information. Select only published stable client-vX.Y.Z tags, compare integer version parts, require a unique uploaded platform asset, its canonical GitHub download URL and its SHA-256 digest. Windows expects IvyeaOps-Client-Windows-x64.exe and Android expects IvyeaOps-Client-Android.apk. The browser handles user-confirmed downloads. Keep server and client release channels separate. Publish each public client snapshot on an independent tag with make_latest=false and leave the default branch untouched.
