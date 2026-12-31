// SPDX-License-Identifier: AGPL-3.0-only
// Repeatable visual check (focus). SITE=https://host CHROME=/path/to/chrome OUT=dir node focus.mjs
const SITE = process.env.SITE || "https://pvizgenerator.com";
const CHROME = process.env.CHROME || "C:/Program Files/Google/Chrome/Application/chrome.exe";
import { spawn } from "node:child_process"; import fs from "node:fs";
const out=process.env.OUT||"./checks-out";
const chrome=spawn(CHROME,["--headless=new","--disable-gpu","--remote-debugging-port=9336","--user-data-dir="+out+"/prof2","about:blank"],{stdio:"ignore"});
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
let tabs;for(let i=0;i<40;i++){try{tabs=await(await fetch("http://127.0.0.1:9336/json")).json();if(tabs.length)break}catch{}await sleep(250)}
const ws=new WebSocket(tabs.find(t=>t.type==="page").webSocketDebuggerUrl);await new Promise(r=>ws.onopen=r);
let id=0;const p=new Map();ws.onmessage=m=>{const d=JSON.parse(m.data);if(d.id&&p.has(d.id)){p.get(d.id)(d);p.delete(d.id)}};
const send=(method,params={})=>new Promise(res=>{const i=++id;p.set(i,res);ws.send(JSON.stringify({id:i,method,params}))});
await send("Page.enable");
await send("Emulation.setEmulatedMedia",{features:[{name:"prefers-color-scheme",value:process.env.SCHEME||"light"}]});
const key=async(k,code,vk)=>{for(const type of["keyDown","keyUp"])await send("Input.dispatchKeyEvent",{type,key:k,code,windowsVirtualKeyCode:vk})};
const res={};
for(const path of["/","/demos","/demos/flask","/signup","/login","/faq"]){
  await send("Emulation.setDeviceMetricsOverride",{width:1280,height:900,deviceScaleFactor:1,mobile:false});
  await send("Page.navigate",{url:SITE+path});await sleep(3500);
  const seq=[];
  for(let i=0;i<40;i++){
    await key("Tab","Tab",9);
    const r=await send("Runtime.evaluate",{returnByValue:true,expression:`(()=>{const e=document.activeElement;if(!e||e===document.body)return null;const cs=getComputedStyle(e);const r=e.getBoundingClientRect();
      const ring=(cs.outlineStyle!=='none'&&parseFloat(cs.outlineWidth)>0)||(cs.boxShadow&&cs.boxShadow!=='none');
      return JSON.stringify({tag:e.tagName.toLowerCase(),txt:(e.innerText||e.getAttribute('aria-label')||e.title||'').trim().slice(0,28),ring,outline:cs.outlineStyle+' '+cs.outlineWidth+' '+cs.outlineColor.slice(0,22),inView:r.top>=-2&&r.bottom<=innerHeight+2||true,w:Math.round(r.width),h:Math.round(r.height)})})()`});
    const v=r.result.result.value; if(!v) continue; seq.push(JSON.parse(v));
  }
  const noRing=seq.filter(s=>!s.ring);
  res[path]={stops:seq.length,noRing:noRing.length,examples:noRing.slice(0,3).map(s=>s.tag+':'+s.txt+' ['+s.outline+']'),first:seq.slice(0,3).map(s=>s.tag+':'+s.txt),skipLink:/skip/i.test(seq[0]?.txt||'')};
  if(path==="/"){ // screenshot of focus on 3rd stop
    await send("Page.navigate",{url:SITE+"/"});await sleep(3000);for(let i=0;i<7;i++)await key("Tab","Tab",9);
    const s=await send("Page.captureScreenshot",{format:"png",clip:{x:0,y:0,width:1280,height:520,scale:1}});fs.writeFileSync(out+"/focus-home.png",Buffer.from(s.result.data,"base64"));}
}
// hover on primary CTA
await send("Page.navigate",{url:SITE+"/"});await sleep(3000);
const pos=await send("Runtime.evaluate",{returnByValue:true,expression:`(()=>{const a=[...document.querySelectorAll('a')].find(x=>/Analyze your repo free/.test(x.innerText));const r=a.getBoundingClientRect();return JSON.stringify({x:r.x+r.width/2,y:r.y+r.height/2,bg:getComputedStyle(a).backgroundColor,cur:getComputedStyle(a).cursor})})()`});
const pp=JSON.parse(pos.result.result.value);
await send("Input.dispatchMouseEvent",{type:"mouseMoved",x:pp.x,y:pp.y});await sleep(500);
const after=await send("Runtime.evaluate",{returnByValue:true,expression:`(()=>{const a=[...document.querySelectorAll('a')].find(x=>/Analyze your repo free/.test(x.innerText));return getComputedStyle(a).backgroundColor})()`});
res.hover={before:pp.bg,after:after.result.result.value,cursor:pp.cur};
console.log(JSON.stringify(res,null,1));ws.close();chrome.kill();process.exit(0);
