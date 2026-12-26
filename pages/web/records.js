// One encrypted snapshot per task. Keep the API vault independent of manuscript history.
let connection
const temporary=new Map(),unsaved=new Set()
// Keep quick, consecutive decisions in order even when sealing a larger snapshot is slow.
let pending=Promise.resolve()
const encode=s=>new TextEncoder().encode(s)
function openDB(){
 if(!connection)connection=new Promise((resolve,reject)=>{
  const req=indexedDB.open("sciweaver-manuscripts",1)
  const timer=setTimeout(()=>reject(Error("浏览器存储未响应")),2400)
  req.onupgradeneeded=()=>req.result.createObjectStore("tasks",{keyPath:"id"})
  req.onsuccess=()=>{
   clearTimeout(timer)
   const db=req.result
   db.onversionchange=()=>{db.close();connection=null}
   resolve(db)
  }
  req.onerror=()=>{clearTimeout(timer);reject(req.error)}
 }).catch(e=>{connection=null;throw e})
 return connection
}
async function transaction(mode,op){
 const db=await openDB()
 return new Promise((resolve,reject)=>{
  const tx=db.transaction("tasks",mode)
  const request=op(tx.objectStore("tasks"))
  tx.oncomplete=()=>resolve(request.result)
  tx.onabort=()=>reject(tx.error||Error("无法访问记录"))
 })
}
async function seal(entry){
 const handle=await crypto.subtle.generateKey({name:"AES-GCM",length:256},false,["encrypt","decrypt"])
 const iv=crypto.getRandomValues(new Uint8Array(12))
 const cipher=await crypto.subtle.encrypt({name:"AES-GCM",iv,additionalData:encode(entry.id)},handle,encode(JSON.stringify(entry)))
 return {id:entry.id,handle,iv,cipher}
}
async function read(row){
 const plain=await crypto.subtle.decrypt({name:"AES-GCM",iv:row.iv,additionalData:encode(row.id)},row.handle,row.cipher)
 const task=JSON.parse(new TextDecoder().decode(plain))
 if(task.id!==row.id||![0,1,2].includes(task.i))throw Error("记录校验失败")
 return task
}
export function createTask(i,input){
 const id=crypto.randomUUID()
 unsaved.add(id)
 return {id,at:Date.now(),i,input:{...input},state:"active"}
}
export function storeTask(task){
 const copy=structuredClone(task)
 pending=pending.then(()=>write(copy))
 return pending
}
async function write(copy){
 try{
  const row=await seal(copy)
  await transaction("readwrite",store=>store.put(row))
  unsaved.delete(copy.id);temporary.delete(copy.id)
  return true
 }catch{
  temporary.set(copy.id,copy)
  return false
 }
}
export async function getTask(id){
 await pending
 if(temporary.has(id))return structuredClone(temporary.get(id))
 const row=await transaction("readonly",store=>store.get(id))
 if(!row)throw Error("此浏览器中找不到该记录。")
 return read(row)
}
async function removeTask(id){
 await pending
 try{if(!unsaved.has(id))await transaction("readwrite",store=>store.delete(id))}
 catch{throw Error("未能确认删除，请检查浏览器存储权限后重试。")}
 unsaved.delete(id);temporary.delete(id)
}
function metadata(task){
 const {id,i,input,state,at,result}=task
 const first=(result?.article||input.text||"").split("\n").find(x=>x.trim())||""
 const title=(input.title||first.replace(/^[#*\s]+/,"")||input.topic||"未命名稿件").slice(0,80)
 const info=i===0?[input.topic,input.size,result?.run?.model]:i===1?[input.theme,result?.advice?"含 AI 建议":""]:[result?.rows?"校对建议 "+(result.count??result.rows.length+(result.ai?.length||0))+" 项":"",result?.audit?.figures.length?"含图文核对":""]
 return {id,i,at,state,title,info:info.filter(Boolean).join(" · ")}
}
export async function library({main,esc,names,go,forget}){
 main.innerHTML='<div class="num">SCIWEAVER　/　本机</div><h1>历史记录</h1>'+
  '<p>仅保存在当前浏览器。使用同一浏览器配置的人也能查看。清除网站数据后无法恢复，请及时下载重要稿件。</p>'+
  '<section class="panel"><div class="archive-filters"><input id="findTask" type="search" aria-label="搜索记录" placeholder="搜索标题、选题或样式"><select id="filterTask" aria-label="按任务类型筛选"><option value="">所有任务</option>'+
  names.map((v,i)=>'<option value="'+i+'">'+v+'</option>').join("")+'</select></div><div id="archiveMessage" role="status">正在读取记录…</div><div id="archiveList"></div></section>'
 const list=document.getElementById("archiveList"),message=document.getElementById("archiveMessage")
 const search=document.getElementById("findTask"),filter=document.getElementById("filterTask")
 const items=new Map()
 let warning=""
 try{
  await pending
  const rows=await transaction("readonly",s=>s.getAll())
  for(const row of rows){
   if(!list.isConnected)return
   try{items.set(row.id,metadata(await read(row)))}
   catch{items.set(row.id,{id:row.id,at:0,i:-1,title:"此记录无法解密",info:"",state:"broken"})}
  }
 }catch{warning="本机存储不可用，当前仅显示会话记录。"}
 temporary.forEach((value,key)=>items.set(key,metadata(value)))
 function draw(){
  const q=search.value.trim().toLowerCase()
  const view=[...items.values()].filter(t=>(!filter.value||String(t.i)===filter.value)&&(t.title+" "+t.info).toLowerCase().includes(q)).sort((a,b)=>b.at-a.at)
  message.textContent=warning+"共 "+view.length+" 条"
  list.innerHTML=view.map(t=>{
   const label={active:"未完成",failed:"已中止",done:"已完成",check:"待核实",broken:"无法打开"}[t.state]
   const date=t.at?new Date(t.at).toLocaleString("zh-CN",{hour12:false}):""
   return '<article class="archive-row"><div><small>'+esc([names[t.i],date,label,temporary.has(t.id)?"仅本次会话":""].filter(Boolean).join("　·　"))+'</small><h3>'+esc(t.title)+'</h3><p>'+esc(t.info)+'</p></div><div class="actions">'+
    (t.i<0?"":'<button class="primary" data-open>查看记录</button><button data-reuse>继续编辑</button>')+
    '<button data-remove class="danger">删除</button></div></article>'
  }).join("")||'<p class="empty">'+(items.size?"没有符合条件的记录。":"还没有记录。完成创作或排版后，可以在这里回看。")+'</p>'
  Array.from(list.children).forEach((row,j)=>{
   const t=view[j]
   if(!t)return
   row.onclick=async e=>{
    const b=e.target.closest("button")
    if(!b)return
    if(b.hasAttribute("data-open"))return go("/history/"+encodeURIComponent(t.id))
    if(b.hasAttribute("data-reuse"))return go("/history/"+encodeURIComponent(t.id)+"/edit")
    if(!confirm("删除这条本机记录？删除后无法恢复。"))return
    try{await removeTask(t.id);forget(t.id);items.delete(t.id);draw()}
    catch(err){message.textContent=err.message}
   }
  })
 }
 search.oninput=filter.onchange=draw
 draw()
}
