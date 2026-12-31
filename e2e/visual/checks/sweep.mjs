// SPDX-License-Identifier: AGPL-3.0-only
// Repeatable visual check (sweep). SITE=https://host CHROME=/path/to/chrome OUT=dir node sweep.mjs
const SITE = process.env.SITE || "https://pvizgenerator.com";
const CHROME = process.env.CHROME || "C:/Program Files/Google/Chrome/Application/chrome.exe";
import { spawn } from "node:child_process";
import fs from "node:fs";
const out = process.env.OUT || "./checks-out"; fs.mkdirSync(out, { recursive: true });
const chrome = spawn(CHROME, ["--headless=new","--disable-gpu","--remote-debugging-port=9335","--user-data-dir="+out+"/prof","about:blank"],{stdio:"ignore"});
const sleep=(ms)=>new Promise(r=>setTimeout(r,ms));
let tabs; for(let i=0;i<40;i++){try{tabs=await(await fetch("http://127.0.0.1:9335/json")).json();if(tabs.length)break}catch{}await sleep(250)}
const ws=new WebSocket(tabs.find(t=>t.type==="page").webSocketDebuggerUrl); await new Promise(r=>ws.onopen=r);
let id=0;const p=new Map();let events=[];
ws.onmessage=m=>{const d=JSON.parse(m.data);if(d.id&&p.has(d.id)){p.get(d.id)(d);p.delete(d.id)}else if(d.method)events.push(d)};
const send=(method,params={})=>new Promise(res=>{const i=++id;p.set(i,res);ws.send(JSON.stringify({id:i,method,params}))});
await send("Page.enable");await send("Network.enable");await send("Log.enable");await send("Runtime.enable");
await send("Emulation.setEmulatedMedia",{features:[{name:"prefers-color-scheme",value:process.env.SCHEME||"light"}]});
const BASE=SITE;
const demos="alamofire arrow bookstack eshop fastify flask gitbucket gson jq leveldb lobsters prometheus pviz supermemory tokio".split(" ").map(s=>"/demos/"+s);
const pages=[["/",...[]],["/demos"],["/demos/archive"],["/explorer"],["/signup"],["/faq"],["/blog"],["/showcase/archive"],...demos.map(d=>[d])].map(x=>x[0]);
const widths=[320,768,1024,1920];
const expr=`(() => { const de=document.documentElement,vw=de.clientWidth;
 const wide=[...document.querySelectorAll('body *')].filter(e=>{const r=e.getBoundingClientRect();return r.width>0&&r.right>vw+2&&getComputedStyle(e).position!=='fixed'&&!e.closest('[class*=overflow-x],[class*=overflow-auto],table')}).slice(0,3).map(e=>e.tagName.toLowerCase()+'.'+String(e.className).slice(0,40)+' r='+Math.round(e.getBoundingClientRect().right));
 const clippedEls=[...document.querySelectorAll('h1,h2,h3,p,a,button,td,th,li,span')].filter(e=>!e.classList.contains('sr-only')&&e.getBoundingClientRect().width>2&&e.scrollWidth>e.clientWidth+2&&getComputedStyle(e).overflowX==='hidden'&&getComputedStyle(e).textOverflow!=='ellipsis'); const clipped=clippedEls.length; const clippedText=clippedEls.slice(0,2).map(e=>e.textContent.trim().slice(0,40));
 const broken=[...document.images].filter(i=>i.complete&&i.naturalWidth===0).length;
 const pe=performance.getEntriesByType('navigation')[0]; const res=performance.getEntriesByType('resource');
 return JSON.stringify({ovX:de.scrollWidth>vw+1,wide,clipped,clippedText,broken,h:de.scrollHeight,kb:Math.round((res.reduce((a,r)=>a+(r.transferSize||0),0)+(pe?pe.transferSize:0))/1024),reqs:res.length,dcl:Math.round(pe?pe.domContentLoadedEventEnd:0)})})()`;
const rows=[];
for(const w of widths){
 for(const path of pages){
  if((w===320||w===768)===false && !["/","/demos","/demos/flask","/demos/archive"].includes(path)) continue;
  events=[];
  await send("Emulation.setDeviceMetricsOverride",{width:w,height:900,deviceScaleFactor:1,mobile:w<700});
  await send("Page.navigate",{url:BASE+path}); await sleep(3500);
  const r=await send("Runtime.evaluate",{returnByValue:true,expression:expr});
  const info=JSON.parse(r.result.result.value);
  const errs=events.filter(e=>(e.method==="Runtime.exceptionThrown")||(e.method==="Log.entryAdded"&&["error"].includes(e.params.entry.level))||(e.method==="Network.loadingFailed")||(e.method==="Network.responseReceived"&&e.params.response.status>=400)).map(e=>e.method.split('.')[1]+':'+(e.params.response?.url||e.params.entry?.text||e.params.errorText||'').slice(0,90));
  rows.push({w,path,...info,errs:errs.slice(0,3)});
  if([1024,1920].includes(w)&&path==="/") { const s=await send("Page.captureScreenshot",{format:"png",clip:{x:0,y:0,width:w,height:1000,scale:1}}); fs.writeFileSync(`${out}/w${w}-home.png`,Buffer.from(s.result.data,"base64")); }
  if([768].includes(w)&&["/","/demos/flask"].includes(path)) { const s=await send("Page.captureScreenshot",{format:"png",clip:{x:0,y:0,width:w,height:1400,scale:1}}); fs.writeFileSync(`${out}/w${w}-${path.replace(/\W/g,'_')}.png`,Buffer.from(s.result.data,"base64")); }
 }
}
fs.writeFileSync(out+"/sweep.json",JSON.stringify(rows,null,1));
console.log("done",rows.length); ws.close(); chrome.kill(); process.exit(0);
