const esc=x=>String(x??"").replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;").replaceAll('"',"&quot;")
const plain=x=>typeof x==="string"?x.trim():""
export const editorial="按手机阅读场景检查标题是否具体、开头是否直接回答、上下段是否衔接、长段能否拆分、同层级的做法是否方便扫读、措辞是否自然。避免生硬转场和论文点评。保留数字、单位、条件、证据强度、引文、文献和编号层级。只提出具体且必要的修改，不虚构事实或原句。"
export const reviewFormat=editorial+' 在原有科学审核 JSON 中追加 layout_advice 对象，结构为 {"reading_path":"一句话概括阅读顺序","rhythm":"一句具体分段建议或节奏评价","text_edits":[{"current":"正文里可逐字找到的原句","suggestion":"可直接替换的改句","reason":"简短说明"}]}。最多五条，确实需要改才列入 text_edits，否则为空数组。没有科学阻断且有必要修改时返回 needs_revision，科学性 blocked 优先。'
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
 const added=advice.edits.filter(x=>!review.issues.some(v=>v?.quote===x.current&&v.fix===x.suggestion))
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
export function reviewView(r){
 const v=r.review,c=v.citation_check
 const ids=nums=>Array.isArray(nums)?nums.filter(Number.isInteger).map(n=>"["+n+"]").join(" "):""
 const report=v.issues.map((x,i)=>suggestion({label:(i+1)+" · "+(plain(x.type)||"审稿意见")+(x.severity==="high"?"　重点核实":""),current:plain(x.quote),suggestion:plain(x.fix),reason:plain(x.detail)},i)).join("")
 return '<details class="audit" '+(r.ok?"":"open")+'><summary>科学性审核与引文检查 · '+v.issues.length+' 项</summary>'+
  (r.valid?"":'<p class="warn">引文编号缺失或无效，请核实。</p>')+
  '<p>'+esc(plain(v.summary))+'</p>'+pair("已引文献",ids(c?.referenced))+pair("缺失编号",ids(c?.missing))+pair("未引文献",ids(c?.unused))+
  (v.advice?pair("阅读顺序",v.advice.path)+pair("段落节奏",v.advice.rhythm):"")+report+'</details>'+
  (r.initial?'<details class="audit"><summary>回看改稿前的 AI 建议</summary>'+adviceView(r.initial,r.before)+'</details>':"")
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
 const lines=r.text.split("\n")
 const linked=new Map(),local=[],general=[]
 for(const [i,x] of rows.entries()){
  const n=Number.isInteger(x.line)&&x.line>0&&x.line<=lines.length?x.line:0
  if(n){
   if(!linked.has(n))linked.set(n,[])
   linked.get(n).push(x)
  }
  const card='<article class="issue" data-match="'+n+'" '+(n?'tabindex="0"':'')+'>'+
    '<div class="issue-meta"><span class="grade grade-'+(grades[x.grade]?x.grade:"C")+'">'+esc(grades[x.grade]||"请核对")+'</span>'+
    (n?'<button class="jump" data-jump="'+n+'">第 '+n+' 行 ↗</button>':'<small>全文</small>')+'</div><h4>'+esc(x.item)+'</h4>'+
    pair("原文",x.excerpt,"before")+pair("原因",x.reason)+pair("建议",x.action,"after")+
    '<label>处理意见<select data-n="'+i+'">'+decisions.map(k=>'<option '+((r.decisions[i]||"待核")===k?"selected":"")+'>'+k+'</option>').join("")+'</select></label></article>'
  if(n)local.push([n,card])
  else general.push(card)
 }
 const source=lines.map((line,i)=>{
  const issues=linked.get(i+1)
  return '<div class="source-row'+(issues?" has-note":"")+'" data-line="'+(i+1)+'" '+(issues?'tabindex="0" role="button" aria-label="第 '+(i+1)+' 行，'+issues.length+' 条建议，'+esc(line)+'"':'')+'>'+
   '<span class="line-no">'+(i+1)+'</span><span class="line-text">'+(issues?markedText(line,issues):esc(line))+'</span></div>'
 }).join("")
 return '<div class="compare"><section class="panel"><div class="pane-title"><h2>原稿</h2><small>'+lines.length+' 行</small></div><p class="hint">悬停或点选带标记的行，查看对应建议。</p>'+
  '<div class="scroll-pane source" aria-label="原稿正文" tabindex="0">'+source+'</div></section>'+
  '<section class="panel"><div class="pane-title"><h2>校对建议</h2><small id="matchInfo">逐行 '+local.length+' 项 · 全文 '+general.length+' 项</small></div>'+
  '<p class="hint">点行号回到原文。全文事项需单独核对。</p><div class="scroll-pane suggestions" aria-label="校对建议列表" tabindex="0">'+
  local.sort((a,b)=>a[0]-b[0]).map(x=>x[1]).join("")+
  (general.length?'<h3 class="general-title">全文核对 · '+general.length+'</h3>'+general.join(""):"")+
  (!rows.length?'<p>未检出问题，请继续人工核对。</p>':"")+
  '</div></section></div><details class="panel checklist"><summary>完整初筛报告与人工清单</summary><pre>'+esc(r.report)+'</pre></details>'
}
export function linkProof(root){
 const left=root.querySelector(".source"),right=root.querySelector(".suggestions")
 const index=new Map()
 for(const card of right.querySelectorAll(".issue")){
  const n=Number(card.dataset.match)
  if(!n)continue
  if(!index.has(n))index.set(n,[])
  index.get(n).push(card)
 }
 let current=[]
 function show(n,origin,explicit=false){
  const line=left.children[n-1],cards=index.get(n)
  if(!cards||!line)return
  current.forEach(e=>e.classList.remove("linked"))
  current=[line,...cards]
  current.forEach(e=>e.classList.add("linked"))
  root.querySelector("#matchInfo").textContent="第 "+n+" 行 · "+cards.length+" 项建议"
  const pane=origin===left?right:left,target=origin===left?cards[0]:line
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
  pane.addEventListener("click",e=>{if(!e.target.closest("select,label"))activate(e,true)})
  pane.addEventListener("keydown",e=>{
   if((e.key==="Enter"||e.key===" ")&&e.target.matches(".has-note,.issue")){e.preventDefault();activate(e,true)}
  })
 }
}
