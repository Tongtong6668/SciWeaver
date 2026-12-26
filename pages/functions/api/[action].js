const enc=new TextEncoder()
const models={openai:"https://api.openai.com/v1/chat/completions",deepseek:"https://api.deepseek.com/chat/completions",qwen:"https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"}
// Avoid forwarding upstream error bodies, which may echo the API key.
function modelError(status){
 const reason={
  400:"请求参数或模型名称不正确，请核对服务商和模型。",
  401:"密钥认证失败，请确认使用该服务商的完整 API Key。",
  402:"账户余额不足，请到服务商平台查看 API 余额。",
  403:"没有访问权限，请检查账户权限和服务区域。",
  404:"找不到模型或接口，请核对模型名称和访问权限。",
  408:"请求超时，请稍后重试。",
  413:"内容过长，请缩短输入。",
  422:"模型参数无效，请核对模型名称。",
  429:"请求过于频繁或配额已用尽，请稍后重试或检查额度。",
  504:"模型服务响应超时，请稍后重试。"
 }[status]||(status>=500?"模型服务暂时不可用，请稍后重试。":status>=300&&status<400?"服务商要求跳转，已停止请求以保护密钥。":"服务商拒绝了请求，请核对配置。")
 return "模型服务返回 "+status+"，"+reason
}
const recent=new Map()
function limited(key,limit){
 const now=Date.now()
 if(recent.size>5000)for(const [k,v] of recent)if(v.end<now)recent.delete(k)
 let v=recent.get(key)
 if(!v||v.end<now)recent.set(key,v={end:now+60000,n:0})
 return ++v.n>limit
}
async function bounded(stream,limit){
 if(!stream)throw Error()
 const reader=stream.getReader(),decoder=new TextDecoder()
 let s=""
 for(;;){
  const {value,done}=await reader.read()
  if(done)return JSON.parse(s+decoder.decode())
  if((limit-=value.length)<0){await reader.cancel();throw Error()}
  s+=decoder.decode(value,{stream:true})
 }
}
export async function onRequest({request:r,env,params}){
 const send=(data,status=200,headers={})=>Response.json(data,{status,headers:{"Cache-Control":"private,no-store","X-Content-Type-Options":"nosniff",...headers}})
 const fail=(s,msg)=>send({error:msg},s)
 if(r.method!=="POST"||r.headers.get("origin")!==new URL(r.url).origin||r.headers.get("content-type")!=="application/json")return fail(403,"请求来源无效")
 const a=params.action,ip=r.headers.get("cf-connecting-ip")||"local"
 if(limited(a+":"+ip,a==="login"?6:90))return fail(429,"操作过于频繁，请稍后再试")
 let d
 try{d=await bounded(r.body,a==="figure"?3600000:220000);if(!d||typeof d!=="object")throw Error()}catch{return fail(400,"输入无效或过长")}
 try{
 if(["login","session","logout"].includes(a)){
  const cookie=value=>({"Set-Cookie":"__Host-Sci="+value+"; Max-Age="+(value?28800:0)+"; Secure; HttpOnly; SameSite=Strict; Path=/"})
  if(a==="logout")return send({},200,cookie(""))
  const emails=(env.ADMIN_EMAILS||"").toLowerCase().split(",").map(x=>x.trim()).filter(Boolean)
  if(!emails.length||!(env.ADMIN_PASSWORD?.length>=12)||!(env.SESSION_SECRET?.length>=32))return fail(503,"管理员入口尚未在 Cloudflare 设置私密配置")
  const key=await crypto.subtle.importKey("raw",enc.encode(env.SESSION_SECRET),{name:"HMAC",hash:"SHA-256"},false,["sign","verify"])
  const sig=async x=>new Uint8Array(await crypto.subtle.sign("HMAC",key,enc.encode(x)))
  const message=x=>JSON.stringify([x,env.ADMIN_PASSWORD,emails])
  if(a==="login"){
    if(typeof d.password!=="string"||d.password.length>256||!await crypto.subtle.verify("HMAC",key,await sig(env.ADMIN_PASSWORD),enc.encode(d.password))||!emails.includes(String(d.email).trim().toLowerCase()))return fail(401,"邮箱或密码不正确")
    const id=(Date.now()+28800000)+"."+crypto.randomUUID()
    return send({},200,cookie(id+"."+btoa(String.fromCharCode(...await sig(message(id))))))
  }
  const token=(r.headers.get("cookie")||"").match(/(?:^|; *)__Host-Sci=([\w.-]+\.[A-Za-z0-9+/=]+)/)?.[1]||""
  const [exp,nonce,mac]=token.split(".")
  if(!(Number(exp)>Date.now())||!mac||!await crypto.subtle.verify("HMAC",key,Uint8Array.from(atob(mac),x=>x.charCodeAt(0)),enc.encode(message(exp+"."+nonce))))return fail(401,"请登录")
  return send({credits:env.PUBLICATION_CREDITS||""})
 }
 if(a==="search"){
  if(typeof d.q!=="string"||!d.q.trim()||d.q.length>200)return fail(400,"请缩短检索词")
  const u=new URL("https://www.ebi.ac.uk/europepmc/webservices/rest/search")
  u.search=new URLSearchParams({query:"("+d.q+") AND HAS_ABSTRACT:Y AND SRC:MED",format:"json",resultType:"core",pageSize:6})
  const res=await fetch(u,{redirect:"manual",signal:AbortSignal.timeout(20000)})
  if(!res.ok)throw Error()
  const data=await bounded(res.body,1800000)
  return send(data.resultList.result.filter(x=>x.abstractText&&x.title&&/^\d+$/.test(x.pmid)&&!/retract/i.test(x.title+JSON.stringify(x.pubTypeList))).map(x=>({id:x.pmid,title:x.title,year:x.pubYear,journal:x.journalTitle,abstract:x.abstractText.slice(0,2000)})))
 }
 if(a==="model"||a==="figure"){
  if(typeof d.provider!=="string"||!Object.hasOwn(models,d.provider)||!["model","system","text","key"].every(k=>typeof d[k]==="string"&&d[k].trim())||d.key.length>512||d.model.length>128)return fail(400,"请检查模型设置")
  if(/[^!-~]/.test(d.key))return fail(400,"密钥含空格或特殊字符，请只粘贴 API Key，不要添加 Bearer 前缀。")
  const payload={model:d.model.trim(),messages:[{role:"system",content:d.system},{role:"user",content:d.text}]}
  if(a==="figure"){
   // One browser-rasterized image, never an external URL or an arbitrary content block.
   const data=d.image
   if(typeof data!=="string"||data.length>3200000||!/^data:image\/(png|jpeg);base64,/.test(data)||
      d.system.length>14000||d.text.length>180000)return fail(400,"图文内容无效或过大，请压缩图片后重试。")
   const bytes=data.slice(data.indexOf(",")+1)
   if(!bytes.length||bytes.length%4||/[^A-Za-z0-9+/=]/.test(bytes)||/=/.test(bytes.slice(0,-2))||
      (data.startsWith("data:image/png;")?!bytes.startsWith("iVBORw0KGgo"):!bytes.startsWith("/9j/")))
    return fail(400,"只接受本机转换的 PNG 或 JPEG 图片。")
   const image_url={url:data}
   if(d.provider==="openai")image_url.detail="high"
   payload.messages[1].content=[{type:"text",text:d.text},{type:"image_url",image_url}]
  }
  if(d.provider==="deepseek"){
   const old=payload.model
   if(["deepseek-chat","deepseek-reasoner","deepseek-v4-flash"].includes(old))payload.model="deepseek-flash"
   if(payload.model==="deepseek-flash")payload.thinking={type:old==="deepseek-reasoner"?"enabled":"disabled"}
  }
  // Use manual on Workers and reject all 3xx without forwarding credentials.
  const res=await fetch(models[d.provider],{method:"POST",redirect:"manual",signal:AbortSignal.timeout(110000),headers:{"Content-Type":"application/json",Authorization:"Bearer "+d.key},body:JSON.stringify(payload)})
  if(!res.ok)return fail(424,a==="figure"&&[400,415,422].includes(res.status)?
   "未能审阅图片（"+res.status+"）。请检查模型是否支持看图和图片格式。":modelError(res.status))
  const data=await bounded(res.body,2000000),choice=data.choices?.[0]
  if(typeof choice?.message?.content!=="string"||!choice.message.content.trim()||choice.finish_reason==="length")return fail(424,"模型未完整返回，请缩短输入")
  return send({text:choice.message.content})
 }
 return fail(404,"无此接口")
 }catch(e){
  if(a==="model"||a==="figure"||a==="search"){
   const service=a==="search"?"文献检索服务":"模型服务"
   return fail(424,service+(/^(TimeoutError|AbortError)$/.test(e?.name)?"响应超时，请稍后重试。":"连接失败或响应异常，请稍后重试。"))
  }
  return fail(500,"服务暂时不可用，请稍后再试")
 }
}
