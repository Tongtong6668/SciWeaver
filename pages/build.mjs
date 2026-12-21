import {mkdirSync,cpSync,copyFileSync,readFileSync,writeFileSync} from "node:fs";
mkdirSync("dist/runtime",{recursive:true});
cpSync("web","dist",{recursive:true});
for(const f of ["pyodide.mjs","pyodide.asm.mjs","pyodide.asm.wasm","python_stdlib.zip","pyodide-lock.json"])
 copyFileSync("node_modules/pyodide/"+f,"dist/runtime/"+f);
copyFileSync("node_modules/fflate/esm/browser.js","dist/zip.js");
for (let path of ["agents/proofreader","rendering/publication","llm/prompts","agents/ai_proofreader"]){
 let src=readFileSync("../sciweaver/"+path+".py","utf8").replaceAll("\r","");
 if(path.endsWith("/publication"))src=src.replace("from PIL import Image","").replace(/def _qr_image[\s\S]*?\n(?=def )/,"def _qr_image(data): raise ValueError('QR not enabled')\n");
 if(path.endsWith("/ai_proofreader"))src=src.match(/SYSTEM = """[\s\S]*?"""/)[0];
 writeFileSync("dist/runtime/"+path.split("/")[1]+".py",src);
}
