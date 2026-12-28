// Only the team origin handles passwords, activation, sessions and history.
// An inactive homepage, a cloud model or a local-only review loads no frame.
const team="https://team-sci.weitu888.top"
let chat,authenticated=false
window.addEventListener("message",event=>{
 if(chat&&event.origin===team&&event.source===chat.querySelector("iframe").contentWindow)
  authenticated=event.data?.type==="sw-chat-ready"
})

const modelSpecs=`<dl class="chat-specs" aria-label="模型与对话参数">
 <div><dt>上下文窗口</dt><dd>32,768 tokens</dd></div>
 <div><dt>单次输出上限</dt><dd>4,096 tokens</dd></div>
 <div><dt>历史对话</dt><dd>最多 8 轮</dd></div>
 <div><dt>输入上限（含历史）</dt><dd>12,000 字符</dd></div>
</dl>`

export function showChat(main,title){
 main.innerHTML='<div class="chat-heading"><h1><button id="chatInfo" type="button" aria-haspopup="dialog" aria-controls="chatDetails" title="查看模型参数和隐私说明">'+
  '<span>模型说明</span><svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true"><path d="m4 6 4 4 4-4" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg></button></h1>'+
  '<div class="chat-tools"><span class="chat-security" title="对话和校对内容经浏览器加密后发送。"><svg class="proof-lock" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" aria-hidden="true"><rect x="4" y="10" width="16" height="11" rx="3"/><path d="M7 10V7a5 5 0 0 1 10 0v3M12 14v3"/></svg>强制加密</span>'+
  '<a class="open-chat" href="'+team+'/portal/chat" target="_blank" rel="noopener noreferrer" referrerpolicy="no-referrer">新窗口打开 ↗</a>'+
  '<a href="/proofread">去校对稿件 →</a></div></div>'+
  '<dialog id="chatDetails" aria-labelledby="chatDetailsTitle"><div><h2 id="chatDetailsTitle">'+title+'</h2><button type="button" aria-label="关闭模型说明">关闭</button></div>'+
  '<p>自由对话可切换 Qwen3.5-9B 或 Qwen4-35B-A3B，切换后保留当前对话上下文。稿件校对可单独选择模型。</p>'+modelSpecs+'<p>内容在浏览器加密，经 Cloudflare 转发至服务器处理。</p>'+
  '<button type="button" class="chat-reset">清空会话</button></dialog>'
 const details=main.querySelector("#chatDetails")
 main.querySelector("#chatInfo").onclick=()=>details.showModal()
 details.querySelector("button").onclick=()=>details.close()
 details.querySelector(".chat-reset").onclick=()=>document.getElementById("reset").click()
 details.addEventListener("click",e=>{
  if(e.target===details){
   const r=details.getBoundingClientRect()
   if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)details.close()
  }
 })
 if(!chat){
  chat=document.createElement("section")
  chat.id="labChat"
  chat.setAttribute("aria-label",title)
  chat.innerHTML='<iframe title="'+title+' · 自由对话" allow="clipboard-write" referrerpolicy="no-referrer" src="'+team+'/portal/chat"></iframe>'
  main.after(chat)
 }else if(!authenticated){const frame=chat.querySelector("iframe");frame.src=team+"/portal/chat"}
 chat.hidden=false
}
export function hideChat(){if(chat)chat.hidden=true}

export async function labReview(r,include,status,short=false,engine="q35"){
 const name=engine==="q4"?"Qwen4-35B-A3B":"Qwen3.5-9B"
 if(r.paused)throw Error("前置核对尚未通过。")
 if(!window.isSecureContext||!globalThis.crypto?.subtle)throw Error("当前浏览器不支持安全加密，稿件未发送。")
 const used=new Set(Array.from(r.text.matchAll(/【插图(\d+)】/g),x=>Number(x[1])))
 // Never spread the draft, the report, API configuration or supplemental
 // documents across origins. Only referenced, selected pictures may leave.
 const media=r.media?{tables:r.media.tables||[],pictures:(r.media.pictures||[]).map((uri,i)=>include&&used.has(i+1)?uri:"")}:null
 const privacy=r.privacy===true
 const packet={engine,text:r.text,media,reviewImages:!!include,short,privacy,rows:r.rows,
  checks:(r.checks||[]).map(({name,state})=>({name,state}))}
 const dialog=document.createElement("dialog")
 dialog.className="lab-login"
 dialog.setAttribute("aria-label","登录后使用课题组本地大模型")
 dialog.innerHTML='<div><strong>课题组本地大模型</strong><button type="button">取消</button></div><small>登录成功后将继续本次校对。取消将保留你的原稿。</small><iframe title="登录或注册 SciWeaver" referrerpolicy="no-referrer"></iframe>'
 const frame=dialog.querySelector("iframe")
 const events=new AbortController()
 let port,show,timeout,ticker
 status("正在确认服务器登录状态…")
 try{
  const result=await new Promise((resolve,reject)=>{
   const cancel=()=>reject(Object.assign(Error("已取消登录，稿件未发送。"),{cancelled:true}))
   dialog.oncancel=cancel
   dialog.querySelector("button").onclick=cancel
   const ready=event=>{
    if(event.origin!==team||event.source!==frame.contentWindow||event.data?.type!=="sw-proof-ready"||event.ports.length!==1||port)return
    port=event.ports[0]
    if(engine==="q4"&&event.data.dual!==true){
     reject(Error("当前服务器尚不支持 Qwen4，稿件未发送。请刷新或切换到 Qwen3.5-9B。"))
     return
    }
    if(event.data.sealed!==true||(privacy&&event.data.privacy!==true)){
     reject(Error("工作台尚未启用所需的内容加密或隐私保护，稿件未发送。请刷新工作台和本页后重试。"))
     return
    }
    clearTimeout(show)
    dialog.close()
    clearTimeout(timeout)
    const start=Date.now()
    let step=privacy?"正在加密提交 · 隐私模式":"正在加密提交给服务器"
    const update=()=>status(name+" · "+step+" · 已用 "+Math.floor((Date.now()-start)/1000)+" 秒")
    update()
    ticker=setInterval(update,1000)
    const reset=()=>{
     clearTimeout(timeout)
     timeout=setTimeout(()=>reject(Error(privacy?"服务器长时间没有响应，请稍后重试。":"服务器长时间没有响应，请在课题组历史记录中核对任务。")),1100000)
    }
    reset()
    port.onmessage=({data})=>{
     if(data?.error)return reject(Error(data.error))
     if(data?.message){step=data.message;update();reset();return}
     if(!data?.result?.aiRun)return reject(Error("未收到有效的本地模型结果。"))
     if(data.result.privacy!==privacy||(privacy&&data.result.saved!==false))return reject(Error("未能确认校对的隐私设置，请联系管理员。"))
     resolve(data.result)
    }
    port.onmessageerror=()=>reject(Error("无法读取本次校对响应。"))
    try{port.postMessage(packet)}catch{reject(Error("本次稿件无法传输，请核对格式。"))}
   }
   window.addEventListener("message",ready,{signal:events.signal})
   timeout=setTimeout(()=>reject(Error("登录等待超时，未发送稿件。请稍后重试。")),300000)
   show=setTimeout(()=>{if(!port)dialog.showModal()},600)
   frame.src=team+"/portal/proof"
   document.body.append(dialog)
  })
  if(engine==="q4"&&result.aiRun.model!==name)throw Error("本次校对模型未确认，请刷新后重试。")
  r.aiRun={...result.aiRun,model:name}
  r.reviewImages=include
  r.labSaved=result.saved
  r.reviewTime=result.reviewTime
  if(!r.aiRun.error){
   r.short=result.short
   r.ai=result.ai
   r.audit=result.audit
   r.decisions=Object.fromEntries(Object.entries(r.decisions||{}).filter(([n])=>n<r.rows.length))
  }
 }finally{
  events.abort()
  port?.close()
  clearTimeout(show);clearTimeout(timeout);clearInterval(ticker)
  dialog.remove()
 }
}
