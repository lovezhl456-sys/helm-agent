async (page,browser=page.context().browser())=>{
  // 独立目录夹具，5 个浏览器会话各执行 20 次搜索和下一页。
  const url=new URL(page.url()),{origin,searchParams:q}=url;
  if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin)||/:8080$|:8794$/.test(origin)||!(await page.request.get(origin+"/fixture/refund")).ok())throw Error("需要 --agent --pickers 隔离站点");
  const entry=q.get("entry"),width=Number(q.get("width")),theme=q.get("theme"),root=origin+"/practice/model-ui/";
  const id=(n,i)=>n+"0000000-0000-4000-8000-"+String(i).padStart(12,"0");
  const [prefix,group,element]={
    lib:["知识库",3,"#lib-choices"],flow:["工作流",4,"#flow-choices"],
    pre:["前置",6,"#preprocessor-choices"],kb:["知识库",3],fn:["函数",1],slot:["工作流",4]
  }[entry];
  const control=element||"#inspector .asset-picker",target=element?"agents.html?agent="+id(2,1):"?workflow="+id(7,1)+"&node="+entry;
  const contexts=[],times={search:[],next:[]},errors=[],faults=[];
  try{
    const pages=await Promise.all(Array.from({length:5},async()=>{
      const ctx=await browser.newContext({viewport:{width,height:width===1280?800:1080},colorScheme:theme});
      contexts.push(ctx);const p=await ctx.newPage();
      p.on("pageerror",e=>faults.push(e.message));
      p.on("response",r=>{if(r.status()>=400||/\/v1\/(workflows|functions|knowledge-bases|agents)$/.test(r.url())&&r.request().method()==="GET")faults.push(r.status()+" "+r.url());});
      await p.goto(root+target);
      await p.locator(control+" button").filter({hasText:"下一页"}).first().waitFor({timeout:6000});
      await p.locator(control).scrollIntoViewIfNeeded();
      return p;
    }));
    const records=await Promise.all(pages.map(p=>p.evaluate(async ({control,prefix,a,b,entry})=>{
      const host=document.querySelector(control),input=host.querySelector('input[type="search"]');
      const next=Array.from(host.querySelectorAll("button")).find(b=>b.textContent==="下一页");
      const state=host.querySelector(".ag-catalog-page [role=status],.asset-controls .field-help");
      const out=[];
      const verify=async(action,key,page,fn)=>{
        const started=performance.now();
        fn();
        while(performance.now()-started<5000){
          const candidate=host.querySelector(entry==="pre"?'li[data-resource-id="'+key+'"] input':'option[value="'+key+'"]');
          if(!next.disabled&&state?.textContent.includes("12037 项 · "+page+" / 602 页")&&candidate&&!candidate.disabled&&!candidate.closest("select")?.disabled){
            out.push([action,Math.round(performance.now()-started)]);return;
          }
          if(!next.disabled&&state?.textContent.includes("12037 项")===false&&state?.textContent.includes(" / "))break;
          await new Promise(r=>setTimeout(r,8));
        }
        out.push([action,-1,state?.textContent||"状态不可用"]);
      };
      for(let i=0;i<20;i++){
        input.value=prefix;
        await verify("search",a,1,()=>input.dispatchEvent(new KeyboardEvent("keydown",{key:"Enter",bubbles:true})));
        await verify("next",b,2,()=>next.click());
        if(out.length===2&&out[0][1]===-1)throw Error(JSON.stringify(out));
      }
      return out;
    },{control,prefix,a:id(group,1),b:id(group,21),entry})));
    for(const [kind,ms,detail] of records.flat()){
      times[kind].push(ms<0?Infinity:ms);
      if(ms===-1)errors.push([kind,detail]);
    }
    const raw=structuredClone(times),p95={};
    for(const [key,values] of Object.entries(times)){
      if(values.length!==100)throw Error("样本不足");
      p95[key]=values.sort((a,b)=>a-b)[94];
    }
    return {raw,entry,width,theme,p95,failed:errors.length,errors:errors.slice(0,2),browserIssues:[...new Set(faults)].slice(0,3)};
  }finally{await Promise.all(contexts.map(c=>c.close()));}
}
