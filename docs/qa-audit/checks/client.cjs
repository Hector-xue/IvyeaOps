// Extract JSX declarations and Axios calls with TypeScript's actual parser.
const fs = require('node:fs'),path = require('node:path')
const ts = require(require.resolve('typescript',{paths:[path.resolve('client')]}))
const entries=[], calls=[], modules=[]
function walk(dir){
  for(const x of fs.readdirSync(dir,{withFileTypes:true})){
    const file=path.join(dir,x.name)
    if(x.isDirectory()) {walk(file);continue}
    if(!/\.[jt]sx?$/.test(file))continue
    const sf=ts.createSourceFile(file,fs.readFileSync(file,'utf8'),ts.ScriptTarget.Latest,true)
    const base=sf.text.match(/baseURL:\s*["']([^"']+)/)?.[1]||(file.startsWith('client/src/agents/')?'/api/agents':'/api')
    if(sf.parseDiagnostics.length)throw new Error(file)
    const pos=n=>sf.getLineAndCharacterOfPosition(n.getStart()).line+1
    function visit(n){
      if(ts.isJsxOpeningElement(n)||ts.isJsxSelfClosingElement(n)){
        const tag=n.tagName.getText(), attrs=n.attributes.properties.map(a=>a.name?.text)
        const arg=k=>n.attributes.properties.find(a=>a.name?.text===k)?.initializer?.getText().replace(/^["']|["']$/g,"")
        if(tag==='Route')entries.push(['route',file,pos(n),tag,arg('path')||'index',arg('element')?.slice(0,120)])
        else if(/^(button|select|textarea|input|form|a|summary|option|dialog|details|Link|NavLink)$|Button|Dropdown|Picker|Dialog|Drawer|Modal|Select|Switch|ToolBar|Tab(s)?$/.test(tag)||attrs.some(k=>/^on(Click|Change|Submit|Key|Pointer|Drop|Touch)/.test(k))){
          const label=arg('aria-label')||arg('title')||arg('placeholder')||arg('name')||arg('href')||n.parent.children?.find(c=>ts.isJsxText(c))?.text.trim()||arg('className')||tag
          entries.push(['control',file,pos(n),tag,label.replace(/\s+/g,' ').slice(0,90),attrs.filter(k=>/^on/.test(k)).join(' ')||'DOM / props'])
        }
      }
      if(ts.isCallExpression(n)&&n.arguments.length){
        let m=n.expression.getText().match(/^api\.(get|delete|post|put|patch)$/)
        if(!m && ['authenticatedFetch','fetch'].includes(n.expression.getText())){
          const [a,opt]=n.arguments
          const name=n.expression.getText()
          const method=opt?.getText().match(/method:\s*["']([A-Z]+)/)?.[1]||'GET'
          const url=ts.isTemplateExpression(a)?a.head.text+a.templateSpans.map(s=>'{}'+s.literal.text).join(''):a.text
          if(url?.startsWith('/api/')) calls.push([file,pos(n),method,(name==='authenticatedFetch'?url.replace(/^\/api/,'/api/agents'):url).split('?')[0]])
        }
        if(m){
          const a=n.arguments[0],url=ts.isTemplateExpression(a)?a.head.text+a.templateSpans.map(s=>'{}'+s.literal.text).join(''):a.text
          if(url?.startsWith('/')) calls.push([file,pos(n),m[1].toUpperCase(),base+url.split('?')[0]])
        }
      }
      if(ts.isImportDeclaration(n)&&n.moduleSpecifier.text.startsWith('.')&&!n.importClause?.isTypeOnly)
        modules.push([file,n.moduleSpecifier.text])
      ts.forEachChild(n,visit)
    }
    visit(sf)
  }
}
walk('client/src')
if(!entries.length||!calls.length)throw new Error('Empty manifest')
fs.writeFileSync(process.argv[2], JSON.stringify({entries,calls,modules}))
