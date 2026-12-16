async page=>{
  // --agent --catalog-journey。浏览器负责原入口选择、持久化和来源回查，API 只负责交叉核对。
  const start=new URL(page.url()),origin=start.origin,base=origin+"/practice/model-ui/",api=origin+"/api/model-ui/v1";
  if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin)||/:8080$|:8794$/.test(origin))throw Error("仅可在临时库运行");
  const r=await page.request.get(origin+"/fixture/catalog-journey");
  if(!r.ok()||!r.headers()["content-type"].includes("json"))throw Error("需要 --catalog-journey 夹具");
  const ids=await r.json(),mode=start.searchParams.get("mode")||"config";
  const get=async path=>{const res=await page.request.get(api+path);if(!res.ok())throw Error(path+" "+res.status());return res.json();};
  const check=(ok,msg)=>{if(!ok)throw Error(msg);};
  const errors=[],steps=[];
  const watch=p=>{
    p.setDefaultTimeout(6000);
    p.on("pageerror",e=>errors.push(e.message));
    p.on("response",res=>{if(res.status()>=400)errors.push(res.status()+" "+res.url());});
  };
  watch(page);await page.setViewportSize({width:1536,height:960});
  const own="/agents/"+ids.agent,work="/workflows/"+ids.flow;
  const select=async(box,label,value)=>box.getByRole("combobox",{name:label,exact:true}).selectOption(value);
  const search=async (q,value)=>{await q.fill(value);await q.press("Enter");};
  const assertSaved=async()=>{
    const a=await get(own);
    check(a.workflowId===ids.graph&&a.config.libraries.includes(ids.policy)&&a.config.libraries.includes(ids.common)&&!a.config.libraries.includes(ids.other),"库或主图 ID 不符");
    const current=await get("/workflows/"+a.workflowId),roles=current.graph.nodes;
    const recall=roles.find(n=>n.type==="recall").config,fn=roles.find(n=>n.type==="function").config;
    check(recall.contentTags[0]==="换货"&&fn.functionId===ids.function&&String(fn.functionVersion)==="1"&&fn.origin.workflowId===ids.flow,"内容标签或固定函数版本不符");
    return {agentRevision:a.revision,workflowRevision:current.revision,childRevision:fn.origin.revision};
  };
  if(mode==="config"){
    await page.goto(base+"resources.html?kind=agents");
    await page.getByRole("button",{name:"展开 客服",exact:true}).click();
    await page.locator(".tree-label").filter({hasText:"售后"}).click();
    await search(page.locator("#term"),"换货客服");
    await page.locator("#selection").filter({hasText:"客服 / 售后"}).waitFor();
    const a=page.locator('#results a[data-id="'+ids.agent+'"]');
    await a.waitFor();
    const agentUrl=await a.getAttribute("href");
    const original=await get(own);
    check(original.config.libraries.includes(ids.common)&&original.workflowId===ids.graph,"原始绑定或主图");
    steps.push("客服 / 售后");
    await page.goto(base+"resources.html?kind=workflows");
    await page.locator("#type").selectOption("ordinary");await page.locator("#purpose").selectOption("scenario");
    await search(page.locator("#term"),"换货核验");
    const w=page.locator('#results a[data-id="'+ids.flow+'"]');await w.waitFor();
    const childUrl=await w.getAttribute("href");
    await page.locator("#term").fill("");await page.locator("#purpose").selectOption("");await page.locator("#type").selectOption("agent");
    await page.locator("#results").getByText("公共模板",{exact:true}).waitFor();
    await page.locator('#results a[data-id="'+ids.graph+'"]').waitFor();
    steps.push("场景 / Agent 主图 / 公共模板");
    await page.goto(new URL(agentUrl,base).href);
    const lib=page.locator("#lib-choices"),flow=page.locator("#flow-choices");
    await lib.getByRole("button",{name:"编辑通用须知"}).waitFor();
    const changeFlow=!original.config.flows.some(f=>f.workflowId===ids.flow);
    if(changeFlow){
      await search(flow.getByRole("searchbox",{name:"搜索业务流程名称或 ID"}),"换货核验");
      await select(flow,"选择业务流程",ids.flow);
    }
    await flow.getByRole("button",{name:"编辑换货核验"}).waitFor();
    if(!original.config.libraries.includes(ids.policy)){
      await lib.locator("summary").click();
      await lib.getByRole("button",{name:"售后",exact:true}).click();
      await select(lib,"选择知识库",ids.policy);
    }
    await lib.getByRole("button",{name:"编辑换货政策",exact:true}).waitFor();
    steps.push("按售后绑定换货政策");
    const canvas=await page.context().newPage();watch(canvas);
    try{
      await canvas.goto(new URL(childUrl+"&node=judge",base).href);
      if(!(await get(work)).graph.nodes.find(n=>n.id==="judge").config.functionId){
        await search(canvas.getByRole("searchbox",{name:"搜索函数",exact:true}),"换货判定");
        await select(canvas,"选择函数",ids.function);
      }
      const version=canvas.getByRole("combobox",{name:"执行版本",exact:true});await version.waitFor();
      if(await version.inputValue()!=="1"){
        await version.selectOption("1");
        const confirm=canvas.getByRole("button",{name:"确认切换版本"});
        if(await confirm.isVisible())await confirm.click();
      }
      await canvas.locator("#save-definition").click();
      await canvas.waitForFunction(()=>document.querySelector("#save-state")?.dataset.ok==="true");
      const fixed=(await get(work)).graph.nodes.find(n=>n.id==="judge").config;
      check(fixed.functionId===ids.function&&String(fixed.functionVersion)==="1","业务图未固定函数 v1");
    }finally{await canvas.close();}
    if(changeFlow||!original.config.libraries.includes(ids.policy)){
      await page.locator("#save-agent").click();
      await page.locator("dialog.ag-preview[open], #config-status:text-is('已保存配置并生成主工作流。')").first().waitFor();
      const confirm=page.getByRole("button",{name:"确认并生成",exact:true});
      if(await confirm.isVisible())await confirm.click();
      await page.locator("#config-status").filter({hasText:"已保存配置"}).waitFor();
    }
    const before=await assertSaved();steps.push("主图固定 v1");
    await page.goto(base+"knowledge.html?library="+ids.policy);
    const row=page.locator('#chunks [data-chunk-id="'+ids.chunk+'"]');
    await page.locator("#kb-count").filter({hasText:"12037"}).waitFor();
    await search(page.locator("#chunk-jump"),"201");
    await row.waitFor();await row.click();
    const dialog=page.locator("#kb-dialog");
    await dialog.locator(".kb-chunk-id").filter({hasText:ids.chunk}).waitFor();
    check((await dialog.innerText()).includes("门店.csv · 第 4002 行"),"原始行不符");
    await page.locator("#cancel-dialog").click();
    await page.waitForFunction(id=>document.activeElement?.dataset.chunkId===id,ids.chunk);
    check(await page.locator("#chunk-jump").inputValue()==="201","取消后丢失页码");
    await page.locator("#chunk-first").click();
    await page.waitForFunction(()=>document.querySelector("#chunk-jump").value==="1");
    await search(page.locator("#chunk-filter"),ids.chunk);await row.waitFor();
    check(await page.locator("#chunks .kb-row").count()===1,"唯一 ID 查询不唯一");steps.push("切片 10001 / 第 201 页焦点");
    await page.goto(base+"resources.html?kind=knowledge");
    const line=page.locator(".catalog-row").filter({has:page.locator('[data-id="'+ids.policy+'"]')});
    await line.getByRole("button",{name:"场景"}).click();
    await page.locator("#fields").getByLabel("售后").uncheck();
    await page.locator("#fields").getByLabel("培训").check();
    await page.locator("#submit").click();
    await line.getByText("培训",{exact:true}).waitFor();
    const result=await assertSaved();
    check(JSON.stringify(result)===JSON.stringify(before),"改场景导致图修订变化");
    steps.push("换培训场景未改变修订");
    await page.goto(base+"agents.html?agent="+ids.agent);
    await page.locator("#lib-choices").getByRole("button",{name:"编辑换货政策",exact:true}).waitFor();
    await page.locator("#chat-input").fill(ids.question);await page.locator("#send-turn").click();
    const trace=page.locator("#chat-messages .ag-trace").last();await trace.waitFor();
    const runId=await trace.getAttribute("data-id");
    check(errors.length===0,JSON.stringify(errors.slice(0,3)));
    return {steps,runId,session:new URL(page.url()).searchParams.get("session"),agent:ids.agent,flow:ids.flow,graph:ids.graph,library:ids.policy,function:ids.function,...result};
  }
  const id=start.searchParams.get("run"),snap=await get("/runs/"+id);
  if(["queued","running"].includes(snap.run.status))return {pending:true,state:snap.run.status};
  check(snap.run.status==="succeeded",JSON.stringify(snap.error));
  const fn=snap.nodes.find(n=>n.type==="function"&&n.state==="succeeded");
  const detail=await get("/runs/"+id+"/nodes/"+fn.nodeId);
  check(detail.output.functionCall.id===ids.function&&detail.output.functionCall.version===1&&detail.output.result.selected===1,"实际执行函数与备注不一致");
  const recall=await get("/runs/"+id+"/nodes/recall"),hit=recall.output.hits.find(h=>h.id===ids.chunk);
  check(hit?.libraryId===ids.policy&&hit.tags.includes("换货")&&hit.line===4002&&!JSON.stringify(recall.output).includes(ids.other),"实际命中切片不符");
  const session=start.searchParams.get("session");
  await page.goto(base+"agents.html?agent="+ids.agent+(session?"&session="+session:""));
  const trace=page.locator('.ag-trace[data-id="'+id+'"]');await trace.locator("summary").click();
  const source=trace.locator('a[data-chunk-id="'+ids.chunk+'"]');await source.waitFor();
  const href=await source.getAttribute("href");check(href.includes(ids.policy)&&href.includes(ids.chunk),"来源地址缺少切片或库号");
  await page.goto(new URL(href,base).href);
  await page.locator("#kb-dialog .kb-chunk-id").filter({hasText:ids.chunk}).waitFor();
  check(errors.length===0,JSON.stringify(errors.slice(0,3)));
  return {run:id,source:hit.source,line:hit.line,chunk:hit.id,tag:hit.tags[0],version:detail.output.functionCall.version};
}
