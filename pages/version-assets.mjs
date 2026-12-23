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
const worker=asset("engine.js");
const app=asset("app.js",read("app.js")
 .replace('"/profiles.js"',JSON.stringify(asset("profiles.js")))
 .replace('"/zip.js"',JSON.stringify(asset("zip.js")))
 .replace('"/engine.js"',JSON.stringify(worker)));
writeFileSync("dist/index.html",read("index.html")
 .replace('"/style.css"',JSON.stringify(asset("style.css")))
 .replace('"/app.js"',JSON.stringify(app)));
