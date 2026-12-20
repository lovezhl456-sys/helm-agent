"use strict";
const {chromium}=require("playwright"),assert=require("node:assert/strict"),scope=require("../support/browser_fixture_scope.cjs");
// 011 SC-005 的主目录专项。耗时按环境单列，不用并行 CI 的宿主负载替代性能基准。
const path=require("node:path"), fs=require("node:fs");
const output=path.resolve(__dirname,"../../../target/desktop-metrics");
const percentile=(values,p)=>[...values].sort((a,b)=>a-b)[Math.ceil(values.length*p)-1];
async function benchmark(browser,m,width,height,colorScheme){
 const sessions=await Promise.all(Array.from({length:5},async()=>{
  const ctx=await scope.context(browser,m,{viewport:{width,height},colorScheme}),p=await ctx.newPage();
  p.setDefaultTimeout(15000);await p.goto(m.origin+"/practice/model-ui/workflows.html?type=ordinary&sort=name&q=工作流");
  await p.locator(".dir-status").filter({hasText:"12037"}).waitFor();
  assert.equal(await p.locator("html").getAttribute("data-theme"),colorScheme);
  return [ctx,p];
 }));
 try{
  const events=await Promise.all(sessions.map(([,p])=>p.evaluate(async()=>{
   const input=document.getElementById('workflow-q'),list=document.getElementById("workflow-list"),stat=document.querySelector(".dir-status"),
     jump=document.querySelector(".dir-pager input"),buttons=Array.from(document.querySelectorAll(".dir-pager button")),
     next=buttons.find(b=>b.textContent==="下一页"),go=buttons.find(b=>b.textContent==="跳转");
   const result=[];
   async function act(kind,page,callback){
     const expected="工作流"+String((page-1)*50+1).padStart(5,"0");
     const s=performance.now();let notice;
     callback();
     while(performance.now()-s<12000){
       await new Promise(resolve=>requestAnimationFrame(resolve));
       if(notice==null&&stat.textContent.includes('检索中'))notice=performance.now()-s;
       if(list.inert)continue;
       const rows=list.querySelectorAll('a.wf-title');
       if(jump.value!==String(page)||next.disabled||rows.length!==50||rows[0].textContent!==expected||stat.textContent!=='共 12037 项')
         throw Error('列表结果、条数、翻页或预期对象不符 '+kind+' '+expected);
       const ms=performance.now()-s;
       result.push({kind,feedback:Math.round(notice??ms),finish:Math.round(ms),pending:notice!=null});return;
     }
     throw Error('操作未完成 '+kind);
   }
   for(let i=0;i<20;i++){
     input.value="工作流";
     await act('search',1,()=>input.dispatchEvent(new KeyboardEvent("keydown",{key:"Enter"})));
     jump.value="201";await act('jump',201,()=>go.click());await act('next',202,()=>next.click());
   }
   return result;
  })));
  const summary={};
  for(const [key,goal] of [["search",2000],["jump",2000],["next",1000]]){
   const rows=events.flat().filter(v=>v.kind===key);
   assert.equal(rows.length,100);
   const feedback95=percentile(rows.map(r=>r.feedback),.95),finish95=percentile(rows.map(r=>r.finish),.95);
   summary[key]={n:rows.length,feedback95,finish95,max:Math.max(...rows.map(v=>v.finish)),pending:rows.filter(r=>r.pending).length,goal,withinGoal:finish95<=goal};
  }
  return {width,height,colorScheme,summary,events};
 }finally{for(const [ctx] of sessions)await ctx.close();}
}
async function frames(browser,m,width,height,colorScheme){
 const ctx=await scope.context(browser,m,{viewport:{width,height},colorScheme});
 try{
  const p=await ctx.newPage();
  await p.goto(m.origin+"/practice/model-ui/agents.html?sort=id&q=助手&size=100");
  await p.locator(".ag-card-info").nth(99).waitFor({state:'attached'});
  const output=await p.evaluate(async()=>{
   const list=document.querySelector("#agents"),panels=Array.from(document.querySelectorAll(".ag-card-info"));
   let last=0,base=[],frames=[],events=[];
   for(let i=-40;i<=180;i++){
    const t=await new Promise(requestAnimationFrame);
    if(last&&i) (i<0?base:frames).push(+(t-last).toFixed(2));
    last=t;
    if(i<0)continue;
    list.scrollTop=(list.scrollHeight-list.clientHeight)*(i<90?i:180-i)/90;
    if(i%30===10){
      const r=list.getBoundingClientRect();
      const panel=panels.find(n=>{const a=n.getBoundingClientRect();return a.top>=r.top&&a.bottom<r.bottom;});
      panel.open=true;events.push([i,'展开',panels.indexOf(panel)]);
    }
    if(i%30===20){const shown=panels.find(n=>n.open);shown.open=false;events.push([i,'收起',panels.indexOf(shown)]);}
   }
   return {base,frames,events,last:list.scrollTop};
  });
  assert.equal(output.last,0);assert.equal(output.frames.length,180);
  const period=percentile(output.base,.5);let longest=0,seq=0;const slow=[];
  output.frames.forEach((v,i)=>{if(v>1.5*period){slow.push([i,v]);longest=Math.max(++seq,longest)}else seq=0});
  return {width,height,colorScheme,interval:period,p95:percentile(output.frames,.95),max:Math.max(...output.frames),longest,slow,...output};
 }finally{await ctx.close();}
}
(async()=>{
 const m=await scope.fixture(process.argv[2],'product-desktop');
 fs.mkdirSync(output,{recursive:true});
 const b=await chromium.launch({headless:true,executablePath:process.env.CHROME});
 try{for(const [w,h] of [[1280,800],[1920,1080]])for(const mode of ["light","dark"]){
   const res=await benchmark(b,m,w,h,mode);
   fs.writeFileSync(output+'/metrics-'+w+'-'+mode+'.json',JSON.stringify(res));
   console.log(w,mode,JSON.stringify(res.summary));
   if(!Object.values(res.summary).every(group=>group.withinGoal))process.exitCode=1;
   const f=await frames(b,m,w,h,mode);
   fs.writeFileSync(output+'/frames-'+w+'-'+mode+'.json',JSON.stringify(f));
   console.log('frames',w,mode,f.interval,f.p95,f.max,f.longest);
 }}finally{await b.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
