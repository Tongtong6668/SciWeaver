import {loadPyodide} from "./runtime/pyodide.mjs"
const ready=(async()=>{
 const py=await loadPyodide({indexURL:new URL("./runtime/",location.href).href})
 for(const name of ["proofreader","publication","prompts","ai_proofreader"]){
   const res=await fetch("./runtime/"+name+".py"+(name==="prompts"?"?v=__PROMPT_VERSION__":""))
   if(!res.ok)throw Error()
   py.FS.writeFile(name+".py",await res.text())
 }
 py.runPython(`
import json,dataclasses,sys
sys.path.insert(0,".")
import proofreader as pr,publication as pub,prompts,ai_proofreader
def task(raw):
 d=json.loads(raw)
 if d["op"]=="proof":
  report=pr.ProofreadingAgent().run(d["text"],pr.ReviewContext(**d["ctx"]))
  return dict(report=report.export(),paused=report.paused,rows=[dataclasses.asdict(x) for x in report.findings])
 if d["op"]=="paper":
  p=pub.render(d["text"],credits=d["credits"] or None,url=d["url"])
  return dict(html=p.body,doc=p.document(d["title"],d["author"]))
 return {**{k:v for k,v in vars(prompts).items() if k.endswith("_SYSTEM")},"PROOF_SYSTEM":ai_proofreader.SYSTEM}
`)
 return py
})()
onmessage=async({data})=>{
 try{
  const py=await ready
  py.globals.set("payload",JSON.stringify(data))
  postMessage({id:data.id,result:JSON.parse(py.runPython("json.dumps(task(payload))"))})
 }catch{postMessage({id:data.id,error:"本地引擎未完成处理，请检查稿件、链接或重新加载页面。"})}
}
