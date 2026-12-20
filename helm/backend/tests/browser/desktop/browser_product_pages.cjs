"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path");
const scope=require("../support/browser_fixture_scope.cjs");
// 只在每页约定的主体出现后测量。无模型、无历史的页面也有独立的可用空状态。
const entries={
  workflows:".wf-title", agents:".ag-card", knowledge:".kb-lib", functions:"#fn-list .server-item",
  apis:"#api-new:enabled", mcp:"#new-server:enabled", index:"#stage .wf-node", logs:"#log-q",
  templates:"#tc-list button", resources:"#directory-app", quality:"#q-agent",
  models:"#model-search", team:"#personal", operations:"#status-board", overview:"#directory-app"
};

function measure(){
  const root=document.documentElement;
  const describe=e=>e.tagName.toLowerCase()+(e.id?"#"+e.id:e.classList.length?"."+[...e.classList].join("."):"");
  const unreachable=[],low=[],omitted=new Set();
  let checked=0,skipped=0,minimum=Infinity;
  const controls=document.querySelectorAll("a[href],button,input:not([type=hidden]),textarea,select,[tabindex],summary");
  for(const e of controls){
    const r=e.getBoundingClientRect();
    if(!r.width||!r.height||r.top>=innerHeight||r.bottom<=0||e.closest("[hidden],.visually-hidden")||
       getComputedStyle(e).visibility!=="visible"||r.left<innerWidth&&r.right>0)continue;
    // 工作流的横向画布和栏目有自己的滚动容器。
    let parent=e.parentElement;
    while(parent&&parent!==document.body){
      if(["auto","scroll"].includes(getComputedStyle(parent).overflowX)&&parent.scrollWidth>parent.clientWidth)break;
      parent=parent.parentElement;
    }
    if(parent===document.body)unreachable.push(describe(e));
  }
  // 让浏览器把 color(srgb ...) 与透明前景合成到纯色底，再按相对亮度计算。
  // 图片、渐变、滤镜等不能由单个颜色代表，须另行目视检查。
  const sample=document.createElement("canvas");
  sample.width=sample.height=1;
  const pen=sample.getContext("2d",{willReadFrequently:true}),cache=new Map();
  function luminance(colors){
    const key=colors.join("|");
    if(cache.has(key))return cache.get(key);
    pen.clearRect(0,0,1,1);
    for(const color of colors){pen.fillStyle=color;pen.fillRect(0,0,1,1);}
    const [r,g,b,a]=pen.getImageData(0,0,1,1).data;
    if(a!==255)return null;
    const channel=n=>n<=10?n/3294.6:((n/255+.055)/1.055)**2.4;
    const l=.2126*channel(r)+.7152*channel(g)+.0722*channel(b);
    cache.set(key,l);
    return l;
  }
  for(const e of document.body.querySelectorAll("*")){
    if(![...e.childNodes].some(n=>n.nodeType===3&&n.textContent.trim())||
       e.closest("script,svg,style,[hidden],[inert],:disabled,[aria-disabled=true],.visually-hidden,.sr-only,option"))continue;
    const c=getComputedStyle(e),r=e.getBoundingClientRect();
    if(!r.width||!r.height||r.top>=innerHeight||r.left>=innerWidth||r.bottom<1||r.right<1||c.visibility!=="visible")continue;
    const x=Math.max(1,Math.min(innerWidth-1,r.x+r.width/2)),y=Math.max(1,Math.min(innerHeight-1,r.y+r.height/2));
    if(!e.contains(document.elementFromPoint(x,y)))continue;
    const layers=[];
    let bg=null;
    for(let n=e;n;n=n.parentElement){
      const style=getComputedStyle(n);
      if(style.opacity!=="1"||style.backgroundImage!=="none"||style.filter!=="none"||style.mixBlendMode!=="normal")break;
      layers.unshift(style.backgroundColor);
      bg=luminance(layers);
      if(bg!==null)break;
    }
    if(bg===null){skipped++;omitted.add(describe(e));continue;}
    const fg=luminance([...layers,c.color]);
    const contrast=(Math.max(bg,fg)+.05)/(Math.min(bg,fg)+.05);
    const size=parseFloat(c.fontSize),goal=size>=24||size>=18.67&&Number(c.fontWeight)>=700?3:4.5;
    checked++;minimum=Math.min(contrast,minimum);
    if(contrast<goal)low.push({element:describe(e),fg:c.color,layers,contrast,goal});
  }
  return {theme:root.dataset.theme,overflow:root.scrollWidth-innerWidth,unreachable,checked,
    skipped,omitted:[...omitted],low,minimum};
}

async function verify(){
  const meta=await scope.fixture(process.argv[2],"product-desktop");
  const output=path.resolve(__dirname,"../../../target/desktop-metrics");
  const pages=fs.readdirSync(path.resolve(__dirname,"../../../../frontend")).filter(f=>f.endsWith(".html")).sort();
  assert.deepEqual(Object.keys(entries).map(name=>name+".html").sort(),pages,"页面清单有变化，请核对入口检查");
  const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME});
  const records=[];
  try{
    for(const [width,height] of [[1280,800],[1920,1080]])for(const colorScheme of ["light","dark"])for(const scale of [1,2]){
      const ctx=await scope.context(browser,meta,{viewport:{width:width/scale,height:height/scale},deviceScaleFactor:scale,colorScheme});
      const p=await ctx.newPage();
      p.setDefaultTimeout(12000);
      const issues=[];
      p.on("pageerror",e=>issues.push(e.name));
      p.on("response",r=>{if(r.status()>=400)issues.push([r.status(),new URL(r.url()).pathname]);});
      p.on("console",msg=>{if(msg.type()==="error")issues.push("控制台错误");});
      const record=async name=>{
        const result=await p.evaluate(measure);
        records.push({width,height,colorScheme,scale,name,...result,issues:issues.splice(0)});
      };
      for(const [name,ready] of Object.entries(entries)){
        const href=name==="index"?"?workflow="+meta.diagrams[0]:name+".html";
        await p.goto(meta.origin+"/practice/model-ui/"+href);
        await p.locator(ready).first().waitFor();
        await p.evaluate(async()=>{await document.fonts.ready;await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));});
        await record(name);
        if(name==="workflows"){
          await p.locator(".hn-trigger").nth(3).click();
          await p.locator(".hn-dropdown:visible").waitFor();
          await record("menu");
          await p.keyboard.press("Escape");
        }
      }
      await ctx.close();
      records.at(-1).issues.push(...issues);
      console.log(width,colorScheme,scale,"完成页面和导航测量");
    }
  }finally{
    await browser.close();
    fs.mkdirSync(output,{recursive:true});
    fs.writeFileSync(path.join(output,"pages.json"),JSON.stringify(records,null,2)+"\n");
  }
  assert.equal(records.length,(pages.length+1)*8);
  const failed=records.filter(r=>r.theme!==r.colorScheme||r.overflow>1||!r.checked||r.issues.length||r.low.length||r.unreachable.length);
  assert.equal(failed.length,0,JSON.stringify(failed.slice(0,2)));
  console.log("页面与菜单",records.length,"文字测点",records.reduce((sum,r)=>sum+r.checked,0),
    "需另行核对",records.reduce((sum,r)=>sum+r.skipped,0));
}
verify().catch(e=>{console.error(e);process.exitCode=1;});
