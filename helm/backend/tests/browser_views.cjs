async page=>{
  const browser=page.context().browser();
  const graph={version:1,name:"复核画布验收",nodes:[
    {id:"s",name:"输入",type:"start",x:0,y:0,config:{sample:"现场核对"}},
    {id:"p",name:"人工复核",type:"human",x:200,y:0,config:{message:"请复核 {{text}}"}},
    {id:"z",name:"输出",type:"end",x:400,y:0,config:{template:"完成 {{text}}"}}
  ],edges:[{id:"e1",from:"s",port:"next",to:"p"},{id:"e2",from:"p",port:"next",to:"z"}]};
  const results=[];
  for(const width of [1440,375])for(const theme of ["light","dark"]){
    const ctx=await browser.newContext({viewport:{width,height:width===375?812:900},colorScheme:theme,hasTouch:width===375});
    try{
      const p=await ctx.newPage(),errors=[];
      p.on("pageerror",e=>errors.push(e.message));
      p.on("response",r=>{if(r.status()>=400)errors.push(r.status()+" "+new URL(r.url()).pathname);});
      await p.goto("http://127.0.0.1:8080/");
      await p.locator('a[href="/practice/model-ui/"]').click();
      await p.getByRole("link",{name:"打开本机草稿"}).click();
      await p.locator(".wf-node").first().waitFor();
      await p.locator("#import-file").setInputFiles({name:"review.json",mimeType:"application/json",buffer:Buffer.from(JSON.stringify(graph))});
      await p.waitForFunction(()=>document.querySelector("#flow-name").value==="复核画布验收");
      await p.locator("#open-run").click();
      await p.locator("#run-button").click();
      await p.getByRole("button",{name:"通过并继续"}).waitFor();
      const first=await p.evaluate(()=>sessionStorage.getItem("model-ui.backend.view.v1"));
      await p.reload();
      await p.getByRole("button",{name:"通过并继续"}).click();
      await p.getByText("完成 现场核对",{exact:true}).waitFor();
      await p.locator('#run-log button').filter({hasText:'人工复核'}).click();
      await p.getByText("节点输出",{exact:true}).waitFor();
      const detail=await p.locator("#node-data").innerText();
      await p.getByRole("button",{name:"返回试运行"}).click();
      await p.getByRole("button",{name:"回到草稿"}).click();
      await p.locator("#run-button").click();await p.getByRole("button",{name:"通过并继续"}).waitFor();
      await p.locator("#stop-button").click();
      await p.waitForFunction(()=>document.querySelector("#run-state")?.dataset.state==="stopped");
      const dimensions=await p.evaluate(()=>({theme:document.documentElement.dataset.theme,viewport:innerWidth,width:document.documentElement.scrollWidth}));
      if(dimensions.theme!==theme || dimensions.width>width || errors.length || !detail.includes("现场核对"))throw Error(JSON.stringify({width,theme,dimensions,errors,detail}));
      results.push({width,theme,id:first,approved:true,stopped:true,detail:true,overflow:false});
    } finally{await ctx.close();}
  }
  return results;
}
