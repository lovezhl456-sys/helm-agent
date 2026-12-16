async (page,browser=page.context().browser())=>{
  // 私有规模副本。计时从 Enter / 点击开始，直到目标首项、总数、页码及可操作状态全部一致。
  const url=new URL(page.url()),{origin,searchParams:q}=url;
  if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin)||/:8080$|:8794$/.test(origin)||!(await page.request.get(origin+"/fixture/refund")).ok())throw Error("需要 --agent --pickers 隔离站点");
  const entry=q.get("entry"),width=Number(q.get("width")),theme=q.get("theme");
  const [prefix,group,selector]={
    functions:["函数",1,"#search"],agents:["助手",2,"#agent-q"],knowledge:["知识库",3,"#library-filter"],workflows:["工作流",4,"#workflow-q"]
  }[entry];
  const target=origin+"/practice/model-ui/"+entry+".html?"+(entry==="knowledge"?"lib-sort":"sort")+"=id"+(entry==="workflows"?"&kind=scenario&type=ordinary":"");
  const contexts=[],times={search:[],jump:[],next:[]},errors=[],faults=[];
  try{
    const pages=await Promise.all(Array.from({length:5},async()=>{
      const ctx=await browser.newContext({viewport:{width,height:width===1280?800:1080},colorScheme:theme});
      contexts.push(ctx);const p=await ctx.newPage();p.setDefaultTimeout(10000);
      p.on("pageerror",e=>faults.push(e.message));
      p.on("response",r=>{if(r.status()>=400)faults.push(r.status()+" "+r.url().split("?")[0]);});
      await p.goto(target);
      await p.locator('[data-catalog-id]').first().waitFor();
      if(entry==="functions")await p.locator("#fn-fields:not([disabled])").waitFor();
      if(entry==="knowledge")await p.locator("#library-title").filter({hasText:prefix}).waitFor();
      return p;
    }));
    const records=await Promise.all(pages.map(p=>p.evaluate(async ({prefix,group,selector})=>{
      const input=document.querySelector(selector),jump=document.querySelector('.dir-pager input');
      const next=Array.from(document.querySelectorAll(".dir-pager button")).find(b=>b.textContent==="下一页");
      const state=document.querySelector(".dir-status"),nav=document.querySelector(".dir-pager"),out=[];
      const verify=async(action,number,fn)=>{
        const key=group+"0000000-0000-4000-8000-"+String((number-1)*50+1).padStart(12,"0");
        const start=performance.now();fn();
        while(performance.now()-start<6000){
          if(!next.disabled&&!nav.inert&&state.textContent==="共 12037 项"&&jump.value===String(number)&&jump.max==="241"&&
             document.querySelector("[data-catalog-id]")?.dataset.catalogId===key){
            out.push([action,Math.round(performance.now()-start)]);return;
          }
          if(state.textContent==="检索未完成")break;
          await new Promise(r=>setTimeout(r,8));
        }
        out.push([action,-1,state.textContent+" / "+jump.value]);
      };
      const enter=el=>el.dispatchEvent(new KeyboardEvent("keydown",{key:"Enter",bubbles:true}));
      for(let i=0;i<20;i++){
        input.value=prefix;await verify("search",1,()=>enter(input));
        jump.value="201";await verify("jump",201,()=>enter(jump));
        await verify("next",202,()=>next.click());
        if(out.length===3&&out.every(x=>x[1]===-1))throw Error(JSON.stringify(out));
      }
      return out;
    },{prefix,group,selector})));
    for(const [kind,ms,detail] of records.flat()){
      times[kind].push(ms<0?Infinity:ms);if(ms===-1)errors.push([kind,detail]);
    }
    const raw=structuredClone(times),p95={};
    for(const [key,values] of Object.entries(times)){
      if(values.length!==100)throw Error("样本不足");p95[key]=values.sort((a,b)=>a-b)[94];
    }
    return {raw,entry,width,theme,p95,failed:errors.length,errors:errors.slice(0,2),browserIssues:[...new Set(faults)].slice(0,3)};
  }finally{await Promise.all(contexts.map(c=>c.close()));}
}
