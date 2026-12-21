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
const replies=['[{"query":"topic test"}]',"evidence","outline","# 示例 [1]",'{"verdict":"pass","issues":[],"citation_check":{"missing":[]}}']
const server=createServer(async(req,res)=>{
 if(req.url.startsWith("/api/")){
  let body="";for await(const chunk of req)body+=chunk
  const action=req.url.split("/").pop()
  if(action==="model")return res.end(JSON.stringify({text:replies.shift()}))
  if(action==="search")return res.end(JSON.stringify([{title:"One",id:"1"},{title:"Two",id:"2"}]))
  const response=await query(action,JSON.parse(body),req.headers.cookie)
  res.writeHead(response.status,Object.fromEntries(response.headers));res.end(await response.text());return
 }
 const f="dist"+req.url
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
 await click("configure")
 await page.fill("#key","dummy")
 await page.getByText("完成",{exact:true}).click()
 await page.fill("#topic","示例主题")
 await click("run")
 await page.waitForSelector("#md")
 assert.match(await page.innerText("main"),/示例/)
 assert.equal(replies.length,0)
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
 console.log("admin, mobile OK")
 }catch(e){console.log((await page.innerText("main")).slice(-380));throw e}
}finally{await browser?.close();server.close()}
