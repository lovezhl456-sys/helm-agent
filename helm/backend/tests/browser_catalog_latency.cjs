async (page,browser=page.context().browser())=>{
  // 在 --agent --directory 临时站点用 ?test=functions&width=1280&theme=light 选择单组。
  const origin=new URL(page.url()).origin,q=new URL(page.url()).searchParams;
  if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin)||/:8080$|:8794$/.test(origin)||!(await page.request.get(origin+"/fixture/refund")).ok())throw Error("需要独立临时库");
  const kind=q.get("test"),width=Number(q.get("width")||1280),colorScheme=q.get("theme")||"light";
  const name={functions:"函数",agents:"助手",knowledge:"知识库",workflows:"工作流"}[kind];
  if(!name&&kind!=="chunks")throw Error("未知目录");
  const contexts=[],times={search:[],jump:[],next:[]},errors=[];
  try{
    const pages=await Promise.all(Array.from({length:5},async()=>{
      const ctx=await browser.newContext({viewport:{width,height:width===1280?800:1080},colorScheme});
      contexts.push(ctx);
      const p=await ctx.newPage();
      if(kind==="chunks"){
        await p.goto(origin+"/practice/model-ui/knowledge.html?library=30000000-0000-4000-8000-000000000001");
        await p.locator(".kb-row strong").first().filter({hasText:"问题1"}).waitFor({timeout:6000});
        return p;
      }
      await p.goto(origin+"/practice/model-ui/resources.html?sort=id&kind="+kind+(kind==="workflows"?"&purpose=scenario&type=ordinary":""));
      await p.locator(".catalog-row a").first().filter({hasText:name+"00001"}).waitFor({timeout:5000});
      return p;
    }));
    const results=await Promise.all(pages.map(p=>p.evaluate(async name=>{
      const $=id=>document.getElementById(id);
      const out=[];
      async function check(action,number,fn){
        const start=performance.now(),expected=name+String((number-1)*50+1).padStart(5,"0");
        fn();
        while(performance.now()-start<6000){
          if(!name){
            const title=number===1?"问题1":"表行"+((number-1)*50+2);
            if(!$("chunks").hasAttribute("aria-busy")&&$("chunks").querySelector("strong")?.textContent===title&&
                $("kb-count").textContent==="共 12036 条 · "+number+" / 241"&&!$("chunk-next").disabled){
              out.push([action,Math.round(performance.now()-start)]);return;
            }
            await new Promise(r=>setTimeout(r,8));continue;
          }
          if($("results").querySelector("a")?.textContent===expected&&!$("results").inert&&$("page").value===String(number)&&
              $("total").textContent.replaceAll(",","")==="共 12037 项"&&$("pages-max").textContent==="/ 241 页"&&
              !document.querySelector('[data-to="next"]').disabled&&$("error").hidden){
            out.push([action,Math.round(performance.now()-start)]);return;
          }
          if(!$("error").hidden)break;
          await new Promise(r=>setTimeout(r,8));
        }
        out.push([action,-1,name?$("error").textContent||$("total").textContent+" "+$("page").value:$("kb-count").textContent]);
      }
      for(let i=0;i<20;i++){
        if(!name){
          $("chunk-filter").value="办理";
          await check("search",1,()=>$("chunk-filter").dispatchEvent(new KeyboardEvent("keydown",{key:"Enter"})));
          $("chunk-jump").value="201";
          await check("jump",201,()=>$("chunk-go").click());
          await check("next",202,()=>$("chunk-next").click());
          continue;
        }
        $("term").value=name;
        await check("search",1,()=>$("filters").requestSubmit());
        $("page").value="201";
        await check("jump",201,()=>$("pages").requestSubmit());
        await check("next",202,()=>document.querySelector('[data-to="next"]').click());
      }
      return out;
    },name)));
    for(const [action,ms,reason] of results.flat()){
      if(ms===-1)errors.push([action,reason]);
      times[action].push(ms<0?Infinity:ms);
    }
    const raw=structuredClone(times),p95={};
    for(const [k,v] of Object.entries(times)){
      if(v.length!==100)throw Error("样本不足");p95[k]=v.sort((a,b)=>a-b)[94];
    }
    return {raw,kind,width,colorScheme,p95,failed:errors.length,first:errors[0]};
  }finally{await Promise.all(contexts.map(c=>c.close()));}
}
