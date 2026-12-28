// Browser-local profiles. No profile database or key material is uploaded on save.
const providers={deepseek:["DeepSeek","deepseek-flash"],openai:["OpenAI","gpt-4o-mini"],qwen:["通义千问","qwen-plus"]}
const enc=new TextEncoder()
const $=id=>document.getElementById(id)
const date=t=>new Date(t).toLocaleString("zh-CN",{hour12:false})
const request=r=>new Promise((resolve,reject)=>{
 r.onsuccess=()=>resolve(r.result)
 r.onerror=()=>reject(r.error)
})
async function open(){
 const r=indexedDB.open("sciweaver-profiles",1)
 r.onupgradeneeded=()=>r.result.createObjectStore("vault")
 return request(r)
}
const empty=()=>({items:[],preferred:"",revision:0})
let db,book=empty(),temporary=[],choices={},back="/",task=null
// A blocked or unavailable IndexedDB must not prevent navigation.
// Only publish a complete snapshot. After timeout keep the vault untouched.
async function init(){
 let expired=false,timer,connection
 const load=async()=>{
  connection=await open()
  if(expired){connection.close();return}
  connection.onversionchange=()=>connection.close()
  const snapshot=await request(connection.transaction("vault").objectStore("vault").get("profiles"))||empty()
  if(!Array.isArray(snapshot.items)||!snapshot.items.every(x=>x&&Object.hasOwn(providers,x.provider)&&typeof x.id==="string"))throw Error()
  return snapshot
 }
 try{
  const snapshot=await Promise.race([load(),new Promise((_,reject)=>{timer=setTimeout(reject,1800)})])
  db=connection
  book=snapshot
 }catch{
  expired=true
  connection?.close()
  db=null
 }finally{clearTimeout(timer)}
}
await init()
async function update(items,preferred=book.preferred){
 if(!db)throw Error("浏览器禁止本地存储，请选择仅本次使用。")
 const next={items,preferred:items.some(x=>x.id===preferred)?preferred:items[0]?.id||"",revision:book.revision+1}
 await new Promise((resolve,reject)=>{
  const tx=db.transaction("vault","readwrite"),store=tx.objectStore("vault")
  let stale=false
  const old=store.get("profiles")
  old.onsuccess=()=>{
   if((old.result?.revision||0)!==book.revision){stale=true;tx.abort();return}
   store.put(next,"profiles")
  }
  tx.oncomplete=resolve
  tx.onabort=()=>reject(Error(stale?"其他标签页已更改配置，请先下载稿件，再刷新页面。":"浏览器无法写入，请检查本机存储权限。"))
 })
 book=next
}
const all=()=>[...book.items,...temporary]
const byId=id=>all().find(x=>x.id===id)
// Keep the original model in the encrypted record until the owner saves an edit.
const flash=x=>x.provider==="deepseek"&&["deepseek-chat","deepseek-v4-flash"].includes(x.model)
const activeModel=x=>flash(x)?"deepseek-flash":x.model
const displayModel=x=>x.provider==="deepseek"&&x.model==="deepseek-reasoner"?"deepseek-flash（思考模式）":activeModel(x)
const label=x=>x.name+" · "+providers[x.provider][0]+" / "+displayModel(x)
const aad=x=>enc.encode(JSON.stringify([x.id,x.provider,x.model,x.name]))
async function protect(x,key){
 const handle=await crypto.subtle.generateKey({name:"AES-GCM",length:256},false,["encrypt","decrypt"])
 const iv=crypto.getRandomValues(new Uint8Array(12))
 const cipher=await crypto.subtle.encrypt({name:"AES-GCM",iv,additionalData:aad(x)},handle,enc.encode(key))
 return {...x,handle,iv,cipher}
}
async function unlock(x){
 if(x.temp)return x.key
 try{
  const plain=await crypto.subtle.decrypt({name:"AES-GCM",iv:x.iv,additionalData:aad(x)},x.handle,x.cipher)
  return new TextDecoder().decode(plain)
 }catch{throw Error("无法读取这条密钥，请在 API 管理中编辑并重新填写。")}
}
async function patch(x,changes){
 if(x.temp){Object.assign(x,changes);return}
 await update(book.items.map(row=>row.id===x.id?{...row,...changes}:row))
}
export const labId="lab05:qwen3.5-9b"
export const lab4="local:qwen4-35b-a3b"
export const isLab=id=>id===labId||id===lab4
export const labName="课题组本地大模型"
export const labModel=id=>id===lab4?"Qwen4-35B-A3B":"Qwen3.5-9B"
export function manager({esc,bind,go,model,status}){
 function remember(){
  if(location.pathname==="/api-settings")return
  back=location.pathname
  task=$("taskProfile")?.dataset.task??null
 }
 function picker(i){
  // Proofreading always starts with the lab gateway. An API preference for
  // writing must never silently route a manuscript to an external provider.
  const lab=i===2
  const current=lab?null:byId(choices[i])||byId(book.preferred)||all()[0]
  const options=all().map(x=>'<option value="'+esc(x.id)+'" '+(x===current?'selected':'')+'>'+esc(label(x))+(lab?'（外部 API）':x.id===book.preferred?'（默认）':x.temp?'（临时）':'')+'</option>').join("")
  const local=lab?'<option value="'+labId+'" selected>'+labName+' · '+labModel(labId)+'（默认）</option><option value="'+lab4+'">'+labName+' · '+labModel(lab4)+'</option>':''
  return '<div class="api-picker"><label for="taskProfile">'+(lab?'本次校对使用的模型':'本次 AI 任务使用的 API')+'</label><a href="/api-settings">'+(all().length?'管理配置':'＋ 添加 API')+'</a><select id="taskProfile" autocomplete="off" data-task="'+i+'" '+(current||lab?'':'disabled')+'>'+local+(options||(!lab?'<option value="">尚未添加配置</option>':''))+'</select></div>'
 }
 document.addEventListener("change",e=>{
  if(e.target.id==="taskProfile"&&e.target.dataset.task!=="2")choices[e.target.dataset.task]=e.target.value
 })
 async function config(id){
  const select=$("taskProfile"),x=byId(id??select?.value)
  if(!x)throw Error("请先点击「添加 API」保存一套配置。")
  if(select)select.disabled=true
  if(select)delete choices[select.dataset.task]
  try{
   const key=await unlock(x)
   await patch(x,{used:Date.now()})
   return {provider:x.provider,model:activeModel(x),key}
  }catch(e){if(select)select.disabled=false;throw e}
 }
 function render(edit=null,msg=""){
  const list=all(),draft=edit||{provider:"deepseek",model:providers.deepseek[1]}
  const testing="测试连接会发送一次简短请求，可能计费。"
  const card=(x,i)=>'<article class="api-card"><div class="api-title"><h3>'+esc(x.name)+'</h3>'+
    (book.preferred===x.id?'<span>默认</span>':x.temp?'<span>本次会话</span>':'')+
    '</div><p>'+esc(providers[x.provider][0]+' / '+displayModel(x))+'　•••• '+esc(x.hint)+'</p>'+
    (displayModel(x)!==x.model?'<small>已兼容旧模型名 '+esc(x.model)+'，原密钥可继续使用。</small><br>':'')+
    '<small>'+(x.tested?(x.passed?'测试成功':'测试失败')+' · '+date(x.tested):'未测试')+
    '<br>最近调用　'+(x.used?date(x.used):'暂无')+'</small>'+
    (x.tested&&!x.passed?'<p class="api-error" role="status">'+esc(x.reason||"请重新测试以查看具体原因。")+'</p>':'')+
    '<div class="actions"><button id="use'+i+'">'+(task==="2"?"返回校对页选择":"使用此配置")+'</button>'+
    (!x.temp&&x.id!==book.preferred?'<button id="default'+i+'">设为默认</button>':'')+
    '<button id="test'+i+'">测试连接</button><button id="edit'+i+'">编辑</button><button class="danger" id="delete'+i+'">删除</button></div></article>'
  $("main").innerHTML='<div class="num">SCIWEAVER　/　个人设置</div><h1>API 管理</h1>'+
   '<p>创作和排版使用默认 API。稿件校对和复审默认使用课题组 Qwen，发送前强制加密。如需外部 API，请在校对页单独选择。仅当前浏览器和当前域名可用，不同步到其他设备。</p>'+
   '<a href="'+esc(back)+'">← 返回'+(task===null?'工作台':'当前任务')+'</a><div id="status" role="status"></div>'+
   '<div class="api-grid"><section class="panel"><h2>'+(edit?'编辑配置':'新增配置')+'</h2>'+
   '<label>配置名称<input id="profileName" maxlength="40" placeholder="例如，文献初稿" value="'+esc(draft.name)+'"></label>'+
   '<label>服务商<select id="provider">'+Object.entries(providers).map(([k,v])=>'<option value="'+k+'" '+(k===draft.provider?'selected':'')+'>'+v[0]+'</option>').join("")+'</select></label>'+
   '<div id="openaiHelp" '+(draft.provider==="openai"?"":"hidden")+'>使用自己的 <a href="https://platform.openai.com/api-keys" target="_blank" rel="noopener noreferrer">OpenAI API Key</a>。API 单独计费，ChatGPT 订阅不抵扣本次调用。可填写账户可用的 Chat Completions 模型，例如 gpt-5.4-mini。请勿填写 ChatGPT 密码。</div>'+
   '<label>模型名称<input id="model" maxlength="128" value="'+esc(activeModel(draft))+'"></label>'+
   '<label>个人 API Key<input type="password" autocomplete="off" spellcheck="false" id="key" maxlength="512" placeholder="'+(edit?'留空保留原密钥':'粘贴服务商提供的密钥')+'"></label>'+
   '<small>本机保存会加密密钥。能使用此浏览器配置文件的人也能调用它，共用设备请选择仅本次使用。'+testing+'</small>'+
   '<div class="actions"><button class="primary" id="saveProfile">'+(edit&&!edit.temp?'保存修改':'保存到本机')+'</button>'+
   (!edit||edit.temp?'<button id="sessionProfile">仅本次使用</button>':'')+
   '<button id="test">测试连接</button>'+(edit?'<button id="cancel">取消</button>':'')+'</div><div id="feedback" role="status"></div></section>'+
   '<section class="panel"><h2>配置记录 · '+list.length+'</h2>'+
   (list.map(card).join("")||'<p class="note">还没有配置。第一条保存到本机的配置会自动设为默认。</p>')+'</section></div>'
  status(msg||(!db?"本机配置暂时无法读取。可临时使用，或关闭其他工作台标签后刷新重试。":""))
  let tested=null
  $("provider").onchange=()=>{
   $("openaiHelp").hidden=$("provider").value!=="openai"
   $("model").value=providers[$("provider").value][1]
   $("key").value=""
   $("key").placeholder=edit&&edit.provider===$("provider").value?"留空保留原密钥":"请填写所选服务商的密钥"
  }
  for(const k of ["model","provider","key"])$(k).oninput=()=>{tested=null;$("feedback").textContent=""}
  const values=async()=>{
   const provider=$("provider").value,model=$("model").value.trim()
   const key=$("key").value.trim()||(edit?.provider===provider?await unlock(edit):"")
   if(!model||!key)throw Error("请填写模型名称和对应服务商的密钥。")
   return {provider,model,key}
  }
  const probe=async c=>{await model(c,"只回复 OK","测试")}
  bind("test",async()=>{
   const c=await values()
   $("feedback").textContent="正在测试…"
   try{await probe(c);tested={...c,at:Date.now()};$("feedback").textContent="连接成功，可保存配置。"}
   catch(e){tested=null;$("feedback").textContent="测试失败，"+e.message;throw e}
  })
  const save=async temp=>{
   const {provider,model,key}=await values()
   const name=$("profileName").value.trim()||providers[provider][0]+" · "+model
   if(all().some(x=>x.id!==edit?.id&&x.name===name))throw Error("配置名称重复，请换一个便于识别的名称。")
   const x={provider,model,name,id:edit?.id||crypto.randomUUID(),hint:key.length>8?key.slice(-4):"",used:edit?.used}
   if(tested&&tested.provider===provider&&tested.model===model&&tested.key===key)Object.assign(x,{tested:tested.at,passed:true})
   else if(edit&&edit.provider===provider&&edit.model===model&&!$("key").value.trim())Object.assign(x,{tested:edit.tested,passed:edit.passed,reason:edit.reason})
   if(!temp){
    const secured=await protect(x,key)
    await update([secured,...book.items.filter(y=>y.id!==x.id)])
   }
   temporary=temporary.filter(y=>y.id!==x.id)
   if(temp)temporary.unshift({...x,key,temp:true})
   if(task!==null&&task!=="2")choices[task]=x.id
   render(null,(temp?"已临时添加":"已保存")+"「"+name+"」"+(task===null?"。":task==="2"?"。如需使用，请返回校对页选择。":"，返回任务后将使用此配置。"))
  }
  bind("saveProfile",()=>save(false))
  bind("sessionProfile",()=>save(true))
  bind("cancel",()=>render())
  list.forEach((x,i)=>{
   bind("edit"+i,()=>{render(x);$("profileName").focus()})
   bind("use"+i,()=>{if(task!=="2")choices[task??0]=x.id;go(task===null?"/writer":back)})
   bind("default"+i,async()=>{await update(book.items,x.id);choices={};render(null,"已设为默认配置。")})
   bind("delete"+i,async()=>{
    if(!confirm("删除「"+x.name+"」及其密钥？"))return
    if(x.temp)temporary=temporary.filter(y=>y.id!==x.id)
    else await update(book.items.filter(y=>y.id!==x.id))
    render(null,"已删除该配置。")
   })
   bind("test"+i,async()=>{
    status("正在测试 "+x.name+"…")
    let reason=""
    try{await probe({provider:x.provider,model:activeModel(x),key:await unlock(x)})}
    catch(e){reason=e.message||"请求失败，请稍后重试。"}
    await patch(x,{tested:Date.now(),passed:!reason,reason})
    render(null,reason?"测试失败，"+reason:"连接成功。")
   })
  })
 }
 return {remember,render,picker,config}
}
