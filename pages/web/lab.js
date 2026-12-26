// Only the team origin handles passwords, activation, sessions and history.
// An inactive homepage, a cloud model or a local-only review loads no frame.
const team="https://team-sci.weitu888.top"
let chat,authenticated=false
window.addEventListener("message",event=>{
 if(chat&&event.origin===team&&event.source===chat.querySelector("iframe").contentWindow)
  authenticated=event.data?.type==="sw-chat-ready"
})

export function showChat(main,title){
 main.innerHTML='<div class="chat-heading"><div><div class="num">自由对话　 /　LAB05</div><h1>'+title+'</h1></div><a href="/proofread">去校对稿件 →</a></div>'
 if(!chat){
  chat=document.createElement("section")
  chat.id="labChat"
  chat.setAttribute("aria-label",title)
  chat.innerHTML='<iframe title="'+title+' · 自由对话" allow="clipboard-write" referrerpolicy="no-referrer" src="'+team+'/portal/chat"></iframe><div class="lab-help"><small>注册后即可使用，无需个人 API Key。请先将资料脱敏。</small><a rel="noopener noreferrer" target="_blank" href="'+team+'/portal/chat">在新窗口打开 ↗</a></div>'
  main.after(chat)
 }else if(!authenticated){const frame=chat.querySelector("iframe");frame.src=team+"/portal/chat"}
 chat.hidden=false
}
export function hideChat(){if(chat)chat.hidden=true}

export async function labReview(r,include,status,short=false){
 if(r.paused)throw Error("前置核对尚未通过。")
 const used=new Set(Array.from(r.text.matchAll(/【插图(\d+)】/g),x=>Number(x[1])))
 // Never spread the draft, the report, API configuration or supplemental
 // documents across origins. Only referenced, selected pictures may leave.
 const media=r.media?{tables:r.media.tables||[],pictures:(r.media.pictures||[]).map((uri,i)=>include&&used.has(i+1)?uri:"")}:null
 const packet={text:r.text,media,reviewImages:!!include,short,rows:r.rows,
  checks:(r.checks||[]).map(({name,state})=>({name,state}))}
 const dialog=document.createElement("dialog")
 dialog.className="lab-login"
 dialog.setAttribute("aria-label","登录后使用课题组本地大模型")
 dialog.innerHTML='<div><strong>课题组本地大模型</strong><button type="button">取消</button></div><small>登录成功后将继续本次校对。取消将保留你的原稿。</small><iframe title="登录或注册 SciWeaver" referrerpolicy="no-referrer"></iframe>'
 const frame=dialog.querySelector("iframe")
 const events=new AbortController()
 let port,show,timeout,ticker
 status("正在确认 lab05 登录状态…")
 try{
  const result=await new Promise((resolve,reject)=>{
   const cancel=()=>reject(Object.assign(Error("已取消登录，稿件未发送。"),{cancelled:true}))
   dialog.oncancel=cancel
   dialog.querySelector("button").onclick=cancel
   const ready=event=>{
    if(event.origin!==team||event.source!==frame.contentWindow||event.data?.type!=="sw-proof-ready"||event.ports.length!==1||port)return
    port=event.ports[0]
    clearTimeout(show)
    dialog.close()
    clearTimeout(timeout)
    const start=Date.now()
    let step="正在提交给 lab05"
    const update=()=>status("Qwen3.5-9B · "+step+" · 已用 "+Math.floor((Date.now()-start)/1000)+" 秒")
    update()
    ticker=setInterval(update,1000)
    const reset=()=>{
     clearTimeout(timeout)
     timeout=setTimeout(()=>reject(Error("lab05 长时间没有响应，请在课题组历史记录中核对任务。")),1100000)
    }
    reset()
    port.onmessage=({data})=>{
     if(data?.error)return reject(Error(data.error))
     if(data?.message){step=data.message;update();reset();return}
     if(!data?.result?.aiRun)return reject(Error("未收到有效的本地模型结果。"))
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
  r.aiRun={...result.aiRun,model:"Qwen3.5-9B"}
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
