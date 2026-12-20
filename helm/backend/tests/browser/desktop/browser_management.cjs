async page=>{
  const origin=new URL(page.url()).origin,base=origin+"/practice/model-ui/";
  if(!(await page.request.get(origin+"/fixture/commits")).ok())throw Error("本用例使用隔离的测试服务");
  const browser=page.context().browser(),results=[];
  for(const [width,height,theme] of [[1280,720,"light"],[1440,900,"dark"]]){
    const ctx=await browser.newContext({viewport:{width,height},colorScheme:theme});
    const p=await ctx.newPage();p.setDefaultTimeout(7000);
    const errors=[];p.on("pageerror",err=>errors.push(err.message));
    const label="管理验收 "+width+" "+Date.now();
    async function add(name){
      await p.goto(base+"workflows.html");await p.locator("#new-workflow").click();
      await p.locator("#workflow-name").fill(name);await p.locator("#commit-workflow").click();await p.waitForURL(/workflow=/);
      await p.waitForFunction(name=>document.querySelector("#flow-name")?.value===name,name);return new URL(p.url()).searchParams.get("workflow");
    }
    async function installGraph(graph){
      await p.locator("#import-file").setInputFiles({name:"managed.json",mimeType:"application/json",buffer:Buffer.from(JSON.stringify(graph))});
      await p.waitForFunction(n=>document.querySelectorAll(".wf-node").length===n,graph.nodes.length);
      await p.locator("#save-definition").click();
      await p.waitForFunction(()=>document.querySelector("#save-state").textContent.includes("已保存"));
    }
    try{
      const second=await add(label+" B"),id=await add(label);
      const graph=await p.evaluate(name=>{
        const g=FlowKit.example("support");g.name=name;
        const n=g.nodes.find(x=>x.type==="llm");n.type="prompt";n.name="确定性输出";n.config={template:"日志回执 {{question}}"};
        return g;
      },label);
      await installGraph(graph);await p.reload();await p.locator('.wf-node[data-id="model"]').waitFor();
      await p.locator("#open-run").click();await p.locator("#test-input").fill("订单 A1024 · "+width);
      const submitted=p.waitForResponse(r=>r.url().endsWith("/runs")&&r.request().method()==="POST");
      await p.locator("#run-button").click();const head=await(await submitted).json();if(head.workflowId!==id)throw Error("未绑定工作流："+JSON.stringify(head));
      await p.locator(".result-box").waitFor();await p.locator("#editor-logs").click();await p.waitForURL(/logs.html/);
      await p.locator("#trace-content").waitFor();await p.locator("#back-requests").click();
      await p.locator("#log-workflow").selectOption(id);await p.locator("#log-status-filter").selectOption("succeeded");
      await p.locator("#log-q").fill("日志回执");await p.getByRole("button",{name:"检索请求"}).click();
      await p.waitForFunction(id=>document.querySelectorAll("#log-rows tr").length===1 && document.querySelector("#log-rows tr").dataset.runId===id,head.runId);
      await p.locator("#log-rows a").click();await p.locator("#trace-content").waitFor();
      const order=await p.locator("#request-path a").evaluateAll(nodes=>nodes.map(n=>n.dataset.nodeId));
      if(order.join()!=="start,route,order,model,end")throw Error("实际路径错误 "+order);
      await p.locator("#node-type").selectOption("prompt");await p.locator("#node-q").fill("日志回执");
      await p.locator("#node-state").selectOption("succeeded");await p.getByRole("button",{name:"检索节点"}).click();
      await p.waitForFunction(()=>document.querySelector("#node-count").textContent==="匹配 1 / 6");
      await p.locator('#matching-nodes [data-node-id="model"]').click();
      await p.waitForFunction(()=>{
        const box=document.querySelector("#record-title").getBoundingClientRect();
        return document.activeElement.id==="record-panel" && box.top>=0 && box.bottom<innerHeight;
      });
      const out=await p.locator('#record-body details').filter({has:p.getByText("节点输出",{exact:true})}).locator("pre").innerText();
      if(!out.includes("日志回执"))throw Error("缺少节点输出");
      await p.locator("#trace-events summary").click();await p.getByLabel("时间线范围").selectOption("node");
      await p.waitForFunction(()=>document.querySelectorAll(".event-list li").length===4);
      await p.getByLabel("时间线范围").selectOption("all");await p.waitForFunction(()=>document.querySelectorAll(".event-list li").length===18);
      await p.locator("#node-q").fill("不会命中任何节点");await p.locator("#node-empty").waitFor();
      if(await p.locator("#request-path a").count()!==5)throw Error("节点筛选破坏了完整路径");
      await p.getByRole("button",{name:"清空条件"}).click();await p.waitForFunction(()=>document.querySelectorAll("#matching-nodes a").length===5);
      await p.locator('#request-path [data-node-id="order"]').click();await p.locator("#record-title").filter({hasText:"查询订单"}).waitFor();
      await p.goBack();await p.locator("#record-title").filter({hasText:"确定性输出"}).waitFor();
      const locate=p.locator("#record-body").getByRole("link",{name:"定位运行画布"});
      const url=await locate.getAttribute("href");await locate.click();
      await p.locator('.wf-node.selected[data-id="model"]').waitFor();await p.locator("#node-data pre").first().waitFor({state:"attached"});
      if(!await p.locator("#flow-name").evaluate(n=>n.readOnly))throw Error("运行图应只读");
      await p.reload();await p.locator('.wf-node.selected[data-id="model"]').waitFor();
      await p.waitForFunction(()=>{const n=document.querySelector('.wf-node.selected[data-id="model"]');if(!n)return false;const b=n.getBoundingClientRect();return n.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2));});
      await p.locator("#back-draft").click();await p.waitForURL(/workflow=/);
      await p.waitForFunction(()=>!document.querySelector("#flow-name").readOnly && document.querySelectorAll(".wf-node").length===6);
      const blank=await p.evaluate(name=>({...FlowKit.example("blank"),name}),label);
      await installGraph(blank);await p.goto(base+"workflows.html");
      await p.locator("#workflow-q").fill(label);const card=p.locator('[data-workflow-id="'+id+'"]');
      await p.locator("#workflow-q").press("Enter");await p.reload();await card.waitFor();
      if(await p.locator("#workflow-q").inputValue()!==label)throw Error("刷新丢失工作流搜索");
      await card.getByText("打开画布").click();
      await p.locator("#flow-name").waitFor();await p.locator(".app-name.work-nav").click();await card.waitFor();
      if(await p.locator("#workflow-q").inputValue()!==label)throw Error("从画布返回丢失工作流搜索");
      await card.getByRole("button",{name:"改名 "+label,exact:true}).click();await p.locator("#workflow-name").fill(label+" 已改名");await p.locator("#commit-workflow").click();
      await card.getByRole("link",{name:label+" 已改名",exact:true}).waitFor();
      await card.getByRole("button",{name:"删除 "+label+" 已改名",exact:true}).click();await p.locator("#commit-workflow").click();await card.waitFor({state:"detached"});
      await p.goto(new URL(url,base).href);await p.locator('.wf-node.selected[data-id="model"]').waitFor();await p.locator("#node-data pre").first().waitFor({state:"attached"});
      if(await p.locator("#flow-name").inputValue()!==label || await p.locator("#back-draft").textContent()!=="工作流管理")throw Error("删除后的历史归属错误");
      const peer=await(await ctx.request.get(origin+"/api/model-ui/v1/workflows/"+second)).json();
      if(peer.graph.nodes.length!==1||peer.name!==label+" B")throw Error("工作流画布串写");
      await p.getByRole("link",{name:"查看此节点的请求日志"}).click();
      await p.locator("#record-title").filter({hasText:"确定性输出"}).waitFor();
      if(await p.locator("#request-path a").count()!==5 || new URL(p.url()).searchParams.get("runId")!==head.runId)throw Error("节点跳转丢失本次请求");
      await p.locator("#other-title").click();await p.locator('#other-choices [data-node-id="docs"]').click();
      const omitted=await p.locator('#other-choices [data-node-id="docs"] .ws-badge').innerText();
      const dimensions=await p.evaluate(()=>({width:document.documentElement.scrollWidth,theme:document.documentElement.dataset.theme}));
      if(omitted!=="分支跳过"||dimensions.width>width||dimensions.theme!==theme||errors.length)throw Error(JSON.stringify({omitted,dimensions,errors}));
      results.push({width,theme,requestRows:1,path:order,skipped:"docs",correctOutput:true,scopedMatches:1,zeroMatchPreservedPath:true,nodeTimelineEvents:4,requestEvents:18,canvasRoundTripAfterDelete:true,overflow:false,errors});
    }catch(error){
      const visible=await p.evaluate(()=>({url:location.href,rows:document.querySelectorAll("#log-rows tr").length,
        nodes:document.querySelector("#node-count")?.textContent,selected:document.querySelector("#record-title")?.textContent,
        events:document.querySelectorAll("#event-list li").length}));
      throw Error(JSON.stringify({width,theme,visible,errors})+" "+error.stack);
    }finally{await ctx.close();}
  }
  return results;
}
