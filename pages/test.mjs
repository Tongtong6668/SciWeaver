import {zipSync,unzipSync,strToU8,strFromU8} from "fflate"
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
 const raster="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
 assert.equal((await query("figure",{...demo,provider:"openai",image:raster})).status,200)
 assert.deepEqual(body.messages[1].content,[{type:"text",text:"测试"},{type:"image_url",image_url:{url:raster,detail:"high"}}])
 assert.equal((await query("figure",{...demo,image:raster})).status,200)
 assert.deepEqual(body.messages[1].content[1].image_url,{url:raster})
 for(const image of ["https://invalid.example/test.png","data:image/svg+xml;base64,abcdef==","data:image/png;base64,abc==","","iVBORw0KGgoA"]){
  assert.equal((await query("figure",{...demo,image})).status,400)
 }
 code=400
 const fail=await query("figure",{...demo,image:raster})
 assert.equal(fail.status,424)
 assert.match((await fail.json()).error,/模型是否支持看图/)
 for(const [n,reason] of [[307,"跳转"],[401,"认证"],[402,"余额"],[404,"模型"],[429,"频繁"],[503,"暂时"]]){
  code=n
  const r=await query("model",demo)
  assert.equal(r.status,424)
  const error=(await r.json()).error
  assert(error.includes(String(n))&&error.includes(reason)&&!error.includes(demo.key))
 }
}finally{globalThis.fetch=originalFetch}
console.log("Workers redirects, model aliases and safe errors OK")
const calls=[],imageCalls=[]
const simulatedFigure={
 readable:true,reading:"预约服务 11。日期不清。起始 100，排除 8、2，剩余 89。分组 42 和 46，总数 89",
 issues:[],
 checks:{flow:{state:"ok",note:"筛选人数"},numbers:{state:"ok",note:"数据对照"},legend:{state:"pending",note:"日期不清"}},
 pairs:[{metric:"预约服务",figureValue:"11",figureQuote:"预约服务 11",line:7,quote:"预约服务|10",textValue:"10",comparable:true},
 {metric:"截断图中数字",figureValue:"1",figureQuote:"预约服务 1",line:7,quote:"预约服务|10",textValue:"10",comparable:true},
 {metric:"截断正文数字",figureValue:"11",figureQuote:"预约服务 11",line:7,quote:"预约服务|1",textValue:"1",comparable:true},
 {metric:"无依据的数字",figureValue:"1001",figureQuote:"预约服务 11",line:7,quote:"预约服务|10",textValue:"10",comparable:true}],
 steps:[{label:"筛选",figureQuote:"起始 100，排除 8、2，剩余 89",start:100,excluded:[8,2],remaining:89,exclusive:true},
 {label:"重复使用同一排除数",figureQuote:"起始 100，排除 8、2，剩余 89",start:100,excluded:[8,8],remaining:89,exclusive:true},
 {label:"不互斥",figureQuote:"起始 100，排除 8、2，剩余 89",start:100,excluded:[8,2],remaining:89,exclusive:false}],
 groups:[{label:"最终分组",figureQuote:"分组 42 和 46，总数 89",parts:[42,46],total:89,exclusive:true}]
}
const replies=['[{"query":"topic test"}]','{"claims":[{"claim":"示例证据","reference_index":1}]}','{"sections":[{"heading":"示例大纲"}]}',"# 示例 [1]",'{"verdict":"pass","issues":[],"citation_check":{"missing":[]}}']
const server=createServer(async(req,res)=>{
 if(req.url.startsWith("/api/")){
  let body="";for await(const chunk of req)body+=chunk
  const action=req.url.split("/").pop()
  if(action==="figure"){
   imageCalls.push(JSON.parse(body))
   return res.end(JSON.stringify({text:JSON.stringify(simulatedFigure)}))
  }
  if(action==="model"){
   const c=JSON.parse(body)
   calls.push(c)
   const text=c.text==="测试"?"OK":replies.length?replies.shift():c.text.includes('"lines":')?'{"issues":[]}':"排版反馈"
   return res.end(JSON.stringify({text}))
  }
  if(action==="search")return res.end(JSON.stringify([{title:"One",id:"1"},{title:"Two",id:"2"}]))
  const response=await query(action,JSON.parse(body),req.headers.cookie)
  res.writeHead(response.status,Object.fromEntries(response.headers));res.end(await response.text());return
 }
 const f="dist"+new URL(req.url,origin).pathname
 const file=req.url.includes(".")&&existsSync(f)?f:"dist/index.html"
 res.setHeader("content-type",({css:"text/css",js:"text/javascript",mjs:"text/javascript",wasm:"application/wasm",html:"text/html",json:"application/json"})[file.split(".").pop()]||"application/octet-stream")
 res.setHeader("Content-Security-Policy",readFileSync("web/_headers","utf8").split("Content-Security-Policy: ")[1].trim())
 res.end(readFileSync(file))
})
server.listen(18764,"127.0.0.1")
let browser
try{
 browser=await chromium.launch({executablePath:process.env.CHROME_PATH,args:["--disable-background-networking","--disable-component-update","--no-proxy-server","--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"]})
 const page=await browser.newPage()
 page.setDefaultTimeout(18000)
 page.on("pageerror",e=>console.log(e.message))
 page.on("console",m=>{if(m.type()==="error")console.log(m.text().slice(0,200))})
 const click=id=>page.click("#"+id)
 const link=name=>page.locator('#nav a[href="/'+name+'"]').click()
 const proofDefault=async()=>{
  assert.equal(await page.inputValue("#taskProfile"),"lab05:qwen3.5-9b")
  assert.equal(await page.locator("#taskProfile").evaluate(el=>el.selectedIndex),0)
  assert.equal(await page.locator("#labPrivacy,#proofMode,#keep").count(),0)
 }
 const encryptedProof=async()=>{
  await proofDefault()
  await page.waitForSelector("#proofEncryption:visible")
  assert.match(await page.innerText("#proofEncryption"),/强制加密/)
  assert.match(await page.innerText("#proofEncryption"),/课题组(?:本地)?服务器|本地服务器/)
  assert.match(await page.innerText("#sendInfo"),/上下文窗口 32,768 tokens/)
  assert.deepEqual(await page.locator("#nav a").allTextContents(),["科普创作","公众号排版","稿件校对","自由对话"])
  assert.equal(await page.locator('header #lab05-entry').count(),0)
 }
 const chooseCloud=async(name="复核")=>{
  await proofDefault()
  const option=page.locator("#taskProfile option").filter({hasText:name})
  assert.equal(await option.count(),1)
  await page.selectOption("#taskProfile",{value:await option.getAttribute("value")})
  assert((await page.textContent("#taskProfile option:checked")).includes(name))
  assert.equal(await page.locator("#labPrivacy,#proofMode,#keep").count(),0)
  if(await page.locator("#proofEncryption").count()){
   assert.match(await page.innerText("#proofEncryption"),/外部 API/)
   assert.doesNotMatch(await page.innerText("#sendInfo"),/32,768 tokens/)
   assert.doesNotMatch(await page.innerText("#proofEncryption"),/强制加密/)
  }
 }
 // Rewriting an encrypted snapshot would change its IV even for identical content.
 const localSnapshots=()=>page.evaluate(async()=>{
  const get=req=>new Promise((resolve,reject)=>{req.onsuccess=()=>resolve(req.result);req.onerror=()=>reject(req.error)})
  const db=await get(indexedDB.open("sciweaver-manuscripts"))
  try{
   const rows=await get(db.transaction("tasks").objectStore("tasks").getAll())
   return rows.map(row=>[row.id,Array.from(row.iv)])
  }finally{db.close()}
 })
 // No production gateway traffic in the local-only and simulated provider tests.
 const labRequests=[]
 await page.route("https://team-sci.weitu888.top/**",route=>{
  labRequests.push(route.request().url())
  return route.abort()
 })
 try{
 // Simulate a returning browser with previous unversioned scripts cached.
 const stale=[]
 await page.route(/\/(app|profiles|zip|engine|review|records|audit|checks|manuscript)\.js$|\/style\.css$/,route=>{
  stale.push(route.request().url())
  return route.fulfill({contentType:"application/javascript",body:'document.getElementById("provider").onchange=()=>{}'})
 })
 const delayed=await browser.newPage()
 delayed.on("pageerror",e=>console.error(e.message))
 delayed.on("console",e=>{if(e.type()==="error")console.log(e.text().slice(0,180))})
 await delayed.addInitScript(()=>{IDBFactory.prototype.open=()=>({})})
 await delayed.goto(origin+"/api-settings")
 await delayed.waitForSelector("#sessionProfile",{timeout:6000})
 assert.match(await delayed.innerText("#status"),/暂时无法读取/)
 await delayed.click('#nav a[href="/layout"]')
 await delayed.waitForSelector("#text")
 await delayed.fill("#text","未授权存储的测试稿")
 await delayed.selectOption("#theme","松石绿")
 await delayed.click("#run")
 await delayed.waitForSelector("#preview",{timeout:12000})
 assert.match(await delayed.innerText("#saveState"),/仅本页会话/)
 await delayed.click("#archives")
 await delayed.waitForSelector("[data-open]",{timeout:6000})
 await delayed.click("[data-open]")
 assert.match(await delayed.innerText("#preview"),/未授权存储的测试稿/)
 await delayed.click("#archives")
 delayed.on("dialog",dialog=>dialog.accept())
 await delayed.click("[data-remove]")
 await delayed.locator(".empty").waitFor()
 await delayed.close()
 console.log("Blocked storage fallback OK")
 await page.goto(origin)
 await page.waitForSelector(".card")
 await link("proofread")
 await encryptedProof()
 assert(await page.isEnabled("#taskProfile"))
 await link("layout")
 await page.fill("#text","# 示例标题\n作者甲\n摘要：目的：检查。\n关键词：示例；测试；标题")
 await click("run")
 await page.waitForSelector("#preview")
 assert.match(await page.innerText("#preview"),/示例标题/)
 console.log("publication OK")
 await click("to2")
 await encryptedProof()
 await page.click("#supplement summary")
 await page.selectOption("#ethics","缺失或不匹配")
 await click("run")
 await page.waitForSelector(".issue")
 assert.match(await page.innerText("main"),/已暂停/)
 await link("proofread")
 await page.click("#supplement summary")
 await page.selectOption("#ethics","未核验")
 await encryptedProof()
 await page.check("#localOnly")
 assert.match(await page.innerText("#proofEncryption"),/仅本机处理/)
 assert.doesNotMatch(await page.innerText("#proofEncryption"),/强制加密/)
 assert.equal(await page.locator("#labPrivacy,#proofMode,#keep").count(),0)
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
 assert.match(await page.innerText("#openaiHelp"),/API 单独计费/)
 assert.equal(await page.getAttribute("#openaiHelp a","href"),"https://platform.openai.com/api-keys")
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
 await click("showLog")
 await click("exportLog")
 const logFile=readFileSync(await (await downloadLog).path(),"utf8")
 assert(logFile.includes("示例证据")&&!logFile.includes("demo-secret"))
 assert.equal(calls.length,7)
 assert(calls.slice(1).every(x=>x.model==="deepseek-flash"))
 assert(calls.every(x=>x.provider==="deepseek"&&x.key==="demo-secret-one"))
 await click("to1")
 const autoAt=calls.length
 await click("run")
 await page.waitForSelector("#preview")
 assert.equal(calls.length,autoAt+1)
 assert.match(await page.innerText(".advisor"),/排版反馈/)
 assert.match(await selected(),/复核/)
 const confirmations=[]
 page.on("dialog",d=>{if(d.type()==="confirm")confirmations.push(d.message());return d.accept()})
 await click("advice")
 await page.getByText("排版反馈",{exact:true}).first().waitFor()
 assert.equal(calls.at(-1).key,"demo-secret-two")
 await click("to2")
 await encryptedProof()
 const beforeCloud=confirmations.length
 await chooseCloud()
 assert.match(await page.innerText("#proofEncryption"),/外部 API/)
 await click("run")
 await page.waitForSelector("#review")
 assert(confirmations.slice(beforeCloud).some(text=>text.includes("复核")))
 assert.equal(calls.length,autoAt+3)
 assert.equal(calls.at(-1).key,"demo-secret-two")
 assert.match(await page.innerText(".proof-state"),/校对建议 .*正文已审阅/)
 await page.click("#retryConfig summary")
 const beforeRetry=confirmations.length
 await chooseCloud("科普写作")
 await click("review")
 await page.waitForSelector("#review:enabled")
 assert(confirmations.slice(beforeRetry).some(text=>text.includes("科普写作")))
 assert.equal(calls.length,autoAt+4)
 await page.getByText(/校对建议 .*正文已审阅/).waitFor()
 assert.equal(calls.at(-1).key,"demo-secret-one")
 // Exercise a draft that passes source review but still reads like a review article.
 const testDraft=async (draft,verdict="pass",revision,size="短篇",plan=[{query:"demo topic"}],outline={sections:[{heading:"示例"}]})=>{
  const report=JSON.stringify({verdict,issues:[],citation_check:{missing:[]}})
  const before=calls.length
  replies.push(JSON.stringify(plan),'{"claims":[{"claim":"测试","reference_index":1}]}',JSON.stringify(outline),draft,report)
  if(revision)replies.push(revision,report)
  await link("writer")
  await page.selectOption("#size",size)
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
 // The sample belongs to the writing prompts, not to retrieval or evidence.
 const sample="听说苯会致癌，加油时闻到汽油味，要紧吗？"
 const angle="拿起两包饼干，应该比较哪一行？"
 const opening={scene:"你把两包饼干翻到背面。",question:angle,answer:"先核对两张表的计量单位。",evidence_refs:["E1"]}
 const plan=[{query:"food labels",purpose:angle}]
 const outline={title:"两袋饼干，哪袋更甜？",opening,sections:[{heading:"两张表写的份量一样吗？"}]}
 const styleRun=async(topic,size,draft,next,verdict="pass")=>{
  await link("writer")
  await page.fill("#topic",topic)
  assert.match(await page.textContent(".audit"),/生活场景与读者追问/)
  const result=await testDraft(draft,verdict,next,size,...(topic==="食品标签"?[plan,outline]:[]))
  for(const i of [0,1,4,6]){
   if(!result[i])continue
   assert(!result[i].system.includes("加油站"))
  }
  for(const i of [2,3,5]){
   if(!result[i])continue
   const req=result[i]
   assert(req.system.includes(sample)&&req.system.includes("刚挂好油枪"))
   assert(req.system.includes("不为凑数")&&req.system.includes("实际成稿必须按要求标注"))
   const data=JSON.parse(req.text)
   assert.equal(data.size,size)
   assert(!JSON.stringify(data.sources||[]).includes("加油站"))
  }
  assert.match(result[4].system,/论文式标题/)
  return result
 }
 const labels="# 两袋饼干，该比哪一行？\n你把两包饼干翻到背面。先核对两张表的计量单位[1]。\n## 每份有多少？\n再看包装上标的是几份[2]。"
 const essay="# 食品标签研究进展\n近年来，食品标签受到广泛关注[1]。\n## 流行病学证据\n这是模拟资料[2]。"
 const labelCalls=await styleRun("食品标签","中篇",essay,labels)
 assert.equal(labelCalls.length,7)
 assert.deepEqual(JSON.parse(labelCalls[2].text).readerQuestions,[angle])
 assert.equal(JSON.parse(labelCalls[5].text).review.issues.length,3)
 assert((await page.textContent("#history")).includes(opening.scene))
 assert((await page.textContent("#history")).includes(opening.answer))
 assert(!(await page.textContent(".reading")).includes("加油站"))
 assert.match(await page.innerText(".note"),/未发现阻断项/)
 const audio="# 地铁上听不清，要把耳机调响吗？\n车门一关，耳机里的声音就听不清了[1]。\n## 能听清就行吗？\n示例回答[2]。"
 const copy="# 耳机怎么选？\n车开进加油站，刚摇下车窗，一股汽油味就飘了进来。[1]"
 const audioCalls=await styleRun("耳机音量","长篇",copy,audio)
 assert.match(JSON.parse(audioCalls[5].text).review.issues[0].detail,/与参考范文重复/)
 assert.equal((await styleRun("耳机音量","短篇",audio)).length,5)
 assert.equal((await styleRun("食品标签","短篇",essay,undefined,"blocked")).length,5)
 assert.match(await page.innerText(".note"),/待核实/)
 const flat="# 包装怎么读？\n## 背景\n示例[1]。\n## 选购\n示例[1]。\n## 总结\n示例[2]。"
 assert.equal((await styleRun("食品标签","短篇",flat,flat)).length,7)
 assert.match(await page.innerText(".note"),/待核实/)
 console.log("Benzene style example, scenario plan, independent sources, three lengths, revision and safeguards OK")
 // Both editorial passes run inside the existing seven-call budget.
 assert.match(edited[3].system,/手机阅读/)
 assert.match(edited[4].system,/layout_advice/)
 const exampleAdvice={reading_path:"先提问，再回答。",rhythm:"分开两个要点。",text_edits:[{block_index:2,current:"一句示例。",suggestion:"建议的新句。",reason:"更直接。"}]}
 const initial="# 预检示例\n一句示例。[1]"
 const formatted="# 预检示例\n建议的新句。[1]"
 const approval={verdict:"pass",issues:[],citation_check:{referenced:[1],missing:[]}}
 const nCalls=calls.length
 replies.push('[{"query":"demo"}]','{"claims":[]}','{"sections":[]}',initial,
   JSON.stringify({...approval,layout_advice:exampleAdvice}),formatted,JSON.stringify(approval))
 await link("writer")
 await page.fill("#topic","预检任务")
 await click("run")
 await page.waitForSelector(".reading")
 assert.equal(calls.length-nCalls,7)
 assert.equal(JSON.parse(calls.at(-2).text).review.issues[0].fix,"建议的新句。")
 assert.match(await page.textContent(".reading"),/建议的新句/)
 assert.doesNotMatch(await page.textContent(".writing"),/reading_path|text_edits|citation_check/)
 assert.match(await page.textContent(".writing"),/更直接/)
 await page.setViewportSize({width:1440,height:960})
 await link("layout")
 await page.fill("#text","# 排版回放示例\n一句示例。")
 await page.selectOption("#theme","松石绿")
 await click("run")
 await page.waitForSelector("#preview")
 replies.push("\x60\x60\x60json\n"+JSON.stringify(exampleAdvice)+"\n\x60\x60\x60")
 await click("advice")
 await page.waitForSelector(".advisor .edit-card")
 assert.match(await page.innerText(".advisor"),/更直接/)
 assert.doesNotMatch(await page.innerText(".advisor"),/text_edits|reading_path/)
 assert.doesNotMatch(await page.innerText("#preview"),/建议的新句/)
 const beforeReplay=calls.length
 await page.reload()
 await page.waitForSelector(".advisor .edit-card")
 await click("archives")
 await page.fill("#findTask","排版回放示例")
 await page.waitForSelector("[data-open]")
 assert.equal(await page.locator(".archive-row").count(),1)
 await page.click("[data-open]")
 await page.waitForSelector(".advisor")
 assert.match(await page.innerText("#preview"),/排版回放示例/)
 assert.equal(calls.length,beforeReplay)
 await page.click('.save-notice a[href$="/edit"]')
 assert.equal(await page.inputValue("#text"),"# 排版回放示例\n一句示例。")
 assert.equal(await page.inputValue("#theme"),"松石绿")
 await click("archives")
 await page.fill("#findTask","预检任务")
 await page.click("[data-open]")
 await page.waitForSelector(".reading")
 assert.match(await page.textContent(".reading"),/建议的新句/)
 assert.equal(calls.length,beforeReplay)
 const privateRecords=await page.evaluate(async()=>{
  const get=req=>new Promise((resolve,reject)=>{req.onsuccess=()=>resolve(req.result);req.onerror=()=>reject(req.error)})
  const db=await get(indexedDB.open("sciweaver-manuscripts"))
  const rows=await get(db.transaction("tasks").objectStore("tasks").getAll())
  return rows.length>2&&rows.every(x=>!x.handle.extractable&&x.cipher.byteLength&&!x.text&&!x.key)
 })
 assert(privateRecords)
 console.log("AI preflight, suggestion cards and encrypted replay OK")
 // Match evidence to the source excerpt before writing, and let the reviewer see every record.
 const caseRefs=["First label lists one portion.","A different subject altogether.","This package contains two portions."].map((abstract,i)=>({abstract,title:"Example "+(i+1),id:String(i+1)}))
 await page.route("**/api/search",r=>r.fulfill({json:caseRefs}),{times:1})
 const mockEvidence={claims:caseRefs.map((x,i)=>({claim:"核对份量",reference_index:i+1,excerpt:x.abstract,relevance:i===1?"unrelated":"direct"}))}
 mockEvidence.claims.push({claim:"未定位",reference_index:2,excerpt:"These words do not occur in the second source.",relevance:"direct"})
 const original="# 看标签要留意什么？\n\n两袋点心写着不同的数字[2]。\n\n实验研究显示，代谢活化、氧化应激和生物标志物变化存在关联[1]。"
 const current="# 同样一袋点心，怎么比？\n\n你拿起两袋点心，**翻到背面**看标签[1]。\n\n## 一袋就是一份吗？\n\n包装上写着两份[3]。\n\n先看看份量。\n\n先看看份量。"
 const edits=[
  {type:"语言",severity:"medium",quote:"翻到背面看标签[1]",fix:"直接说看哪里。",detail:"措辞可精简。"},
  {type:"排版与表达",severity:"medium",quote:"翻到背面看标签[1]",fix:"直接说看哪里。",detail:"措辞可精简。"},
  {type:"支撑",severity:"high",quote:"包装上写着两份[3]。",fix:"请核对包装规格。",detail:"核对原始标签。"},
  {type:"语言",severity:"medium",quote:"先看看份量。",fix:"避免重复。",detail:"两段相同。"},
  {type:"语言",severity:"medium",quote:"这一项……另一项",fix:"<b>请核对</b>",detail:"无法定位。"}
 ]
 const reviewCase={...approval,issues:edits,verdict:"needs_revision",summary:"所有引文均能对应。"}
 const startCase=calls.length
 replies.push('[{"query":"demo"}]',JSON.stringify(mockEvidence),'{"sections":[]}',original,JSON.stringify(approval),current,JSON.stringify(reviewCase))
 await link("writer")
 await page.fill("#topic","对照阅读示例")
 await click("run")
 await page.waitForSelector(".draft-review")
 const requests=calls.slice(startCase)
 assert.equal(requests.length,7)
 for(const n of [3,5])assert.deepEqual(JSON.parse(requests[n].text).sources.map(x=>x.no),[1,3])
 for(const n of [4,6])assert.equal(JSON.parse(requests[n].text).sources.length,3)
 const firstReview=JSON.parse(requests[5].text).review
 assert(firstReview.issues.some(x=>x.detail.includes("专业名词")))
 assert(firstReview.issues.some(x=>x.severity==="high"&&x.detail.includes("[2]")))
 assert.equal(firstReview.verdict,"needs_revision")
 const where=async selector=>page.locator(selector).boundingBox()
 const sourcePos=await where(".draft-review .source"),notesPos=await where(".draft-review .suggestions")
 assert(sourcePos.x+sourcePos.width<notesPos.x)
 assert.equal(await page.locator(".comments .issue").count(),4)
 assert.equal(await page.locator('.comments [data-match="0"]').count(),2)
 assert.equal(await page.locator('.comments .issue b').count(),0)
 assert.doesNotMatch(await page.textContent(".suggestions"),/引文均能对应/)
 assert.equal(await page.locator(".comments .issue").first().getAttribute("data-match"),"4")
 await page.locator('.reading [data-line="2"] strong').hover()
 assert.match(await page.innerText(".issue.linked"),/说看哪里/)
 assert.equal(await page.innerText(".reading strong mark"),"翻到背面")
 assert.equal(await page.innerText(".reading sup mark"),"[1]")
 await page.locator('.comments .issue[data-match="4"]').hover()
 assert.match(await page.innerText(".reading .linked"),/两份/)
 await click("showLog")
 assert(await page.isVisible("#exportLog"))
 await page.locator('.reading [data-line="2"]').click()
 assert(await page.isVisible(".suggestions"))
 await click("firstDraft")
 assert.match(await page.innerText(".reading"),/代谢活化/)
 assert.match(await page.innerText(".suggestions"),/写作资料/)
 const firstDownload=page.waitForEvent("download")
 await click("md")
 assert.match(readFileSync(await (await firstDownload).path(),"utf8"),/写着不同的数字/)
 await click("latestDraft")
 assert.doesNotMatch(await page.innerText(".reading"),/代谢活化/)
 await page.reload()
 await page.waitForSelector(".draft-review")
 await page.setViewportSize({width:375,height:812})
 await page.locator('.reading [data-line="4"]').click()
 assert.match(await page.innerText(".issue.linked"),/包装规格/)
 assert(await page.evaluate(()=>document.body.scrollWidth<=innerWidth))
 await click("firstDraft")
 assert.match(await page.innerText(".reading"),/代谢活化/)
 assert.equal(calls.length,startCase+7)
 const originalWord=page.waitForEvent("download")
 await click("word")
 const firstDoc=await originalWord
 assert.equal(firstDoc.suggestedFilename(),"初稿.docx")
 await click("to1")
 assert.match(await page.inputValue("#text"),/代谢活化/)
 await page.setInputFiles("#file",{name:"sample.docx",mimeType:"application/vnd.openxmlformats-officedocument.wordprocessingml.document",buffer:readFileSync(await firstDoc.path())})
 await page.getByText("导入成功").waitFor()
 assert.match(await page.inputValue("#text"),/代谢活化/)
 await page.goBack()
 await page.waitForSelector("#latestDraft")
 await click("to2")
 assert.match(await page.inputValue("#text"),/翻到背面/)
 assert.doesNotMatch(await page.inputValue("#text"),/代谢活化/)
 console.log("Source selection, writing quality checks, linked review, both draft versions and export OK")
 await page.setViewportSize({width:1440,height:960})
 const beforeProof=await localSnapshots()
 await link("proofread")
 await encryptedProof()
 await chooseCloud()
 await page.fill("#text","校对联动示例\n剂量是10mg，体积12cc。\n\n这里有一个要复核的短语。\n另一个剂量20mg。")
 await click("run")
 await page.waitForSelector(".source-row.has-note")
 const line2=page.locator('[data-line="2"]'),line5=page.locator('[data-line="5"]')
 await line2.focus()
 assert.equal(await page.locator(".issue.linked").count(),2)
 await line2.hover()
 assert.equal(await page.locator('.issue.linked[data-match="2"]').count(),2)
 await line5.hover()
 assert.equal(await page.locator('.issue.linked[data-match="2"]').count(),0)
 assert.equal(await page.locator('.issue.linked[data-match="5"]').count(),1)
 await page.locator('.issue[data-match="2"]').first().hover()
 assert(await line2.evaluate(el=>el.classList.contains("linked")))
 const issue={line:4,grade:"B",item:"用词",quote:"要复核的短语",reason:"读者不易理解",action:"改为常用词"}
 replies.push(JSON.stringify({issues:[issue,{...issue,line:1}]}))
 await page.click("#retryConfig summary")
 await chooseCloud()
 await click("review")
 await page.waitForSelector('.issue[data-match="4"]')
 await page.locator('[data-line="4"]').hover()
 assert.match(await page.innerText(".issue.linked"),/读者不易理解/)
 assert.equal(await page.locator('.issue[data-match="1"]').count(),0)
 for(const v of ["误报","询问作者","已核对"])await page.locator(".issue.linked select").selectOption(v)
 await page.setViewportSize({width:375,height:812})
 await line2.click()
 assert.equal(await page.locator(".issue.linked").count(),2)
 assert(await page.evaluate(()=>document.body.scrollWidth<=innerWidth))
 assert.equal(await page.inputValue('.issue[data-match="4"] select'),"已核对")
 assert(!new URL(page.url()).searchParams.has("record"))
 assert.deepEqual(await localSnapshots(),beforeProof)
 // A synthetic older encrypted report must still open without enabling new local saves.
 await page.evaluate(async issue=>{
  const id=crypto.randomUUID(),text="旧校对联动示例\n第二行\n第三行\n这里有一个要复核的短语。"
  const record={id,i:2,at:Date.now(),state:"done",input:{text,media:null},
   result:{text,rows:[],checks:[],ai:[{...issue,excerpt:issue.quote}],decisions:{0:"已核对"}}}
  const encode=value=>new TextEncoder().encode(value)
  const handle=await crypto.subtle.generateKey({name:"AES-GCM",length:256},false,["encrypt","decrypt"])
  const iv=crypto.getRandomValues(new Uint8Array(12))
  const cipher=await crypto.subtle.encrypt({name:"AES-GCM",iv,additionalData:encode(id)},handle,encode(JSON.stringify(record)))
  const db=await new Promise((resolve,reject)=>{
   const req=indexedDB.open("sciweaver-manuscripts")
   req.onsuccess=()=>resolve(req.result);req.onerror=()=>reject(req.error)
  })
  try{
   await new Promise((resolve,reject)=>{
    const tx=db.transaction("tasks","readwrite")
    tx.oncomplete=()=>resolve();tx.onabort=()=>reject(tx.error)
    tx.objectStore("tasks").add({id,handle,iv,cipher})
   })
  }finally{db.close()}
 },issue)
 const withLegacy=await localSnapshots()
 assert.equal(withLegacy.length,beforeProof.length+1)
 await click("archives")
 await page.fill("#findTask","旧校对联动示例")
 await page.click("[data-open]")
 await page.waitForSelector('.issue[data-match="4"]')
 assert.equal(await page.inputValue('.issue[data-match="4"] select'),"已核对")
 await page.selectOption('.issue[data-match="4"] select',"误报")
 assert.equal(await page.inputValue('.issue[data-match="4"] select'),"误报")
 await page.reload()
 await page.waitForSelector('.issue[data-match="4"]')
 assert.equal(await page.inputValue('.issue[data-match="4"] select'),"已核对")
 assert.deepEqual(await localSnapshots(),withLegacy)
 await click("archives")
 await page.fill("#findTask","旧校对联动示例")
 await page.click("[data-remove]")
 await page.getByText("没有符合条件的记录。").waitFor()
 assert.deepEqual(await localSnapshots(),beforeProof)
 assert(await page.evaluate(()=>document.body.scrollWidth<=innerWidth))
 await link("proofread")
 assert.equal(await page.locator("#again").count(),0)
 console.log("Side-by-side, many-to-one, keyboard/tap, AI validation and legacy read-only replay OK")
 {
 // Import mixed Word content with a merged heading, vertical merge and an embedded inline PNG.
 await page.setViewportSize({width:1440,height:960})
 await link("proofread")
 const img=Buffer.from(await page.evaluate(()=>{
  const cv=document.createElement("canvas");cv.width=820;cv.height=260
  const g=cv.getContext("2d");g.fillStyle="#fff";g.fillRect(0,0,820,260)
  g.font="24px sans-serif";g.textAlign="center";g.fillStyle="#1b4644"
  g.strokeStyle="#206b6c";g.lineWidth=2
  for(const [x,y,label] of [[40,15,"起始 100"],[460,15,"排除 8、2"],[40,105,"剩余 89"],[460,105,"预约服务 11"],[40,195,"分组 42 和 46，总数 89"]]){
   g.strokeRect(x,y,320,48);g.fillText(label,x+160,y+33)
  }
  g.beginPath();g.moveTo(200,63);g.lineTo(200,105);g.moveTo(200,153);g.lineTo(200,195);g.moveTo(200,83);g.lineTo(620,83);g.lineTo(620,63);g.stroke()
  return cv.toDataURL().split(",")[1]
 }),"base64")
 const par=s=>"<w:p><w:r><w:t>"+s+"</w:t></w:r></w:p>"
 const cell=(s,prop="")=>"<w:tc><w:tcPr>"+prop+"</w:tcPr>"+par(s)+"</w:tc>"
 const row=(...a)=>"<w:tr>"+a.join("")+"</w:tr>"
 const doc=zipSync({
  "word/document.xml":strToU8('<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:a="urn:test-image" xmlns:r="urn:test-rel"><w:body>'+
    par("图文联动示例")+par("本研究经示例医院伦理委员会批准（批件号：TEST-001）。已取得知情同意。")+
    par("表1  服务项目与数量")+"<w:tbl>"+row(cell("服务类别"),cell("服务记录",'<w:gridSpan w:val="2"/>'))+
    row(cell("门诊",'<w:vMerge w:val="restart"/>'),cell("预约服务"),cell("10"))+
    row(cell("","<w:vMerge/>"),cell("问卷登记"),cell("13"))+"</w:tbl>"+
    '<w:p><w:r><w:drawing><a:blip r:embed="fig"/></w:drawing></w:r></w:p>'+par("图1 服务分布")+
    '<w:p><w:r><w:drawing><a:blip r:embed="remote"/></w:drawing></w:r></w:p></w:body></w:document>'),
  "word/_rels/document.xml.rels":strToU8('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'+
    '<Relationship Id="fig" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/p.png"/>'+
    '<Relationship Id="remote" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" TargetMode="External" Target="https://invalid.example/untrusted"/></Relationships>'),
  "word/media/p.png":img})
 const file={name:"graph.docx",mimeType:"application/octet-stream",buffer:Buffer.from(doc)}
 // Check the native shape labels and bitmap fallback before using the mixed document.
 const variant=unzipSync(doc)
 variant["word/document.xml"]=strToU8(strFromU8(variant["word/document.xml"]).replace(
  '<w:drawing><a:blip r:embed="fig"/></w:drawing>',
  '<w:AlternateContent><w:Choice><w:drawing><w:t>仅矢量</w:t></w:drawing></w:Choice><w:Fallback><w:pict><a:imagedata r:id="fig"/></w:pict></w:Fallback></w:AlternateContent>'
 ).replace('<a:blip r:embed="remote"/>','<w:t>纳入 89 人</w:t>'))
 await page.setInputFiles("#file",{...file,buffer:Buffer.from(zipSync(variant))})
 await page.waitForSelector("#readDoc img")
 assert.match(await page.innerText("#readDoc"),/图形文字，连线待核.*纳入 89 人/)
 assert.doesNotMatch(await page.innerText("#readDoc"),/仅矢量/)
 await page.setInputFiles("#file",file)
 await page.waitForFunction(()=>!document.querySelector("#readDoc").textContent.includes("纳入 89 人"))
 await page.waitForSelector("#readDoc table")
 assert.equal(await page.locator("#readDoc tr").count(),3)
 assert.equal(await page.locator("#readDoc img").count(),1)
 assert.match(await page.innerText("#mediaInfo"),/1 处图形未导入/)
 await page.click("#supplement summary")
 const prior=calls.length
 const supporting="本稿未一稿多投。核验附件只供本地。\n总文字复制比：18.2%\n编辑部复制比上限："
 await page.fill("#materials",supporting+"15%")
 await click("run")
 await page.waitForSelector(".proof-state")
 assert.match(await page.innerText(".proof-state"),/已暂停/)
 assert.match(await page.innerText(".checks"),/超过上限/)
 assert.equal(calls.length,prior)
 await link("proofread")
 await page.click("#supplement summary")
 await page.fill("#materials",supporting+"21%")
 await chooseCloud()
 const finding={line:7,code:"tables",quote:"预约服务",item:"表格核对",reason:"请复核分类。",action:"与表注对照。",grade:"C"}
 replies.push(JSON.stringify({issues:[finding],checks:{tables:{state:"issue",note:"第 7 行分类需核"},abstract:{state:"na",note:"服务记录表无摘要"}}}))
 await click("run")
 await page.waitForSelector('.issue[data-match="7"]')
 assert.equal(calls.length,prior+1)
 assert.match(await page.innerText(".proof-state"),/校对建议 .*正文已审阅.*已读图 1 张.*1 处图形未核对/)
 assert.match(await page.innerText(".proof-state"),/5 项未能定位/)
 assert.equal(imageCalls.length,1)
 assert.equal(imageCalls[0].key,"demo-secret-two")
 assert.equal(imageCalls[0].model,calls.at(-1).model)
 assert.match(imageCalls[0].image,/^data:image\/png;base64,iVBOR/)
 assert.match(imageCalls[0].text,/预约服务/)
 assert.doesNotMatch(imageCalls[0].text,/核验附件|iVBOR|base64|invalid.example/)
 assert.equal(JSON.parse(imageCalls[0].text).figure.line,10)
 assert.match(imageCalls[0].system,/排除人数/)
 assert.equal(await page.locator(".manuscript-checks li").count(),17)
 assert.equal(await page.locator(".image-checks section").count(),2)
 assert.equal(await page.locator(".image-checks tr").count(),2)
 assert.equal(await page.locator(".image-checks .equation").count(),2)
 assert.equal(await page.locator("[data-side],.ai-item,[data-kind]").count(),0)
 assert.doesNotMatch(await page.innerText("main"),/AI 复核|规则初筛|AI ·|无依据的数字|截断图中数字|截断正文数字|重复使用同一排除数/)
 await page.click(".image-checks summary")
 assert.match(await page.innerText(".image-checks"),/100 − 8 − 2 = 90/)
 assert.match(await page.innerText(".image-checks"),/42 \+ 46 = 88/)
 assert.match(await page.innerText(".image-checks"),/数值不同/)
 await page.click(".image-checks summary")
 assert.equal(calls.at(-1).key,"demo-secret-two")
 assert.doesNotMatch(calls.at(-1).text,/核验附件|iVBOR|base64|invalid.example|TEST-002/)
 assert.match(calls.at(-1).text,/预约服务/)
 assert.match(calls.at(-1).text,/图1 服务分布/)
 assert.match(await page.innerText(".checks"),/检出批号.*检出声明.*未超过上限/)
 assert.equal(await page.innerText(".source th[colspan]"),"服务记录")
 assert.equal(await page.innerText(".source td[rowspan]"),"门诊")
 await page.locator('.source tr[data-line="7"]').hover()
 assert.match(await page.innerText(".issue.linked"),/表格核对/)
 assert.equal(await page.innerText(".source tr.linked mark"),"预约服务")
 const conflict=page.locator('.issue[data-match="7"][data-figure="10"]')
 assert.equal(await conflict.count(),1)
 assert.match(await conflict.innerText(),/插图标注 11，.*第 7 行写作 10/)
 await conflict.locator("select").selectOption("询问作者")
 await conflict.locator('[data-jump="10"]').click()
 assert.equal(await page.locator('.source-row.linked[data-line="10"]').count(),1)
 assert.equal(await page.locator('.source-row.linked[data-line="7"]').count(),1)
 assert.equal(await page.locator('.issue.linked[data-figure="10"]').count(),3)
 await page.locator(".source img").evaluate(el=>el.decode())
 await page.locator(".source img").click()
 await page.waitForSelector("dialog.zoom")
 await page.click("dialog.zoom button")
 const proofDoc=page.waitForEvent("download")
 await click("word")
 const zip=unzipSync(readFileSync(await (await proofDoc).path()))
 assert.match(strFromU8(zip["word/document.xml"]),/w:tbl>/)
 assert.match(strFromU8(zip["word/document.xml"]),/w:vMerge/)
 assert.match(strFromU8(zip["word/document.xml"]),/w:drawing/)
 assert(Buffer.from(zip["word/media/image1.png"]).equals(img))
 assert.match(strFromU8(zip["word/document.xml"]),/100 − 8 − 2 = 90/)
 assert.doesNotMatch(strFromU8(zip["word/document.xml"]),/AI ·|规则初筛|AI 复核/)
 assert.deepEqual(await localSnapshots(),beforeProof)
 await link("proofread")
 await encryptedProof()
 await click("again")
 await page.waitForSelector(".source table")
 assert.equal(await page.locator(".source img").count(),1)
 assert.equal(calls.length,prior+1)
 assert.equal(imageCalls.length,1)
 assert.equal(await conflict.locator("select").inputValue(),"询问作者")
 await click("to1")
 await page.selectOption("#theme","发表定稿")
 await click("run")
 await page.waitForSelector("#preview table")
 assert.equal(calls.length,prior+2)
 assert.equal(await page.locator("#preview img").count(),1)
 assert.doesNotMatch(await page.innerHTML("#preview"),/invalid.example|SWBLOCK/)
 await click("width")
 await page.setViewportSize({width:375,height:812})
 assert(await page.evaluate(()=>document.body.scrollWidth<=innerWidth))
 const htmlDoc=page.waitForEvent("download")
 await click("html")
 const copy=readFileSync(await (await htmlDoc).path(),"utf8")
 assert.match(copy,/data:image\/png;base64,/)
 assert.match(copy,/rowspan="2"/)
 assert.match(copy,/border-top:2px solid #263738/)
 assert.doesNotMatch(copy,/border:1px solid #cfdedb/)
 assert.doesNotMatch(copy,/SWBLOCK|invalid.example/)
 await page.reload()
 await page.waitForSelector("#preview table")
 assert.equal(calls.length,prior+2)
 await click("to2")
 await encryptedProof()
 await page.check("#localOnly")
 await click("run")
 await page.waitForSelector(".source table")
 assert.match(await page.innerText(".proof-state"),/仅在本机/)
 assert(await page.evaluate(()=>document.body.scrollWidth<=innerWidth))
 assert.equal(calls.length,prior+2)
 await link("proofread")
 await chooseCloud()
 await click("toggleRead")
 await page.fill("#text","服务抽查\n标题\t条目\n门诊\t1\n\n备注")
 await page.route("**/api/model",r=>r.fulfill({status:424,json:{error:"本次模型暂不可用"}}),{times:1})
 await click("run")
 await page.waitForSelector(".source table")
 assert.match(await page.innerText(".compare .panel:first-child .pane-title"),/1 张表/)
 assert.match(await page.innerText(".proof-state"),/审阅未完成.*暂不可用/)
 assert.equal(await page.innerText("#review"),"重试校对")
 await link("proofread")
 await page.setInputFiles("#file",{name:"new.txt",mimeType:"text/plain",buffer:Buffer.from("随机对照临床试验\n本研究经某医院伦理委员会批准。")})
 await page.getByText("导入成功").waitFor()
 await click("run")
 await page.waitForSelector(".proof-state")
 assert.match(await page.innerText(".proof-state"),/已暂停/)
 assert.equal(calls.length,prior+2)
 await link("proofread")
 await page.fill("#text","表格粘贴测试\n项目\t数量\n样例\t3")
 await page.setInputFiles("#pictures",{name:"p.png",mimeType:"image/png",buffer:img})
 await page.waitForSelector("#readDoc img")
 await page.waitForSelector("#readDoc table")
 assert.match(await page.innerText("#mediaInfo"),/1 张表 · 1 张图/)
 await page.check("#localOnly")
 await click("run")
 await page.waitForSelector('.proof-state')
 await page.waitForSelector(".source img")
 assert.equal(calls.length,prior+2)
 assert.equal(imageCalls.length,1)
 await link("proofread")
 await chooseCloud()
 await page.setInputFiles("#file",file)
 await page.waitForSelector("#replaceMissing:visible")
 await page.setInputFiles("#replacement",{name:"p.png",mimeType:"image/png",buffer:img})
 await page.waitForSelector("#replaceMissing",{state:"hidden"})
 assert.equal(await page.locator("#readDoc img").count(),2)
 assert.doesNotMatch(await page.innerText("#mediaInfo"),/未导入/)
 assert.match(await page.innerText("#sendInfo"),/2 张图片.*3 次请求/)
 await page.uncheck("#reviewImages")
 await click("run")
 await page.waitForSelector(".proof-state")
 assert.match(await page.innerText(".proof-state"),/2 处图形未核对/)
 assert.equal(imageCalls.length,1)
 assert.equal(calls.length,prior+3)
 await link("proofread")
 await chooseCloud()
 await page.check("#reviewImages")
 let rejected=0
 await page.route("**/api/figure",r=>{rejected++;return r.fulfill({status:424,json:{error:"未能审阅图片（400）。请检查模型是否支持看图和图片格式。"}})})
 replies.push(JSON.stringify({issues:[finding]}))
 await click("run")
 await page.waitForSelector(".proof-state")
 assert.equal(rejected,1)
 assert.match(await page.innerText(".proof-state"),/正文已审阅.*2 处图形未核对/)
 assert.match(await page.innerText(".suggestions"),/表格核对/)
 assert.match(await page.innerText(".suggestions"),/是否支持看图/)
 assert.match(await page.innerText(".suggestions"),/后续图片未发送/)
 await page.click(".image-checks summary")
 assert(await page.evaluate(()=>document.body.scrollWidth<=innerWidth))
 const afterDecisions=await localSnapshots()
 assert(!new URL(page.url()).searchParams.has("record"))
 await page.reload()
 await page.waitForSelector('main a[href="/proofread"]')
 assert.equal(await page.locator(".source,.issue,.image-checks").count(),0)
 assert.deepEqual(await localSnapshots(),afterDecisions)
 console.log("Figure checks, conflicting counts, transcript anchors, replacement, opt-out, partial failure and decision replay OK")
 console.log("Automatic AI, local preflight, paused/failed requests, DOCX tables and images, exports and replay OK")
 }
 await click("configure")
 await click("delete0")
 await page.getByText("已删除该配置。").waitFor()
 await page.reload()
 await page.waitForSelector("#edit0")
 assert.equal(await page.locator("#edit1").count(),0)
 console.log("profile management, persistence, isolation and three model routes OK")
 console.log("simulated writer OK")
 assert.deepEqual(labRequests,[])
 await page.route("https://team-sci.weitu888.top/portal/chat",route=>route.fulfill({contentType:"text/html",body:'<script>window.onmessage=e=>{if(e.data.type==="sw-open-admin")document.body.textContent="ready"}</script><body></body>'}))
 await page.goto(origin+"/admin")
 await page.frameLocator("#adminRecords").getByText("ready").waitFor()
 assert.equal(await page.getAttribute("#teamTab","aria-pressed"),"true")
 assert.equal(await page.locator("#email").count(),0)
 assert.doesNotMatch(await page.innerText("body"),/lab05/i)
 await click("creditTab")
 assert.equal(await page.locator("#adminRecords").count(),0)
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
 assert.deepEqual(labRequests,[])
 console.log("admin, mobile and cached asset upgrade OK")
 }catch(e){console.log((await page.locator("body").innerText({timeout:1200}).catch(()=>"")).slice(-440));throw e}
}finally{await browser?.close();server.close()}
