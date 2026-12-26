// Local evidence only. No submission database, duplicate detection service or
// journal threshold is implied by a sentence in a manuscript.
const escape=s=>String(s??"").replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;").replaceAll('"',"&quot;")
const decimal="(100(?:\\.0+)?|\\d{1,2}(?:\\.\\d+)?)\\s*[%％]"
function percents(s,pattern){
 const values=new Set(Array.from(s.matchAll(new RegExp(pattern+decimal,"g")),m=>Number(m[1])))
 return values.size===1?[...values][0]:null
}
const pct=x=>x==null?"未提供":x+"%"
function manual(x){
 if(x===""||x==null)return null
 const n=Number(x)
 if(!Number.isFinite(n)||n<0||n>100)throw Error("复制比和上限请填写 0 到 100 之间的数值。")
 return n
}
export function screen(d){
 const materials=d.materials||"",manuscript=d.text.split(/^\s*(?:参考文献|References)\s*[：:]?\s*$/mi)[0]
 const rows=manuscript.split("\n")
 const find=re=>{
  const i=rows.findIndex(s=>re.test(s))
  if(i<0)return null
  const s=rows[i],at=s.search(re)
  return {line:i+1,quote:s.slice(Math.max(0,at-22),at+80).trim()}
 }
 const approval=find(/伦理(?:审查|审理|审批|委员|批件|批准|批号|审核)|[Ee]thics? (?:committee|approval)|\bIRB\b/i)
 const consent=find(/知情同意|informed consent/i)
 const exempt=find(/(?:免除|豁免|免于|无需).{0,12}伦理(?:审查|审批|委员会批准)|伦理(?:审查|审批).{0,10}(?:获豁免|予以豁免)|ethics approval was (?:waived|not required)/i)
 const codeMarker=/(?:伦理(?:审查|审批|批件|批准|审核)?(?:号|编号|文号)|批件(?:编号|号)|批准(?:文号|号|编号)|审批(?:号|编号)|批号|审批文号|(?:IRB|approval)\s*(?:No\.?|number|ID))[\s:：为（(]*([A-Za-z0-9\-－/〔〕【】字第号年月日（）()]{3,60})/i
 const code=s=>{
  const id=s.match(codeMarker)?.[1]||s.match(/(?:伦理委员会|伦理审查|伦理批准).{0,22}?[（(](?:编号[：:]?)?([A-Za-z\d\-\/]{4,40})[）)]/)?.[1]
  return id&&/\d/.test(id)?id.replace(/[）)]$/,""):""
 }
 const approvalText=rows.filter((s,i)=>/伦理|IRB|ethics/i.test(s)||/伦理|IRB|ethics/i.test(rows[i-1]||"")).join("\n")
 const number=code(approvalText),other=code(materials)
 const org=find(/(?:医院|大学|研究院|中心|所|学校|机构).{0,12}伦理(?:审查)?委员会|ethics committee of/i)
 const letter=/未(?:一稿多投|同时投稿|重复投稿|在其他.{0,8}发表)|未向其他(?:刊物|期刊|杂志)投稿|无一稿多投|不存在.{0,8}(?:一稿多投|重复投稿)|独家投稿|仅投(?:贵刊|本刊)|not (?:been published|under consideration|submitted elsewhere)/i
 const declaration=find(letter),letterMatch=materials.match(letter)
 const risk=find(/(?:本研究|本试验|本实验).{0,12}(?:未取得|未获得|未申请|未经|未通过).{0,10}伦理(?:审查|批准|审批|委员会)/)
 const trial=find(/(?:本研究|本实验|本试验).{0,24}(?:动物实验|动物试验|随机对照临床试验)|(?:大鼠|小鼠|实验兔).{0,14}随机分为|(?:纳入|选取).{0,24}患者.{0,15}随机分为/)
 const explicitApproval=find(/经.{0,35}伦理(?:审查)?委员会.{0,10}(?:通过|批准|同意)|获得.{0,22}伦理批准/)
 const noId=!number&&!exempt&&(explicitApproval||trial)
 const duplicate=find(/(?:本稿|本文|本次投稿).{0,6}(?:正在同时投稿|已同时投至|存在一稿多投情况)/)
 const conflict=number&&other&&number!==other
 const hold=d.ethics==="未核验"&&(conflict||!exempt&&(risk||noId))
 const ratio=manual(d.similarity)??percents(materials,"(?:^|[\\n\\s，,；;])(?:总文字复制比|全文复制比|文字复制比|总复制比|复制比|总相似比|总相似度)[ ：:\\t]*")
 const limit=manual(d.limit)??percents(materials,"(?:编辑部|本刊|期刊|稿约)(?:要求|规定|设定的)?[ ：:\\t]*(?:文字)?复制比(?:上限|阈值|不得超过|不超过|≤)[ ：:\\t]*")
 const stopEthics=d.ethics==="缺失或不匹配"||hold
 const stopLetter=d.submission==="发现重复投稿或发表线索"||duplicate
 const ctx={ethics:stopEthics?"缺失或不匹配":d.ethics,submission:stopLetter?"发现重复投稿或发表线索":d.submission,similarity:ratio,limit,ai_policy:true}
 const items=[
  {name:"伦理审批",state:stopEthics?"暂停核对":d.ethics!=="未核验"?"人工记录":exempt?"有豁免表述":number?"检出批号":approval?"待补批号":"待核实",hit:risk||explicitApproval||approval||trial,
   info:[number?"正文批号 "+number:exempt?"请核对豁免依据。":"未识别到伦理批号。",org?"检出机构表述。":"请核对审批机构。",consent?"检出知情同意表述。":"请核对知情同意或豁免。",other?"材料批号 "+other+"。":"",conflict?"两处编号不同，须核对是否同一批件。":"",d.ethics==="未核验"?"待对照批件原件、题目、对象与日期。":"人工记录为"+d.ethics+"。"].join(" ")},
  {name:"投稿声明",state:stopLetter?"暂停核对":d.submission==="已核验"?"人工记录":letterMatch||declaration?"检出声明":"待核实",hit:duplicate||declaration,
   info:(letterMatch?"补充材料中检出声明。":declaration?"稿件中检出声明。":"未检出独家投稿声明，请核对投稿信。")+"不能据此排除重复投稿或发表。"+(d.submission==="未核验"?"":"人工记录为"+d.submission+"。")},
  {name:"复制比",state:ratio==null||limit==null?"待核实":ratio>limit?"超过上限":"未超过上限",
   info:"报告值 "+pct(ratio)+"，编辑部上限 "+pct(limit)+"。依据所提供的数值比较，未连接查重库。"}
 ]
 return {items,ctx}
}
export function checks(items,active){
 if(!items?.length)return ""
 return '<details class="audit checks" '+(active?'open':'')+'><summary>前置核对　'+items.map(x=>escape(x.name+" · "+x.state)).join("　")+'</summary><div>'+
  items.map(x=>'<section><strong>'+escape(x.name)+'</strong><p>'+escape(x.info)+'</p>'+(x.hit?'<small>第 '+x.hit.line+' 行　'+escape(x.hit.quote)+'</small>':"")+'</section>').join("")+'</div></details>'
}
