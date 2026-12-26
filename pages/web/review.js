import {sourceHtml,structure,counts} from "/manuscript.js"
const esc=x=>String(x??"").replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;").replaceAll('"',"&quot;")
const plain=x=>typeof x==="string"?x.trim():""
export const editorial="按手机阅读场景检查标题是否具体、开头是否直接回答、上下段是否衔接、长段能否拆分、同层级的做法是否方便扫读、措辞是否自然。避免生硬转场和论文点评。保留数字、单位、条件、证据强度、引文、文献和编号层级。只提出具体且必要的修改，不虚构事实或原句。"
export const reviewFormat=editorial+' 在原有科学审核 JSON 中追加 layout_advice 对象，结构为 {"reading_path":"一句话概括阅读顺序","rhythm":"一句具体分段建议或节奏评价","text_edits":[{"current":"正文里可逐字找到的原句","suggestion":"可直接替换的改句","reason":"简短说明"}]}。最多五条，确实需要改才列入 text_edits，否则为空数组。不要把 issues 中已指出的同一问题重复写进 text_edits。不得借排版建议调整引文归属或数字。没有科学阻断且有必要修改时返回 needs_revision，科学性 blocked 优先。'
export function normalizeAdvice(raw){
 let value=raw
 if(typeof value==="string"){
  const clean=value.trim().replace(/^\x60{3}(?:json)?\s*/i,"").replace(/\s*\x60{3}$/,"")
  if(!clean)return null
  try{value=JSON.parse(clean)}
  catch{
   const a=clean.indexOf("{"),b=clean.lastIndexOf("}")
   if(a<0&&!/^\[|"(reading_path|rhythm|text_edits)"\s*:/.test(clean))return {note:clean,edits:[]}
   if(a<0||b<a)return null
   try{value=JSON.parse(clean.slice(a,b+1))}catch{return null}
  }
 }
 if(!value||typeof value!=="object")return null
 const notes=Array.isArray(value)?value:value.text_edits
 const edits=(Array.isArray(notes)?notes:[]).slice(0,5).map(row=>({
  current:plain(row?.current),suggestion:plain(row?.suggestion),reason:plain(row?.reason),
  index:Number.isInteger(row?.block_index)?row.block_index:null
 })).filter(v=>v.current&&v.suggestion&&v.current!==v.suggestion)
 const path=plain(value.reading_path),rhythm=plain(value.rhythm)
 return path||rhythm||Array.isArray(notes)?{path,rhythm,edits}:null
}
export function withAdvice(review,article){
 const advice=normalizeAdvice(review?.layout_advice)
 if(!advice||!Array.isArray(review?.issues))return review
 advice.edits=advice.edits.filter(x=>article.includes(x.current))
 const added=advice.edits.filter(x=>!review.issues.some(v=>{
  const q=plain(v?.quote)
  return q&&(q===x.current||q.length>=8&&(x.current.includes(q)||q.includes(x.current)))&&
   (v.fix===x.suggestion||v.severity==="high"||/支撑|引用|文献|引文/.test(v.type))
 }))
  .map(x=>({type:"排版与表达",severity:"medium",quote:x.current,detail:x.reason,fix:x.suggestion}))
 const revise=advice.edits.length>0&&review.verdict==="pass"
 return {...review,layout_advice:undefined,advice,issues:[...review.issues,...added],
  verdict:revise?"needs_revision":review.verdict,summary:revise?"建议先调整下列句子，再核对全文。":review.summary}
}
function pair(label,value,cls=""){
 return value?'<div class="suggest-line '+cls+'"><span>'+label+'</span><div>'+esc(value)+'</div></div>':""
}
function suggestion(v,i){
 return '<section class="edit-card"><h4>'+esc(v.label||"修改建议 "+(i+1))+'</h4>'+
  pair("原文",v.current,"before")+pair("建议",v.suggestion,"after")+pair("原因",v.reason)+'</section>'
}
export function adviceView(a,text){
 const cards=a.edits.map((v,i)=>{
  const at=text.indexOf(v.current)
  const line=at>=0&&at===text.lastIndexOf(v.current)?text.slice(0,at).split("\n").length:null
  return suggestion({...v,label:"建议 "+(i+1)+(line?"　·　第 "+line+" 行":at<0?"　·　请核对原句":"")},i)
 }).join("")
 return '<div class="advice-body">'+(a.note?'<p>'+esc(a.note)+'</p>':"")+
  pair("阅读顺序",a.path)+pair("段落节奏",a.rhythm)+cards+(!cards&&!a.note?'<p class="muted">没有需要逐句修改的建议。</p>':"")+'</div>'
}
// Match quotes against visible text, ignoring emphasis, whitespace and quote marks.
// A partial or repeated passage must not silently jump to the wrong paragraph.
function compact(s){
 return s.replace(/[\s*“”「」]/g,"")
}
function indexParagraph(el){
 const raw=el.textContent,map=[]
 for(let i=0;i<raw.length;i++)if(compact(raw[i]))map.push(i)
 return {el,map,text:compact(raw),spans:[]}
}
function locate(lines,quote){
 const key=compact(quote.replace(/^#{1,6}\s+/,""))
 if(!key.replace(/\[\d+\]/g,"")||/……|\.\.\./.test(key))return null
 let hit
 for(const [i,line] of lines.entries()){
  if(key.length<4&&line.text!==key)continue
  const start=line.text.indexOf(key)
  if(start<0)continue
  if(hit||start!==line.text.lastIndexOf(key))return null
  hit={n:i+1,start:line.map[start],end:line.map[start+key.length-1]+1}
 }
 return hit
}
// Mark the matching text without breaking bold text, inline references or headings.
function highlight(line,n){
 if(!line.spans.length)return
 const el=line.el
 el.dataset.line=n
 el.classList.add("has-note")
 el.tabIndex=0
 el.title="查看第 "+n+" 段的审核建议"
 const walk=document.createTreeWalker(el,NodeFilter.SHOW_TEXT)
 const nodes=[]
 while(walk.nextNode())nodes.push(walk.currentNode)
 let pos=0
 const spans=line.spans.sort((a,b)=>a.start-b.start)
 for(const node of nodes){
  const raw=node.data,out=document.createDocumentFragment()
  let prev=0
  for(const span of spans){
   const start=Math.max(prev,span.start-pos),end=Math.min(raw.length,span.end-pos)
   if(end<=start)continue
   if(start>prev)out.append(raw.slice(prev,start))
   const mark=document.createElement("mark")
   mark.textContent=raw.slice(start,end)
   out.append(mark)
   prev=end
  }
  if(prev){out.append(raw.slice(prev));node.replaceWith(out)}
  pos+=raw.length
 }
}
function groupIssues(lines,issues){
 const groups=[]
 for(const item of issues.filter(Boolean)){
  const quote=plain(item.quote),hit=locate(lines,quote)
  if(hit)lines[hit.n-1].spans.push(hit)
  const prev=groups.find(g=>hit&&g.hit?g.n===hit.n&&hit.start<g.hit.end&&hit.end>g.hit.start:
    quote&&quote===plain(g.items[0].quote))
  if(!prev)groups.push({n:hit?.n||0,hit,items:[item]})
  else if(!prev.items.some(x=>x.type===item.type&&x.fix===item.fix&&x.detail===item.detail))prev.items.push(item)
 }
 const rank=x=>x.severity==="high"?0:x.type==="排版与表达"?2:1
 for(const g of groups)g.items.sort((a,b)=>rank(a)-rank(b))
 return groups.sort((a,b)=>Number(b.items[0].severity==="high")-Number(a.items[0].severity==="high")||(a.n||Infinity)-(b.n||Infinity))
}
function draftCard({items,n},i){
 const [x,...more]=items
 const priority=x.severity==="high"
 const type=plain(x.type)||"审稿意见"
 const extra=more.filter(v=>v.fix!==x.fix||v.detail!==x.detail)
 const quote=plain(x.quote)
 return '<article class="issue'+(priority?' priority':'')+'" data-match="'+n+'" '+(n?'tabindex="0"':'')+'>'+
  '<div class="issue-meta"><span class="grade grade-'+(priority?'A':'C')+'">'+(i+1)+' · '+esc(type)+(priority?'　重点核实':'')+'</span>'+
  (n?'<button class="jump" data-jump="'+n+'">第 '+n+' 段 ↗</button>':'<small>'+(!quote||quote.startsWith("正文约")?'全文':'未定位，请核对原句')+'</small>')+'</div>'+
  (quote?'<p class="snippet">'+esc(quote)+'</p>':"")+
  pair("建议",plain(x.fix),"after")+pair("原因",plain(x.detail))+
  (extra.length?'<details class="related"><summary>同一处的其他意见 · '+extra.length+'</summary>'+
    extra.map(v=>pair(plain(v.type)||"补充",plain(v.fix),"after")+pair("原因",plain(v.detail))).join("")+'</details>':"")+'</article>'
}
function overview(r){
 const v=r.review,c=v.citation_check
 const ids=nums=>Array.isArray(nums)?nums.filter(Number.isInteger).map(n=>"["+n+"]").join(" "):""
 const used=[...new Set([...r.article.matchAll(/\[(\d+)\]/g)].map(m=>Number(m[1])))]
 const caution=v.issues.some(x=>x?.severity==="high"||/支撑|引用|文献|引文/.test(x?.type))
 const summary=caution?"请逐项核对原文和参考文献，尤其留意研究对象、接触条件和结论是否一致。":plain(v.summary)
 return '<details class="audit"><summary>审核概况与引文 · 已引 '+used.length+' 篇</summary>'+
  (r.valid?"":'<p class="warn">引文编号缺失或无效，请核实。</p>')+
  '<p>'+esc(summary)+'</p>'+pair("已引文献",ids(used))+pair("缺失编号",ids(c?.missing))+pair("未引文献",ids(c?.unused))+
  (v.advice?pair("阅读顺序",v.advice.path)+pair("段落节奏",v.advice.rhythm):"")+'</details>'
}
export function reviewView(r,reading,history,version,count){
 const old=r.initial&&r.before&&(r.initial.path||r.initial.rhythm||r.initial.edits?.length)?
  '<details class="audit"><summary>旧记录 · 改稿前的排版建议</summary>'+adviceView(r.initial,r.before)+'</details>':""
 return '<div class="writing draft-review"><div class="compare">'+
  '<section class="panel"><div class="pane-title">'+version+'<small>正文约 '+count+' 字</small></div>'+
  '<p class="hint">悬停或点选标记段落，查看对应建议。</p>'+
  '<div class="scroll-pane source" tabindex="0" aria-label="科普稿件">'+reading+
  '<details class="sources"><summary>参考文献</summary><pre>'+esc(r.bibliography)+'</pre></details></div></section>'+
  '<section class="panel"><div class="pane-title"><div class="switcher"><button id="showNotes" aria-pressed="true">审核建议</button>'+
  '<button id="showLog" aria-pressed="false">创作记录</button></div><small id="matchInfo"></small></div>'+
  '<p class="hint" id="noteHelp">点击段号回到原文。仅核对检索到的摘要，请复核全文。</p>'+
  '<div class="scroll-pane suggestions" tabindex="0" aria-label="科学性审核与引文检查"><div class="comments"></div>'+
  overview(r)+old+'</div><div id="draftLog" hidden>'+history+'</div></section></div></div>'
}
export function linkReview(root,r){
 const lines=[...root.querySelectorAll(".reading > *")].map(indexParagraph)
 const groups=groupIssues(lines,r.review.issues)
 lines.forEach((line,i)=>highlight(line,i+1))
 const find=s=>root.querySelector(s)
 const high=groups.filter(g=>g.items[0].severity==="high").length
 const notes=find("#showNotes"),log=find("#showLog")
 notes.textContent+=" · "+groups.length
 find("#matchInfo").textContent=high?"重点核实 "+high+" 处":""
 find(".comments").innerHTML=groups.map(draftCard).join("")||
  '<p class="empty">'+(r.ok?"本轮没有逐条修改建议，仍请核对原文。":"请先核对下方的审核概况和引文。")+'</p>'
 function showLog(on){
  notes.setAttribute("aria-pressed",String(!on))
  log.setAttribute("aria-pressed",String(on))
  find("#draftLog").hidden=!on
  find("#noteHelp").hidden=find(".suggestions").hidden=find("#matchInfo").hidden=on
 }
 notes.onclick=()=>showLog(false)
 log.onclick=()=>showLog(true)
 linkProof(root,()=>showLog(false))
}

const decisions=["待核","已核对","询问作者","误报"]
const grades={A:"需补正",B:"编辑核改",C:"与作者确认"}
function markedText(text,rows){
 const spans=[]
 for(const x of rows){
  if(!x.excerpt)continue
  const pos=text.indexOf(x.excerpt)
  if(pos>=0)spans.push([pos,pos+x.excerpt.length])
 }
 let from=0,out=""
 for(const [start,end] of spans.sort((a,b)=>a[0]-b[0])){
  if(end<=from)continue
  if(start>from)out+=esc(text.slice(from,start))
  out+="<mark>"+esc(text.slice(Math.max(from,start),end))+"</mark>"
  from=end
 }
 return out+esc(text.slice(from))
}
export function proofView(r,rows){
 const lines=r.text.split("\n"),doc=structure(r.text,r.media)
 const linked=new Map(),local=[],general=[]
 for(const [i,x] of rows.entries()){
  const n=Number.isInteger(x.line)&&x.line>0&&x.line<=lines.length?x.line:0
  if(n){
   if(!linked.has(n))linked.set(n,[])
   linked.get(n).push(x)
  }
  const ai=i>=r.rows.length
  const card='<article class="issue'+(ai?' ai-item':'')+'" data-kind="'+(ai?'ai':'local')+'" data-match="'+n+'" '+(n?'tabindex="0"':'')+'>'+
    '<div class="issue-meta"><span class="grade grade-'+(grades[x.grade]?x.grade:"C")+'">'+esc(grades[x.grade]||"请核对")+'</span>'+
    (n?'<button class="jump" data-jump="'+n+'">第 '+n+' 行 ↗</button>':'<small>全文</small>')+'</div><h4>'+esc(x.item)+'</h4>'+
    pair("原文",x.excerpt,"before")+pair("原因",x.reason)+pair("建议",x.action,"after")+
    '<label>处理意见<select data-n="'+i+'">'+decisions.map(k=>'<option '+((r.decisions[i]||"待核")===k?"selected":"")+'>'+k+'</option>').join("")+'</select></label></article>'
  if(n)local.push([n,card,ai])
  else general.push(card)
 }
 const source=sourceHtml(doc,linked,markedText)
 const mediaInfo=counts(doc)
 const aiCount=r.ai?.length||0
 const filter=aiCount?'<div class="switcher findings" aria-label="筛选建议"><button data-side="all" aria-pressed="true">全部 '+rows.length+'</button><button data-side="ai" aria-pressed="false">AI '+aiCount+'</button><button data-side="local" aria-pressed="false">规则 '+r.rows.length+'</button></div>':""
 return '<div class="compare"><section class="panel"><div class="pane-title"><h2>原稿</h2><small>'+lines.length+' 行'+(mediaInfo?" · "+esc(mediaInfo):"")+'</small></div><p class="hint">悬停或点选带标记的行，查看对应建议。</p>'+
  '<div class="scroll-pane source" aria-label="原稿正文" tabindex="0">'+source+'</div></section>'+
  '<section class="panel"><div class="pane-title"><h2>校对建议</h2><small id="matchInfo">逐行 '+local.length+' 项 · 全文 '+general.length+' 项</small></div>'+
  '<p class="hint">点行号回到原文。全文事项需单独核对。</p>'+filter+'<div class="scroll-pane suggestions" aria-label="校对建议列表" tabindex="0">'+
  local.sort((a,b)=>Number(b[2])-Number(a[2])||a[0]-b[0]).map(x=>x[1]).join("")+
  (general.length?'<h3 class="general-title">全文核对 · '+general.length+'</h3>'+general.join(""):"")+
  (!rows.length?'<p>未检出问题，请继续人工核对。</p>':"")+
  '</div></section></div><details class="panel checklist"><summary>完整初筛报告与人工清单</summary><pre>'+esc(r.report)+'</pre></details>'
}
export function linkProof(root,showNotes=null){
 const left=root.querySelector(".source"),right=root.querySelector(".suggestions")
 const lines=showNotes?left.querySelector(".reading").children:[]
 if(!showNotes)for(const row of left.querySelectorAll("[data-line]"))lines[Number(row.dataset.line)-1]=row
 const index=new Map()
 for(const card of right.querySelectorAll(".issue")){
  const n=Number(card.dataset.match)
  if(!n)continue
  if(!index.has(n))index.set(n,[])
  index.get(n).push(card)
 }
 let current=[]
 const filters=root.querySelectorAll("[data-side]")
 function filter(kind){
  filters.forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.side===kind)))
  right.querySelectorAll("[data-kind]").forEach(el=>el.hidden=kind!=="all"&&el.dataset.kind!==kind)
  const heading=right.querySelector(".general-title")
  if(heading)heading.hidden=kind==="ai"
  right.scrollTop=0
 }
 filters.forEach(b=>b.onclick=()=>filter(b.dataset.side))
 function show(n,origin,explicit=false){
  const line=lines[n-1],cards=index.get(n)
  if(!cards||!line)return
  if(showNotes&&right.hidden){if(!explicit)return;showNotes()}
  current.forEach(e=>e.classList.remove("linked"))
  if(cards.every(c=>c.hidden))filter("all")
  current=[line,...cards]
  current.forEach(e=>e.classList.add("linked"))
  root.querySelector("#matchInfo").textContent="第 "+n+(showNotes?" 段 · ":" 行 · ")+cards.filter(c=>!c.hidden).length+" 项建议"
  const pane=origin===left?right:left,target=origin===left?cards.find(c=>!c.hidden):line
  const area=pane.getBoundingClientRect(),box=target.getBoundingClientRect()
  if(box.top<area.top||box.bottom>area.bottom||explicit)pane.scrollTop+=box.top-area.top-8
  if(explicit&&matchMedia("(max-width:820px)").matches)pane.closest(".panel").scrollIntoView({block:"start"})
 }
 for(const pane of [left,right]){
  const activate=(e,explicit=false)=>{
   const el=e.target.closest(pane===left?".has-note":".issue")
   if(!el||e.type==="mouseover"&&e.relatedTarget instanceof Node&&el.contains(e.relatedTarget))return
   show(Number(el.dataset.line||el.dataset.match),pane,explicit)
  }
  pane.addEventListener("mouseover",e=>{if(matchMedia("(hover:hover)").matches)activate(e)})
  pane.addEventListener("focusin",e=>activate(e))
  pane.addEventListener("click",e=>{if(!e.target.closest("select,label,details,a"))activate(e,true)})
  pane.addEventListener("keydown",e=>{
   if((e.key==="Enter"||e.key===" ")&&e.target.matches(".has-note,.issue")){e.preventDefault();activate(e,true)}
  })
 }
}
