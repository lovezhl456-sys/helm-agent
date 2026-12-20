async page => {
  const base=new URL("/practice/model-ui/logs.html",page.url());
  // 避免向正式工作台写测试数据。此脚本从 browser_fixture.py 提供的页面启动。
  const fixture=await page.request.get(new URL("/fixture/commits",base).href);
  if(!fixture.ok()||!fixture.headers()["content-type"]?.startsWith("text/plain"))throw Error("需要隔离验收服务");
  const baselineOnly=new URL(page.url()).searchParams.has("baseline");
  await page.goto(base.href);
  const graphs=await page.evaluate(()=>{
    const support=FlowKit.example("support"), model=support.nodes.find(n=>n.type==="llm");
    model.type="prompt";model.config={template:"{{text}}"};
    function linear(type,config){return {version:1,name:"逐步回放验证",nodes:[
      {id:"start",type:"start",x:0,y:0},{id:"middle",type,x:235,y:0,config},{id:"end",type:"end",x:470,y:0}
    ],edges:[{id:"e1",from:"start",port:"next",to:"middle"},{id:"e2",from:"middle",port:"next",to:"end"}]};}
    return {support,failed:linear("prompt",{template:"{{vars.missing}}"}),waiting:linear("human",{message:"核对信息"})};
  });
  async function api(path,method="GET",body){
    const response=await page.request.fetch(new URL("/api/model-ui/v1"+path,base).href,{
      method,headers:{Origin:base.origin,"Idempotency-Key":await page.evaluate(()=>crypto.randomUUID())},data:body
    });
    if(!response.ok())throw Error("隔离接口 "+path+" "+response.status()+" "+await response.text());
    return response.json();
  }
  async function waitStatus(run,status){
    for(let i=0;i<100;i++){
      const snap=await api("/runs/"+run);
      if(snap.run.status===status)return snap;
      await new Promise(resolve=>setTimeout(resolve,40));
    }
    throw Error("等待运行状态超时 "+status);
  }
  const refundGraph=await (await page.request.get(new URL("/fixture/refund",base).href)).json();
  const refundFlow=await api("/workflows","POST",{graph:refundGraph});
  const baseline=[];
  for(const [input,expected] of [["申请退款",["entry","refundYes","reviewed","refunded"]],["查询进度",["entry","consultNo","answered"]]]){
    const run=await api("/runs","POST",{workflowId:refundFlow.id,workflowRevision:refundFlow.revision,graph:refundFlow.graph,input});
    if(input==="申请退款"){
      const pending=await waitStatus(run.runId,"waiting_approval");
      await api("/runs/"+run.runId+"/approvals/"+pending.pendingApproval.approvalId+"/decision","POST",{decision:"approve"});
    }
    const snap=await waitStatus(run.runId,"succeeded");
    if(JSON.stringify(snap.graph.edges)!==JSON.stringify(refundFlow.graph.edges) ||
       snap.takenEdges.length!==expected.length || expected.some(id=>!snap.takenEdges.includes(id)))
      throw Error("退款对照图或实际路径不符");
    baseline.push({input,runId:run.runId,revision:refundFlow.revision,edges:snap.takenEdges,output:snap.outputs});
  }
  if(baseline[0].runId===baseline[1].runId)throw Error("请求编号重复");
  if(baselineOnly)return {workflow:refundFlow.id,graph:refundFlow.graph.edges,baseline};
  const wf=await api("/workflows","POST",{graph:graphs.support});
  const fixtureRun=(await api("/runs","POST",{workflowId:wf.id,workflowRevision:wf.revision,graph:wf.graph,input:"查订单 A1024 的物流进度"})).runId;
  await waitStatus(fixtureRun,"succeeded");await api("/workflows/"+wf.id,"DELETE",{revision:wf.revision});
  const failedRun=(await api("/runs","POST",{graph:graphs.failed,input:"缺少字段"})).runId;
  await waitStatus(failedRun,"failed");
  const reports=[];
  for(const [width,theme] of [[1440,"light"],[375,"dark"]]){
    const ctx=await page.context().browser().newContext({viewport:{width,height:width===375?812:900},colorScheme:theme,hasTouch:width===375});
    const p=await ctx.newPage(),errors=[],writes=[];
    p.setDefaultTimeout(5000);
    p.on("pageerror",e=>errors.push(e.message));
    p.on("response",r=>{if(r.status()>=400)errors.push(r.status()+" "+r.url());});
    p.on("request",r=>{if(!["GET","HEAD"].includes(r.method()))writes.push(r.method()+" "+r.url());});
    try{
      const apiBase=new URL("/api/model-ui/v1/runs/",base);
      const saved=await(await ctx.request.get(new URL(fixtureRun,apiBase).href)).json();
      await p.goto(base+"?runId="+fixtureRun);
      const graph=p.locator("#replay-canvas"),position=p.locator("#replay-position");
      const expand=async()=>{await p.locator("#replay-toggle").click();await graph.waitFor();};
      const edges=()=>graph.locator(".wire-group.taken [data-edge]").evaluateAll(nodes=>nodes.map(n=>n.dataset.edge).sort());
      const route=async expected=>{const got=await edges();if(got.join()!==expected.join())throw Error("边不符 "+got+" / "+expected);};
      await p.getByText("全程概览",{exact:true}).waitFor();
      if(await graph.isVisible())throw Error("未按需展开画布");
      await p.locator("#request-path a").nth(1).click();
      if(!(await position.innerText()).startsWith("2 / 5"))throw Error("从概览选步后游标未同步");
      await p.locator("#replay-next").click();
      if(!(await position.innerText()).startsWith("3 / 5"))throw Error("未从所选步骤继续回放");
      await p.locator("#replay-overview").click();
      await expand();
      await p.locator("#replay-follow").focus();
      await p.keyboard.press("Tab");await p.keyboard.press("Enter");
      if(!await p.locator("#request-path a").first().evaluate(el=>el===document.activeElement))throw Error("跳过画布后焦点未到步骤");
      if(!await graph.evaluate((c,g)=>c.readOnly && JSON.stringify(c.graph)===JSON.stringify(g),saved.graph))throw Error("当前画布与运行快照不符");
      await route(saved.takenEdges.slice().sort());
      await p.locator("#replay-reset").click();await route([]);
      await p.locator("#replay-next").click();await route([]);
      await p.locator("#replay-next").click();await route(["e1"]);
      if(!(await position.innerText()).includes("2 / 5 · 判断订单问题"))throw Error("步号不符");
      await p.locator("#replay-prev").click();await route([]);
      await p.locator("#replay-follow").check();
      await p.locator("#replay-speed").selectOption("2600");
      await p.locator("#replay-play").click();await p.getByRole("button",{name:"暂停回放",exact:true}).click();
      const paused=await position.innerText();await p.waitForTimeout(2750);
      if(await position.innerText()!==paused)throw Error("暂停后游标仍在前进");
      await p.locator("#replay-next").click();await route(["e1","e2"]);
      await p.locator("#record-body").getByText("节点输出",{exact:true}).waitFor();
      if(!await p.locator("#record-body").getByText(/深圳分拨中心/).count())throw Error("节点数据未跟随到订单结果");
      await p.locator("#replay-speed").selectOption("650");await p.locator("#replay-play").click();
      await p.getByRole("button",{name:"重新播放",exact:true}).waitFor();await route(["e1","e2","e4","e6"]);
      await p.locator("#replay-overview").click();await p.locator("#replay-follow").uncheck();
      await graph.locator('[data-id="docs"] .node-main').click();
      await p.locator("#record-title").filter({hasText:"检索服务知识"}).waitFor();
      if(await graph.locator(".node-remove:visible").count())throw Error("只读快照出现编辑入口");
      if(await p.evaluate(()=>document.documentElement.scrollWidth>innerWidth))throw Error("路径面板横向溢出");
      const filtered=p.waitForResponse(r=>r.url().includes("/request-logs/"+fixtureRun+"?q="));
      await p.locator("#node-q").fill("检索服务知识");await filtered;
      await p.locator("#replay-reset").click();
      for(let i=0;i<5;i++)await p.locator("#replay-next").click();
      if(!(await position.innerText()).startsWith("5 / 5"))throw Error("节点筛选截断回放路径");
      if(width===1440){
        // 模拟早期运行只保留节点记录、缺少连线凭据的存档。
        await p.route("**/runs/"+fixtureRun,async route=>{
          const response=await route.fetch(), snap=await response.json();
          await route.fulfill({response,json:{...snap,takenEdges:[]}});
        });
        await p.goto(base+"?runId="+fixtureRun+"&nodeId=order");
        await expand();
        await p.locator("#replay-edge-count").filter({hasText:"缺少连线记录"}).waitFor();
        await route([]);
        await p.locator("#record-body").getByText("节点输出",{exact:true}).waitFor();
        await p.unrouteAll({behavior:"wait"});
      }
      await p.goto(base+"?runId="+failedRun+"&nodeId=middle");
      await expand();await route(["e1"]);
      await p.locator("#replay-speed").selectOption("650");await p.locator("#replay-play").click();
      await p.getByRole("button",{name:"重新播放",exact:true}).waitFor();
      if(!(await position.innerText()).includes("失败")||await graph.locator('.wf-node.selected').getAttribute("data-id")!=="middle")throw Error("未停在失败节点");
      await route(["e1"]);
      if(width===1440){
        const live=(await api("/runs","POST",{graph:graphs.waiting,input:"等候复核"})).runId;
        const snap=await waitStatus(live,"waiting_approval");await p.goto(base+"?runId="+live);
        await expand();await route(["e1"]);
        if(!(await position.innerText()).includes("实时 · 2 / 2")||!await p.locator("#replay-next").isDisabled())throw Error("实时步号和回放控件不同步");
        await p.locator("#replay-reset").click();
        await p.locator("#replay-next").click();await p.locator("#replay-next").click();
        if(!(await position.innerText()).includes("待审批"))throw Error("审批节点状态缺失");
        await api("/runs/"+live+"/approvals/"+snap.pendingApproval.approvalId+"/decision","POST",{decision:"approve"});
        await p.waitForFunction(()=>document.querySelector("#replay-position").textContent.includes("2 / 3"));
        await p.locator("#replay-next").click();await route(["e1","e2"]);
      }
      if(writes.length||errors.length)throw Error(JSON.stringify({writes,errors}));
      reports.push({width,theme,originalNodes:saved.graph.nodes.length,originalEdges:saved.graph.edges.length,visited:5,taken:saved.takenEdges,failedPath:["e1"],writes,errors});
    }finally{await ctx.close();}
  }
  return reports;
}
