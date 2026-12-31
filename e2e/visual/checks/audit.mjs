// SPDX-License-Identifier: AGPL-3.0-only
// Repeatable visual check (audit). SITE=https://host CHROME=/path/to/chrome OUT=dir node audit.mjs
const SITE = process.env.SITE || "https://pvizgenerator.com";
const CHROME = process.env.CHROME || "C:/Program Files/Google/Chrome/Application/chrome.exe";
import { spawn } from "node:child_process";
const chrome = spawn(CHROME, ["--headless=new","--disable-gpu","--remote-debugging-port=9334","--user-data-dir="+(process.env.OUT||"./checks-out")+"/prof","about:blank"],{stdio:"ignore"});
const sleep=(ms)=>new Promise(r=>setTimeout(r,ms));
let tabs; for(let i=0;i<40;i++){try{tabs=await(await fetch("http://127.0.0.1:9334/json")).json();if(tabs.length)break}catch{}await sleep(250)}
const ws=new WebSocket(tabs.find(t=>t.type==="page").webSocketDebuggerUrl); await new Promise(r=>ws.onopen=r);
let id=0;const p=new Map();ws.onmessage=m=>{const d=JSON.parse(m.data);if(d.id&&p.has(d.id)){p.get(d.id)(d);p.delete(d.id)}};
const send=(method,params={})=>new Promise(res=>{const i=++id;p.set(i,res);ws.send(JSON.stringify({id:i,method,params}))});
const expr=`(() => {
  const cv=document.createElement('canvas');cv.width=cv.height=1;const cx=cv.getContext('2d',{willReadFrequently:true});
  const parse=c=>{cx.clearRect(0,0,1,1);cx.fillStyle='rgba(0,0,0,0)';cx.fillStyle=c;cx.fillRect(0,0,1,1);const d=cx.getImageData(0,0,1,1).data;return {r:d[0],g:d[1],b:d[2],a:d[3]/255}};
  const lum=({r,g,b})=>{const f=v=>{v/=255;return v<=.03928?v/12.92:Math.pow((v+.055)/1.055,2.4)};return .2126*f(r)+.7152*f(g)+.0722*f(b)};
  const bgOf=e=>{let n=e;while(n){const c=parse(getComputedStyle(n).backgroundColor);if(getComputedStyle(n).backgroundImage!=='none')return null;if(c.a>0.5)return c;n=n.parentElement}return {r:2,g:6,b:23,a:1}};
  const bad=new Map();let total=0;
  for(const e of document.querySelectorAll('body *')){
    if(![...e.childNodes].some(n=>n.nodeType===3&&n.textContent.trim().length>2))continue;
    const r=e.getBoundingClientRect(); if(!r.width||!r.height)continue;
    const cs=getComputedStyle(e); if(cs.visibility==='hidden'||+cs.opacity===0)continue;
    const fg=parse(cs.color), bg=bgOf(e); if(!bg)continue; total++; // text on a gradient or picture: its colour cannot be read here
    const L1=lum(fg),L2=lum(bg),ratio=(Math.max(L1,L2)+.05)/(Math.min(L1,L2)+.05);
    const size=parseFloat(cs.fontSize), large=size>=24||(size>=18.66&&+cs.fontWeight>=700);
    if(ratio<(large?3:4.5)){const k=cs.color+' on '+getComputedStyle(e).backgroundColor+' ~'+ratio.toFixed(2)+' '+size+'px';const o=bad.get(k)||{n:0,ex:e.textContent.trim().slice(0,40)};o.n++;bad.set(k,o)}
  }
  const imgs=[...document.images];
  return JSON.stringify({textEls:total,lowContrast:[...bad.entries()].sort((a,b)=>b[1].n-a[1].n).slice(0,6).map(([k,v])=>v.n+'x '+k+' "'+v.ex+'"'),
    h1:document.querySelectorAll('h1').length,imgNoAlt:imgs.filter(i=>!i.hasAttribute('alt')).length,imgEmptyAlt:imgs.filter(i=>i.alt==='').length,imgs:imgs.length,
    unlabeledBtns:[...document.querySelectorAll('button,a')].filter(e=>!(e.innerText||'').trim()&&!e.getAttribute('aria-label')&&!e.title).length,
    lang:document.documentElement.lang, desc:!!document.querySelector('meta[name=description]'), canon:!!document.querySelector('link[rel=canonical]'), og:!!document.querySelector('meta[property="og:image"]')});
})()`;
await send("Emulation.setEmulatedMedia",{features:[{name:"prefers-color-scheme",value:process.env.SCHEME||"light"}]});
const out={};
for(const path of ["/","/demos","/demos/flask","/demos/tokio","/demos/lobsters","/demos/archive","/demos/archive/2026-12-04/flask","/explorer","/signup","/login","/faq","/about","/contact","/terms","/blog","/blog/circular-dependencies-guide","/showcase/archive","/showcase/2026-02-fastapi-progression"]){
  await send("Emulation.setDeviceMetricsOverride",{width:1280,height:900,deviceScaleFactor:1,mobile:false});
  await send("Page.navigate",{url:SITE+path}); await sleep(4000);
  const r=await send("Runtime.evaluate",{returnByValue:true,expression:expr});
  if(r.result.exceptionDetails){console.log(JSON.stringify(r.result.exceptionDetails).slice(0,400));break}out[path]=JSON.parse(r.result.result.value);
}
console.log(JSON.stringify(out,null,1)); ws.close(); chrome.kill(); process.exit(0);
