// Parse DOCX locally. The editor exposes the media that can be submitted for review.
// Short image references keep line numbers stable in the editor and report.
import {unzipSync,zipSync,strToU8,strFromU8} from "/zip.js"
const esc=v=>String(v??"").replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;").replaceAll('"',"&quot;")
const picture=/【插图(\d+)】/g
const safeImage=/^data:image\/(png|jpeg|gif|webp);base64,[a-zA-Z0-9+/]+=*$/
const limit=16*1024*1024
function fileType(a){
 const starts=(...b)=>b.every((v,i)=>a[i]===v)
 if(starts(137,80,78,71,13,10,26,10))return "png"
 if(starts(255,216,255))return "jpeg"
 if(starts(71,73,70,56))return "gif"
 if(starts(82,73,70,70)&&strFromU8(a.slice(8,12))==="WEBP")return "webp"
}
function asImage(bytes){
 const mime=fileType(bytes)
 if(!mime)return ""
 let s=""
 for(let i=0;i<bytes.length;i+=16384)s+=String.fromCharCode(...bytes.subarray(i,i+16384))
 return "data:image/"+mime+";base64,"+btoa(s)
}
export async function insertImages(files,media){
 const pictures=[...(media?.pictures||[])]
 let total=pictures.reduce((n,s)=>n+s.length*.75,0)
 const refs=[]
 for(const f of files){
  total+=f.size
  if(total>limit||pictures.length>=80)throw Error("请将图片合计控制在 16 MB、80 张以内。")
  const uri=asImage(new Uint8Array(await f.arrayBuffer()))
  if(!uri)throw Error("请使用 PNG、JPEG、GIF 或 WebP 图片。")
  refs.push("【插图"+pictures.push(uri)+"】")
 }
 return {media:{...media,pictures},text:refs.join("\n")}
}
function xml(bytes){
 const s=strFromU8(bytes)
 if(/<!DOCTYPE|<!ENTITY/i.test(s))throw Error("文档格式不支持")
 const doc=new DOMParser().parseFromString(s,"application/xml")
 if(doc.getElementsByTagName("parsererror").length)throw Error("无法读取 Word 结构，请另存为 DOCX 后重试。")
 return doc
}
const attr=(el,name)=>Array.from(el?.attributes||[]).find(a=>a.localName===name)?.value
const children=(el,name)=>Array.from(el.children).filter(x=>x.localName===name)
const first=(el,name)=>el.getElementsByTagNameNS("*",name)[0]
const natural=n=>Math.min(128,Math.max(1,parseInt(n,10)||1))
export async function readFile(f){
 if(!f||f.size>20*1024*1024)throw Error("请使用 20 MB 以内的文件")
 if(!/\.docx$/i.test(f.name))return {text:(await f.text()).replace(/\r\n?/g,"\n"),media:null}
 const body="word/document.xml",rel="word/_rels/document.xml.rels"
 let sum=0
 const names=new Set()
 const zip=unzipSync(new Uint8Array(await f.arrayBuffer()),{filter:x=>{
  if(x.name!==body&&x.name!==rel&&!/^word\/media\/[^/\\]+$/i.test(x.name))return false
  sum+=x.originalSize
  if(names.has(x.name)||names.size>=256||sum>limit+7000000||x.originalSize>(x.name.startsWith("word/media/")?limit:6000000))
   throw Error("Word 正文或附件过大，请压缩图片或拆分文档。")
  names.add(x.name)
  return true
 }})
 if(!zip[body])throw Error("无法读取 Word 正文")
 const root=first(xml(zip[body]),"body")
 if(!root)throw Error("无法读取 Word 正文")
 const pictures=[],tables=[],ids=new Map(),rels=new Map()
 let missing=0,bytes=0
 if(zip[rel])for(const r of xml(zip[rel]).getElementsByTagNameNS("*","Relationship")){
  if(attr(r,"TargetMode")==="External"||!attr(r,"Type")?.endsWith("/image"))continue
  const path=(attr(r,"Target")||"").replace(/^\/word\/|^\.\//,"")
  if(/^media\/[^\\/?#]+$/.test(path))rels.set(attr(r,"Id"),"word/"+path)
 }
 function embedded(node){
  for(const ref of node.getElementsByTagNameNS("*","blip"))if(attr(ref,"embed"))return rels.get(attr(ref,"embed"))
  return rels.get(attr(first(node,"imagedata"),"id"))
 }
 function image(node){
  const path=embedded(node)
  if(path&&zip[path]){
   if(!ids.has(path)){
    const uri=asImage(zip[path])
    if(uri)ids.set(path,pictures.push(uri))
   }
   if(ids.has(path)){
    bytes+=zip[path].length
    if(bytes>limit*2||pictures.length>80)throw Error("图片太多，请将文档分段导入。")
    return "【插图"+ids.get(path)+"】"
   }
  }
  missing++
  // A drawing made from Word shapes can contain readable text boxes even
  // when its vector layout is not available. Never reconstruct its arrows.
  const labels=Array.from(node.getElementsByTagNameNS("*","t"))
   .filter(el=>!el.closest("del,moveFrom")).map(el=>el.textContent.trim()).filter(Boolean)
  const labelText=labels.join(" / ").replace(/[\r\n\t|]/g," ")
  return "【图形未导入，请对照原件】"+(labelText?"【图形文字，连线待核　"+labelText+"】":"")
 }
 function inline(el){
  switch(el.localName){
  case "t":return el.textContent
  case "br":case "cr":return "\n"
  case "tab":return "\t"
  case "drawing":case "pict":case "object":return image(el)
  case "del":case "moveFrom":case "pPr":case "rPr":return ""
  case "AlternateContent":{
   // Word often pairs a vector DrawingML choice with a bitmap fallback.
   const options=Array.from(el.children)
   const best=options.find(o=>{
    const path=embedded(o)
    return path&&zip[path]&&fileType(zip[path])
   })
   return best?inline(best):options.length?inline(options[0]):""
  }
  default:return Array.from(el.children,inline).join("")
  }
 }
 function table(tbl){
  const rows=[],spans=[]
  let above=new Map()
  for(const tr of children(tbl,"tr")){
   const cells=[],below=new Map()
   const before=first(tr,"gridBefore")
   if(before)cells.push(...Array(natural(attr(before,"val"))).fill(""))
   for(const tc of children(tr,"tc")){
    const pr=children(tc,"tcPr")[0]
    const width=natural(pr&&attr(first(pr,"gridSpan"),"val"))
    const merge=pr&&first(pr,"vMerge"),col=cells.length
    const content=Array.from(tc.getElementsByTagNameNS("*","p"),p=>inline(p).trim()).filter(Boolean).join(" / ").replace(/[\n\t]+/g," ").replaceAll("|","\\|")
    const prev=above.get(col)
    if(merge&&attr(merge,"val")!=="restart"&&prev&&prev.w===width&&!content){
     prev.h++;below.set(col,prev)
    }else if(width>1||merge){
     const span={r:rows.length,c:col,w:width,h:1}
     spans.push(span)
     if(merge)below.set(col,span)
    }
    cells.push(content,...Array(width-1).fill(""))
    if(cells.length>128)throw Error("表格超过 128 列，请拆分后导入。")
   }
   rows.push(cells);above=below
  }
  if(!rows.length)return ""
  const width=rows.reduce((n,row)=>Math.max(n,row.length),1)
  if(width*rows.length>12000)throw Error("表格较大，请拆分后导入。")
  tables.push({height:rows.length,width,spans:spans.filter(s=>s.w>1||s.h>1)})
  rows.splice(1,0,Array(width).fill("---"))
  return rows.map(row=>"|"+row.concat(Array(width-row.length).fill("")).join("|")+"|").join("\n")
 }
 const lines=[]
 function walk(el){
  for(const node of el.children){
   if(node.localName==="p")lines.push(inline(node))
   else if(node.localName==="tbl")lines.push("",table(node),"")
   else if(["sdt","sdtContent","customXml","ins"].includes(node.localName))walk(node)
  }
 }
 walk(root)
 return {text:lines.join("\n").replace(/\r\n?/g,"\n"),media:{tables,pictures,missing}}
}

function cells(line){
 const s=line.trim()
 if(!s.includes("|"))return null
 return s.replace(/^\|/,"").replace(/(?<!\\)\|$/,"").split(/(?<!\\)\|/).map(s=>s.trim().replaceAll("\\|","|"))
}
function markdownHead(line){
 const c=cells(line)
 return c?.length&&c.every(s=>/^:?-{3,}:?$/.test(s))?c.length:0
}
function applySpans(block,meta){
 if(meta?.height!==block.rows.length||meta.width!==block.width)return
 for(const {r,c,w,h} of meta.spans){
  const busy=[]
  for(let y=r;y<r+h;y++)for(let x=c;x<c+w;x++)if(y!==r||x!==c)busy.push(block.rows[y]?.cells[x])
  // Never conceal new text entered into a formerly merged cell.
  if(busy.some(x=>!x||x.text))continue
  const cell=block.rows[r].cells[c]
  cell.w=w;cell.h=h
  busy.forEach(x=>x.skip=true)
 }
}
export function structure(text,media){
 const lines=text.split("\n"),blocks=[],separators=new Set(),tableLines=new Set()
 let tables=0,pictures=0,total=0
 const images=media?.pictures||[]
 for(const match of text.matchAll(picture)){
  const uri=images[Number(match[1])-1]
  if(uri){pictures++;total+=uri.length}
 }
 if(total>limit*3||pictures>160)throw Error("图像重复次数过多，请拆分文档。")
 for(let i=0;i<lines.length;){
  const line=lines[i],a=cells(line)
  const pipes=a&&markdownHead(lines[i+1]||"")===a.length&&(line.trim().startsWith("|")||a.length>1)
  const tabs=!pipes&&line.includes("\t")&&lines[i+1]?.includes("\t")
  if(!pipes&&!tabs){blocks.push({text:line,n:++i});continue}
  const block={rows:[],width:0,n:i+1}
  if(pipes)separators.add(i+2)
  while(i<lines.length){
   const row=pipes?cells(lines[i]):lines[i].includes("\t")?lines[i].split("\t"):null
   if(!row||pipes&&block.rows.length&&!lines[i].trim().startsWith("|")&&row.length!==a.length)break
   if(row.length>128)throw Error("表格超过 128 列，请拆分后导入。")
   tableLines.add(i+1)
   block.width=Math.max(block.width,row.length)
   block.rows.push({n:++i,cells:row.map(text=>({text}))})
   if(pipes&&block.rows.length===1)i++
  }
  if(block.width*block.rows.length>12000)throw Error("表格较大，请拆分后导入。")
  for(const row of block.rows)while(row.cells.length<block.width)row.cells.push({text:""})
  applySpans(block,media?.tables?.[tables])
  tables++
  blocks.push(block)
 }
 return {blocks,tables,pictures,images,separators,tableLines,missing:(text.match(/【图形未导入，请对照原件】/g)||[]).length}
}

function parts(text,images,plain,draw){
 let pos=0,out=""
 for(const m of text.matchAll(picture)){
  const i=Number(m[1]),uri=images[i-1]
  if(!uri||!safeImage.test(uri))continue
  out+=plain(text.slice(pos,m.index))+draw(i,uri)
  pos=m.index+m[0].length
 }
 return out+plain(text.slice(pos))
}
function inline(text,doc,plain=esc){
 return parts(text,doc.images,plain,(i,uri)=>'<img alt="插图 '+i+'" src="'+uri+'" loading="lazy" style="display:block;max-width:100%;height:auto;margin:12px auto;object-fit:contain">')
}
function tableHtml(block,doc,mark,attrs,color="#08756b"){
 const min=Math.min(1800,block.width*94)
 const formal=color==="#a63039"
 const rule=formal?"border-top:2px solid #263738;border-bottom:2px solid #263738;":""
 let html='<div class="table-wrap" style="max-width:100%;overflow-x:auto;margin:12px 0 18px"><table class="paper-table" style="'+rule+'width:100%;min-width:'+min+'px;border-collapse:collapse;line-height:1.65;font-size:14px;text-align:left;color:#203a3c"><tbody>'
 for(const [i,row] of block.rows.entries()){
  const tag=i?"td":"th"
  html+='<tr'+(attrs?attrs(row.n):"")+' style="background:'+(formal?"#fff":i?i%2?"#fff":"#f5f8f8":color)+';color:'+(formal||i?"inherit":"#fff")+'">'
  if(attrs)html+='<td class="line-no">'+row.n+'</td>'
  for(const cell of row.cells)if(!cell.skip){
   html+="<"+tag+(cell.w>1?' colspan="'+cell.w+'"':"")+(cell.h>1?' rowspan="'+cell.h+'"':"")+
    ' style="'+(formal?(i?"border:0;":"border:0;border-bottom:1px solid #263738;"):"border:1px solid #cfdedb;")+'padding:8px 10px;vertical-align:middle;overflow-wrap:anywhere;white-space:pre-wrap">'+
    inline(cell.text,doc,s=>mark?mark(s,row.n):esc(s))+"</"+tag+">"
  }
  html+="</tr>"
 }
 return html+"</tbody></table></div>"
}
const caption=s=>/^(?:图|表|Figure|Table)\s*[0-9一二三四五六七八九十]/i.test(s.trim())
export function sourceHtml(doc,linked=new Map(),marked=esc){
 const mark=(s,n)=>marked(s,linked.get(n)||[])
 function attrs(n){
  const notes=linked.get(n)
  return ' class="source-row'+(notes?' has-note':'')+'" data-line="'+n+'"'+(notes?' tabindex="0" aria-label="第 '+n+' 行，'+notes.length+' 条建议"':'')
 }
 return doc.blocks.map(b=>{
  if(b.rows)return tableHtml(b,doc,mark,attrs)
  if(!b.text.trim()&&!linked.has(b.n))return ""
  const cls=b.n===1||b.text.startsWith("# ")?" doc-title":caption(b.text)?" doc-caption":""
  return '<div'+attrs(b.n)+'><span class="line-no">'+b.n+'</span><span class="line-text'+cls+'">'+inline(b.text,doc,s=>mark(s,b.n))+'</span></div>'
 }).join("")
}
export function counts(doc){
 return [doc.tables?doc.tables+" 张表":"",doc.pictures?doc.pictures+" 张图":"",doc.missing?doc.missing+" 处图形未导入，请核对原件":""].filter(Boolean).join(" · ")
}
// The publishing engine receives plain text only. Substitute inert identifiers
// with our own escaped, self-contained blocks, never with imported HTML.
export async function publish(d,render){
 const doc=structure(d.text,d.media),color=({"发表定稿":"#a63039","学术蓝":"#305998","松石绿":"#08756b"})[d.theme]||"#08756b"
 const chunks=new Map(),prefix="SWBLOCK"+crypto.randomUUID().replaceAll("-","").replace(/\d/g,"X")+"Z"
 const text=doc.blocks.map(b=>{
  const isCaption=!b.rows&&caption(b.text)
  if(!b.rows&&!isCaption&&!/【插图\d+】/.test(b.text))return b.text
  const key=prefix+chunks.size+"END"
  chunks.set(key,b.rows?tableHtml(b,doc,null,null,color):
   '<p style="margin:'+(isCaption?'10px 0;font-size:14px;font-weight:600;color:#425960':'16px 0;font-size:16px')+';text-align:center;line-height:1.75">'+inline(b.text,doc)+'</p>')
  return key
 }).join("\n")
 let html,full
 if(d.theme==="发表定稿"){
  const p=await render("paper",{text,title:d.title,author:d.author,credits:d.credits,url:d.url})
  html=p.html;full=p.doc
 }else{
  html=text.split("\n").filter(s=>s.trim()).map((line,i)=>{
   const head=!i||/^#{1,6} /.test(line)
   return '<p style="margin:0 0 16px;line-height:1.95;font-size:'+(head?'19px;font-weight:700;color:'+color+';border-left:4px solid;padding-left:12px':'16px')+'">'+esc(line.replace(/^#{1,6} /,"")).replace(/\*\*(.+?)\*\*/g,"<strong>$1</strong>")+'</p>'
  }).join("")
  full='<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head><body style="max-width:760px;margin:24px auto;padding:0 12px">'+html+'</body></html>'
 }
 const orig=html
 if(chunks.size){
  const token=prefix+"[0-9]+END"
  html=html.replace(new RegExp("<p[^>]*>("+token+")</p>","g"),(_,s)=>chunks.get(s))
   .replace(new RegExp(token,"g"),s=>chunks.get(s))
 }
 const file=full.replace(orig,()=>html).replace(new RegExp(prefix+"[0-9]+END","g"),"图文稿件")
 return {text:d.text,media:d.media,theme:d.theme,html,doc:file}
}

const ns="http://schemas.openxmlformats.org/"
const office=ns+"officeDocument/2006/relationships"
const pkg=ns+"package/2006/relationships"
const rel=(id,type,path)=>'<Relationship Id="rId'+id+'" Type="'+office+'/'+type+'" Target="'+path+'"/>'
const links=s=>'<Relationships xmlns="'+pkg+'">'+s+'</Relationships>'
const run=s=>'<w:r><w:t xml:space="preserve">'+esc(s.replace(/[\x00-\x08\x0b\x0c\x0e-\x1f]/g,""))+'</w:t></w:r>'
const para=s=>'<w:p>'+s+'</w:p>'
export async function word(text,source=null){
 const doc=structure(source?.text??text,source?.media)
 const files={},images=new Map(),types=new Set()
 let rels="",counter=0
 for(const m of (source?.text||"").matchAll(picture)){
  const id=Number(m[1]),uri=doc.images[id-1]
  if(images.has(id)||!uri||!safeImage.test(uri))continue
  const ext=uri.slice(11,uri.indexOf(";"))
  const img=new Image()
  img.src=uri
  try{await img.decode()}catch{continue}
  const path="media/image"+id+"."+ext
  files["word/"+path]=Uint8Array.from(atob(uri.split(",")[1]),c=>c.charCodeAt(0))
  types.add(ext);rels+=rel(id,"image",path)
  images.set(id,[img.naturalWidth,img.naturalHeight])
 }
 function draw(id,maxWidth){
  if(!images.has(id))return run("【插图未导出】")
  const [w,h]=images.get(id),k=Math.min(1,maxWidth/w,710/h)
  const size='cx="'+Math.round(9525*w*k)+'" cy="'+Math.round(9525*h*k)+'"'
  const name='id="'+(++counter)+'" name="插图 '+id+'"'
  return '<w:r><w:drawing><wp:inline><wp:extent '+size+'/><wp:docPr '+name+'/>'+
   '<a:graphic><a:graphicData uri="'+ns+'drawingml/2006/picture"><pic:pic><pic:nvPicPr><pic:cNvPr '+name+'/><pic:cNvPicPr/></pic:nvPicPr>'+
   '<pic:blipFill><a:blip r:embed="rId'+id+'"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'+
   '<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext '+size+'/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr>'+
   '</pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r>'
 }
 const line=(s,w=540)=>para(parts(s,doc.images,run,id=>draw(id,w)))
 function table(b){
  const width=Math.floor(8500/b.width),merges=new Map(),formal=source?.theme==="发表定稿"
  let rows=""
  for(const [r,row] of b.rows.entries()){
   rows+="<w:tr>"
   for(const [c,cell] of row.cells.entries()){
    const continued=merges.get(c)?.until>=r
    if(cell.skip&&!continued)continue
    const span=continued?merges.get(c).w:cell.w||1
    if(cell.h>1)merges.set(c,{w:span,until:r+cell.h-1})
    rows+='<w:tc><w:tcPr><w:tcW w:w="'+span*width+'" w:type="dxa"/>'+
     (span>1?'<w:gridSpan w:val="'+span+'"/>':"")+(continued?'<w:vMerge/>':cell.h>1?'<w:vMerge w:val="restart"/>':"")+
     (r?"":formal?'<w:tcBorders><w:bottom w:val="single" w:sz="6" w:color="263738"/></w:tcBorders>':'<w:shd w:fill="DDF2EC"/>')+'</w:tcPr>'+line(cell.text,Math.max(1,span*width/15-10))+'</w:tc>'
   }
   rows+="</w:tr>"
  }
  const borders=(formal?["top","bottom"]:["top","left","bottom","right","insideH","insideV"]).map(s=>'<w:'+s+' w:val="single" w:sz="'+(formal?12:5)+'" w:color="'+(formal?"263738":"9FB9B5")+'"/>').join("")
  return '<w:tbl><w:tblPr><w:tblW w:w="8500" w:type="dxa"/><w:tblBorders>'+borders+'</w:tblBorders></w:tblPr><w:tblGrid>'+('<w:gridCol w:w="'+width+'"/>').repeat(b.width)+'</w:tblGrid>'+rows+'</w:tbl>'
 }
 let body=text&&source?text.split("\n").map(s=>para(run(s))).join("")+'<w:p><w:r><w:br w:type="page"/></w:r></w:p>'+para(run("原稿对照")):""
 body+=doc.blocks.map(b=>b.rows?table(b):line(b.text)).join("")
 const xml=(path,s)=>{files[path]=strToU8('<?xml version="1.0" encoding="UTF-8"?>'+s)}
 xml("[Content_Types].xml",'<Types xmlns="'+ns+'package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'+
  [...types].map(ext=>'<Default Extension="'+ext+'" ContentType="image/'+ext+'"/>').join("")+
  '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
 xml("_rels/.rels",links(rel(1,"officeDocument","word/document.xml")))
 if(rels)xml("word/_rels/document.xml.rels",links(rels))
 xml("word/document.xml",'<w:document xmlns:w="'+ns+'wordprocessingml/2006/main" xmlns:r="'+office+'" xmlns:a="'+ns+'drawingml/2006/main" xmlns:wp="'+ns+'drawingml/2006/wordprocessingDrawing" xmlns:pic="'+ns+'drawingml/2006/picture"><w:body>'+body+'<w:p/></w:body></w:document>')
 return zipSync(files,{level:3})
}
