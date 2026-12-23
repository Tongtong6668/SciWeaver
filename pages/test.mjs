import {createServer} from "node:http"
import {readFileSync,existsSync} from "node:fs"
import {chromium} from "playwright-core"
import {onRequest} from "./functions/api/[action].js"
import assert from "node:assert/strict"
const origin="http://127.0.0.1:18764"
const env={ADMIN_EMAILS:"editor@example.invalid",ADMIN_PASSWORD:crypto.randomUUID(),SESSION_SECRET:crypto.randomUUID(),PUBLICATION_CREDITS:"排版｜示例"}
const query=async(action,d={},cookie="",source=origin)=>onRequest({request:new Request(origin+"/api/"+action,{method:"POST",body:JSON.stringify(d),headers:{origin:source,"content-type":"application/json",cookie}}),env,params:{action}})
const creds={email:env.ADMIN_EMAILS,password:env.ADMIN_PASSWORD}
assert.equal((await query("login",creds,"","https://example.invalid")).status,403)
assert.equal((await query("login",{...creds,password:"no"})).status,401)
const cookie=(await query("login",creds)).headers.get("set-cookie").split(";")[0]
assert.equal((await query("session",{},cookie)).status,200)
assert.equal((await query("session")).status,401)
assert.match((await query("logout")).headers.get("set-cookie"),/Max-Age=0/)
assert.equal((await query("model",{provider:"https://invalid"})).status,400)
console.log("Auth and validation OK")
// The deployed Workers date rejects redirect: "error". Reject instead of following redirects.
const originalFetch=globalThis.fetch
try{
 const demo={provider:"deepseek",model:"deepseek-chat",key:"demo-secret",text:"测试",system:"OK"}
 let body,code=200
 globalThis.fetch=async(url,opts)=>{
  assert.equal(opts.redirect,"manual")
  if(String(url).startsWith("https://www.ebi.ac.uk/"))return Response.json({resultList:{result:[]}})
  body=JSON.parse(opts.body)
  if(code!==200)return new Response(demo.key,{status:code})
  return Response.json({choices:[{message:{content:"OK"}}]})
 }
 assert.equal((await query("search",{q:"test"})).status,200)
 for(const [name,thinking] of [["deepseek-chat","disabled"],["deepseek-reasoner","enabled"],["deepseek-flash","disabled"]]){
  assert.equal((await (await query("model",{...demo,model:name})).json()).text,"OK")
  assert.equal(body.model,"deepseek-flash")
  assert.equal(body.thinking.type,thinking)
 }
 for(const provider of ["qwen","openai"]){
  assert.equal((await query("model",{...demo,provider})).status,200)
  assert.equal(body.model,demo.model)
  assert(!body.thinking)
 }
 for(const [n,reason] of [[307,"跳转"],[401,"认证"],[402,"余额"],[404,"模型"],[429,"频繁"],[503,"暂时"]]){
  code=n
  const r=await query("model",demo)
  assert.equal(r.status,424)
  const error=(await r.json()).error
  assert(error.includes(String(n))&&error.includes(reason)&&!error.includes(demo.key))
 }
}finally{globalThis.fetch=originalFetch}
console.log("Workers redirects, model aliases and safe errors OK")
const calls=[]
const replies=['[{"query":"topic test"}]','{"claims":[{"claim":"示例证据","reference_index":1}]}','{"sections":[{"heading":"示例大纲"}]}',"# 示例 [1]",'{"verdict":"pass","issues":[],"citation_check":{"missing":[]}}']
const server=createServer(async(req,res)=>{
 if(req.url.startsWith("/api/")){
  let body="";for await(const chunk of req)body+=chunk
  const action=req.url.split("/").pop()
  if(action==="model"){
   const c=JSON.parse(body)
   calls.push(c)
   const text=c.text==="测试"?"OK":replies.length?replies.shift():c.provider==="openai"?"排版反馈":'{"issues":[]}'
   return res.end(JSON.stringify({text}))
  }
  if(action==="search")return res.end(JSON.stringify([{title:"One",id:"1"},{title:"Two",id:"2"}]))
  const response=await query(action,JSON.parse(body),req.headers.cookie)
  res.writeHead(response.status,Object.fromEntries(response.headers));res.end(await response.text());return
 }
 const f="dist"+new URL(req.url,origin).pathname
 const file=req.url.includes(".")&&existsSync(f)?f:"dist/index.html"
 res.setHeader("content-type",({js:"text/javascript",mjs:"text/javascript",wasm:"application/wasm",html:"text/html",json:"application/json"})[file.split(".").pop()]||"application/octet-stream")
 res.setHeader("Content-Security-Policy",readFileSync("web/_headers","utf8").split("Content-Security-Policy: ")[1].trim())
 res.end(readFileSync(file))
})
server.listen(18764,"127.0.0.1")
let browser
try{
 browser=await chromium.launch({executablePath:process.env.CHROME_PATH})
 const page=await browser.newPage()
 page.setDefaultTimeout(18000)
 page.on("pageerror",e=>console.log(e.message))
 page.on("console",m=>{if(m.type()==="error")console.log(m.text().slice(0,200))})
 const click=id=>page.click("#"+id)
 const link=name=>page.locator('#nav a[href="/'+name+'"]').click()
 try{
 // Simulate a returning browser with previous unversioned scripts cached.
 const stale=[]
 await page.route(/\/(app|profiles|zip|engine)\.js$|\/style\.css$/,route=>{
  stale.push(route.request().url())
  return route.fulfill({contentType:"application/javascript",body:'document.getElementById("provider").onchange=()=>{}'})
 })
 const delayed=await browser.newPage()
 await delayed.addInitScript(()=>{IDBFactory.prototype.open=()=>({})})
 await delayed.goto(origin+"/api-settings")
 await delayed.waitForSelector("#sessionProfile",{timeout:6000})
 assert.match(await delayed.innerText("#status"),/暂时无法读取/)
 await delayed.click('#nav a[href="/layout"]')
 await delayed.waitForSelector("#text")
 await delayed.close()
 console.log("Blocked storage fallback OK")
 await page.goto(origin)
 await page.waitForSelector(".card")
 await link("layout")
 await page.fill("#text","# 示例标题\n作者甲\n摘要：目的：检查。\n关键词：示例；测试；标题")
 await click("run")
 await page.waitForSelector("#preview")
 assert.match(await page.innerText("#preview"),/示例标题/)
 console.log("publication OK")
 await click("to2")
 await page.selectOption("#ethics","缺失或不匹配")
 await click("run")
 await page.waitForSelector(".issue")
 assert.match(await page.innerText("main"),/已暂停/)
 await link("proofread")
 await page.selectOption("#ethics","未核验")
 await click("run")
 await page.waitForSelector("#review")
 const dl=page.waitForEvent("download")
 await click("word")
 const path=await (await dl).path()
 assert.equal(readFileSync(path).subarray(0,2).toString(),"PK")
 await link("layout")
 await page.setInputFiles("#file",{name:"test.docx",mimeType:"application/octet-stream",buffer:readFileSync(path)})
 await page.getByText("导入成功").waitFor()
 console.log("proof and docx OK")
 await link("writer")
 assert.equal(await page.inputValue("#size"),"中篇")
 const writingRules=readFileSync("../sciweaver/llm/prompts.py","utf8")
 for(const size of ["短篇","中篇","长篇"]){
  const range=writingRules.match(new RegExp(size+"([0-9]+–[0-9]+)字"))[1]
  await page.selectOption("#size",size)
  assert.equal(await page.innerText("#size option:checked"),size+"（约 "+range+" 字）")
 }
 await link("layout")
 await link("writer")
 assert.equal(await page.inputValue("#size"),"长篇")
 await page.fill("#topic","示例主题")
 await click("configure")
 assert.equal(await page.inputValue("#model"),"deepseek-flash")
 await page.fill("#model","deepseek-chat")
 await page.fill("#profileName","写作")
 await page.fill("#key","demo-secret-one")
 await click("test")
 await page.getByText("连接成功，可保存配置。").waitFor()
 await click("saveProfile")
 await page.waitForSelector("#edit0")
 await page.selectOption("#provider","openai")
 await page.fill("#profileName","复核")
 await page.fill("#key","demo-secret-two")
 await click("saveProfile")
 await page.waitForSelector("#edit1")
 await click("default0")
 await page.getByText("已设为默认配置。").waitFor()
 await click("use1")
 assert.equal(await page.inputValue("#topic"),"示例主题")
 const selected=()=>page.locator("#taskProfile option:checked").textContent()
 assert.match(await selected(),/写作/)
 await page.reload()
 assert.match(await selected(),/复核/)
 await click("configure")
 await page.setViewportSize({width:375,height:812})
 assert(await page.evaluate(()=>document.body.scrollWidth<=innerWidth))
 assert(!(await page.content()).includes("demo-secret"))
 const safe=await page.evaluate(async()=>{
  const db=await new Promise(resolve=>{const r=indexedDB.open("sciweaver-profiles");r.onsuccess=()=>resolve(r.result)})
  const row=await new Promise(resolve=>{const r=db.transaction("vault").objectStore("vault").get("profiles");r.onsuccess=()=>resolve(r.result)})
  return row.items.length===2&&row.items.every(x=>!x.handle.extractable&&x.cipher.byteLength>0&&!x.key)&&!JSON.stringify(row).includes("demo-secret")
 })
 assert(safe)
 assert.match(await page.innerText(".api-card:nth-of-type(2)"),/已兼容旧模型名/)
 await page.route("**/api/model",r=>r.fulfill({status:424,json:{error:"模型服务返回 402，账户余额不足。"}}),{times:1})
 await click("test1")
 await page.locator(".api-error").waitFor()
 await page.reload()
 assert.match(await page.innerText(".api-error"),/402/)
 await click("edit1")
 assert.equal(await page.inputValue("#model"),"deepseek-flash")
 assert.equal(await page.inputValue("#key"),"")
 await page.fill("#profileName","科普写作")
 await click("saveProfile")
 await page.getByText("科普写作",{exact:true}).waitFor()
 await click("test0")
 await page.getByText("连接成功",{exact:false}).first().waitFor()
 await page.fill("#profileName","临时")
 await page.fill("#key","demo-secret-temp")
 await click("sessionProfile")
 await page.waitForSelector("#edit2")
 await page.reload()
 await page.waitForSelector("#edit1")
 assert.equal(await page.locator("#edit2").count(),0)
 await link("writer")
 assert.match(await selected(),/复核/)
 await page.selectOption("#taskProfile",{index:0})
 assert.match(await selected(),/科普写作/)
 await page.fill("#topic","示例主题")
 await click("run")
 await page.waitForSelector("#md")
 assert.match(await page.innerText("main"),/示例/)
 assert.equal(replies.length,0)
 const log=await page.textContent("#history")
 for(const part of ["topic test","保留 2 篇","示例证据","示例大纲","初审结果","稿件已生成"])assert(log.includes(part),part)
 assert(!log.includes("demo-secret"))
 assert(await page.evaluate(()=>document.body.scrollWidth<=innerWidth))
 const downloadLog=page.waitForEvent("download")
 await click("exportLog")
 const logFile=readFileSync(await (await downloadLog).path(),"utf8")
 assert(logFile.includes("示例证据")&&!logFile.includes("demo-secret"))
 assert.equal(calls.length,7)
 assert(calls.slice(1).every(x=>x.model==="deepseek-flash"))
 assert(calls.every(x=>x.provider==="deepseek"&&x.key==="demo-secret-one"))
 await click("to1")
 await click("run")
 await page.waitForSelector("#preview")
 assert.match(await selected(),/复核/)
 page.on("dialog",d=>d.accept())
 await click("advice")
 await page.getByText("排版反馈",{exact:true}).waitFor()
 assert.equal(calls.at(-1).key,"demo-secret-two")
 await click("to2")
 await click("run")
 await page.waitForSelector("#review")
 await page.selectOption("#taskProfile",{index:0})
 await click("review")
 await page.getByText(/AI 复核 0 项/).waitFor()
 assert.equal(calls.at(-1).key,"demo-secret-one")
 // Exercise a draft that passes source review but still reads like a review article.
 const testDraft=async (draft,verdict="pass",revision)=>{
  const report=JSON.stringify({verdict,issues:[],citation_check:{missing:[]}})
  const before=calls.length
  replies.push('[{"query":"demo topic"}]','{"claims":[{"claim":"测试","reference_index":1}]}','{"sections":[{"heading":"示例"}]}',draft,report)
  if(revision)replies.push(revision,report)
  await link("writer")
  await page.selectOption("#size","短篇")
  await click("run")
  await page.waitForSelector(".reading")
  assert.equal(replies.length,0)
  return calls.slice(before)
 }
 const stiff="# 示例\n这篇文章想帮读者理解分类。危害识别回答的是一个概念问题。\n一项研究有这些指标[1]。\n另一篇综述另有看法[2]。该综述摘要未报告更多细节。"
 const clear="# 日常小问题\n\n## 可以怎么做？\n\n**先看标签**，再按说明操作[2]。"
 const edited=await testDraft(stiff,"pass",clear)
 assert.equal(edited.length,7)
 assert.match(edited[0].text,/具体场景/)
 assert.match(edited[2].system,/一个具体困惑/)
 assert.match(edited[3].system,/不按文献/)
 assert.match(edited[4].system,/逐篇解读论文/)
 assert.match(edited[5].system,/删掉写作自述/)
 const fix=JSON.parse(edited[5].text)
 assert.equal(fix.review.verdict,"needs_revision")
 assert.equal(fix.review.issues.length,4)
 assert.equal(fix.target,"净正文 640–800 字")
 assert.equal(await page.innerText(".reading h2"),"日常小问题")
 assert.equal(await page.innerText(".reading h3"),"可以怎么做？")
 assert.equal(await page.innerText(".reading strong"),"先看标签")
 assert.equal(await page.innerText(".reading sup"),"[2]")
 assert.match(await page.textContent(".sources"),/Two/)
 assert.doesNotMatch(await page.textContent(".reading"),/这篇文章|危害识别|综述/)
 assert.equal((await testDraft("暴露与风险回答的是问题[1]。","blocked")).length,5)
 assert.match(await page.innerText(".note"),/待核实/)
 assert.equal((await testDraft("例".repeat(801)+"[1]","pass",stiff)).length,7)
 assert.match(await page.innerText(".note"),/待核实/)
 assert.equal((await testDraft("# 示例\n这些结果来自同时接触多种物质的工人，无法确定是哪一种单独造成了变化[1]。")).length,5)
 assert.match(await page.innerText(".note"),/未发现阻断项/)
 console.log("Plain-language editing, citation display, blocked review and call limits OK")
 await click("configure")
 await click("delete0")
 await page.getByText("已删除该配置。").waitFor()
 await page.reload()
 await page.waitForSelector("#edit0")
 assert.equal(await page.locator("#edit1").count(),0)
 console.log("profile management, persistence, isolation and three model routes OK")
 console.log("simulated writer OK")
 await page.goto(origin+"/admin")
 await page.fill("#email",creds.email)
 await page.fill("#password",creds.password)
 await click("login")
 await page.waitForSelector("#logout")
 await click("logout")
 await page.waitForSelector(".card")
 await page.setViewportSize({width:375,height:812})
 for(const x of ["writer","layout","proofread"]){
 await link(x)
 assert(await page.evaluate(()=>document.body.scrollWidth<=innerWidth))
 }
 assert.deepEqual(stale,[])
 console.log("admin, mobile and cached asset upgrade OK")
 }catch(e){console.log((await page.innerText("main")).slice(-380));throw e}
}finally{await browser?.close();server.close()}
