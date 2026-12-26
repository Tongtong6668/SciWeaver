import {readFileSync,writeFileSync} from "node:fs";
// Cloudflare caches .js and .css independently of HTML. Publish a new URL
// whenever a dependency changes, including the imports inside the entry module.
import {createHash} from "node:crypto";
const hash=data=>createHash("sha256").update(data).digest("hex").slice(0,16);
const read=name=>readFileSync("dist/"+name,"utf8");
const asset=(name,data=read(name))=>{
 const path="/"+name.replace(/\.(js|css)$/, "."+hash(data)+".$1");
 writeFileSync("dist"+path,data);
 return path;
};
// A prompt update must invalidate the worker and the entry script as well.
const worker=asset("engine.js",read("engine.js").replace("__PROMPT_VERSION__",hash(read("runtime/prompts.py"))));
const withZip=path=>read(path).replace('"/zip.js"',JSON.stringify(asset("zip.js")))
const manuscript=asset("manuscript.js",withZip("manuscript.js"))
const app=asset("app.js",read("app.js")
 .replace('"/records.js"',JSON.stringify(asset("records.js")))
 .replace('"/review.js"',JSON.stringify(asset("review.js",read("review.js").replace('"/manuscript.js"',JSON.stringify(manuscript)))))
 .replace('"/profiles.js"',JSON.stringify(asset("profiles.js")))
 .replace('"/short.js"',JSON.stringify(asset("short.js")))
 .replace('"/lab.js"',JSON.stringify(asset("lab.js")))
 .replace('"/manuscript.js"',JSON.stringify(manuscript))
 .replace('"/audit.js"',JSON.stringify(asset("audit.js")))
 .replace('"/checks.js"',JSON.stringify(asset("checks.js")))
 .replace('"/engine.js"',JSON.stringify(worker)));
writeFileSync("dist/index.html",read("index.html")
 .replace('"/style.css"',JSON.stringify(asset("style.css")))
 .replace('"/app.js"',JSON.stringify(app)));
