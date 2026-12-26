// Match the short text policy used in the local model workspace.
// Only simple prose without manuscript structure is eligible. Never mark a
// short passage as a completed scientific, numerical, ethics or figure audit.
function plain(d){
 return !d.materials?.trim()&&!d.media?.pictures?.length&&!/[【】|\t]/u.test(d.text)
}
export function isGreeting(d){
 return plain(d)&&/^(?:你好呀?|您好|你们好|大家好|在吗|早上好|晚上好|hi|hello|hello world|测试一下|测试)[!！。？?~～，,.\s]*$/iu.test(d.text.trim())
}
export function isShort(d){
 const text=d.text.trim()
 return plain(d)&&text.length>0&&text.length<=160&&d.text.split("\n").length<=2&&
  !/摘要|方法|目的|结果|结论|研究|患者|伦理|基金|统计|知情|病例|投稿|一稿多投|重复发表|同时投稿|作者|关键[词字]|参考文献|临床|试验|入组|纳入|排除|[0-9%％<=>≤≥±]|[图表]\s*[一二三四五六七八九十]|abstract|results?|methods?|conclusions?|clinical|study|patients?/iu.test(text)
}
