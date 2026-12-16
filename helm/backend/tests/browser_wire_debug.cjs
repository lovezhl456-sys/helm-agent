async page=>{
  const origin=new URL(page.url()).origin,base=origin+"/practice/model-ui/";
  const counts=async()=> (await page.request.get(origin+"/fixture/counts")).json();
  const fixture=await (await page.request.get(origin+"/fixture/authoring")).json();
  if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin)||!/^http:\/\/127\.0\.0\.1:\d+\/mcp$/.test(fixture.endpoint))throw Error("需要本地隔离工具替身");
  const ctx=await page.context().browser().newContext({viewport:{width:1440,height:900}});
  const p=await ctx.newPage(), logs=await ctx.newPage(),writes=[],errors=[];
  for(const tab of [p,logs]){
    tab.setDefaultTimeout(5500);
    tab.on("pageerror",e=>errors.push(e.message));
    tab.on("request",r=>{if(!["GET","HEAD"].includes(r.method()))writes.push(r.method()+" "+new URL(r.url()).pathname);});
  }
  const assert=(v,msg)=>{if(!v)throw Error(msg);};
  async function api(path,method="GET",data){
    const r=await page.request.fetch(origin+"/api/model-ui/v1"+path,{method,data,headers:{Origin:origin,"Idempotency-Key":await page.evaluate(()=>crypto.randomUUID())}});
    if(!r.ok())throw Error(path+" "+r.status()+" "+await r.text());return r.json();
  }
  async function wait(id,state){
    for(let i=0;i<120;i++){
      const snap=await api("/runs/"+id);
      if(snap.run.status===state)return snap;
      await p.waitForTimeout(40);
    }
    throw Error("未进入状态 "+state);
  }
  const submit=async(wf,input)=>(await api("/runs","POST",{graph:wf.graph,workflowId:wf.id,workflowRevision:wf.revision,input})).runId;
  const events=async(root)=>JSON.parse(await root.locator("details").filter({hasText:"MCP 工具调用记录"}).locator("pre").innerText());
  try{
    const server={name:"调试回放测试 "+Date.now(),endpoint:fixture.endpoint,token:"test-mcp-credential",tools:[]};
    server.tools=(await api("/mcp/discover","POST",server)).tools;
    const registration=await api("/mcp/servers","POST",server);
    const graph={version:1,name:"模型节点回放取证",nodes:[
      {id:"s",type:"start",x:0,y:0},{id:"model",type:"llm",name:"调用回显工具",x:340,y:0,
        config:{template:"{{question}}",modelId:"deepseek/deepseek-flash",mcpTools:[registration.id+"/echo"]}},
      {id:"end",type:"end",x:700,y:0}],edges:[{id:"ask",from:"s",port:"next",to:"model"},{id:"answer",from:"model",port:"next",to:"end"}]};
    const wf=await api("/workflows","POST",{graph});
    await p.goto(base+"?workflow="+wf.id);
    await p.locator("#open-run").click();await p.locator("#test-input").fill("验证工具请求");
    const preflight=(await api("/health")).capabilities?.preflight;
    const submitted=p.waitForResponse(r=>r.request().method()==="POST"&&r.url().endsWith(preflight?"/template-check/run":"/runs"));
    await p.locator("#run-button").click();
    if(preflight)await p.getByRole("button",{name:"确认本次调用"}).click();
    const id=(await(await submitted).json()).runId,snap=await wait(id,"succeeded");
    assert(snap.outputs[0].text==="工具已收到 验收标记","工具输出未到达结束节点");
    const before=await counts(),startWrites=writes.length;
    await p.locator(".debug-mode").filter({hasText:"执行回放"}).waitFor();
    await p.locator("#replay-reset").click();await p.locator("#replay-next").click();await p.locator("#replay-next").click();
    const inEditor=await events(p.locator(".debug-record"));
    await logs.goto(base+"logs.html?runId="+id+"&nodeId=model");const inLogs=await events(logs.locator("#record-body"));
    await logs.locator("#replay-toggle").click();
    await logs.locator("#replay-canvas").waitFor();
    assert(JSON.stringify(inEditor)===JSON.stringify(inLogs),"两入口 MCP 记录不同");
    assert(inLogs.some(e=>e.kind==="mcp.started"&&JSON.stringify(e.data).includes("验收标记"))&&
      inLogs.some(e=>e.kind==="mcp.succeeded"&&e.data.result.content[0].text==="工具已收到 验收标记"),"MCP 入参或返回缺失");
    for(const tab of [p,logs]){
      await tab.locator("#replay-reset").click();await tab.locator("#replay-next").click();
      await tab.locator("#replay-prev").click();await tab.locator("#replay-play").click();
      await tab.getByRole("button",{name:"暂停回放",exact:true}).click();
      const c=tab.locator(tab===p?"#stage":"#replay-canvas");
      await c.locator(".wire-options summary").click();
      if(tab===p){
        await c.locator("[data-tab=effects]").click();
        await c.locator("[data-choice=style][data-value=off]").click();await c.locator("[data-pref=arc]").uncheck();
        await c.locator("[data-choice=style][data-value=comet]").click();await c.locator("[data-pref=arc]").check();
      }else{
        await c.locator("[data-effect=comet]").uncheck();await c.locator("[data-effect=arc]").uncheck();
        await c.locator("[data-effect=comet]").check();await c.locator("[data-effect=arc]").check();
      }
      await c.locator(".wire-options summary").click();
    }
    const after=await counts(),newWrites=writes.slice(startWrites);
    assert(before.model===after.model&&before.tools===after.tools&&!newWrites.length,"回放触发了写请求或外部调用");
    assert(JSON.stringify((await api("/runs/"+id)).graph)===JSON.stringify(snap.graph),"回放修改了原图");
    await api("/mcp/servers/"+registration.id,"PUT",{...server,revision:registration.revision,token:"invalid-fixture-token"});
    const failed=await submit(wf,"工具连接失败"),bad=await wait(failed,"failed");
    await p.goto(base+"?run="+failed);
    await p.locator(".debug-record .error-box").first().waitFor();
    await p.locator(".debug-record details").filter({hasText:"MCP 工具调用记录"}).waitFor();
    const failedEvents=await events(p.locator(".debug-record"));
    assert(failedEvents.some(e=>e.kind==="mcp.failed")&&!bad.takenEdges.includes("answer"),"错误后仍到达下游");

    const refund=await (await page.request.get(origin+"/fixture/refund")).json();
    const approvalFlow=await api("/workflows","POST",{graph:refund});
    const a=await submit(approvalFlow,"申请退款 A"),pendingA=await wait(a,"waiting_approval");
    await p.goto(base+"?run="+a);await p.locator(".debug-view #replay-position").filter({hasText:"人工核对"}).waitFor();
    // 断开浏览器观察，服务端独立完成审批，然后重新附着到原请求。
    await ctx.setOffline(true);
    await api("/runs/"+a+"/approvals/"+pendingA.pendingApproval.approvalId+"/decision","POST",{decision:"approve"});
    const finished=await wait(a,"succeeded");
    await ctx.setOffline(false);await p.reload();
    await p.locator(".debug-view #replay-position").filter({hasText:"结束"}).waitFor();
    assert(await p.locator(".debug-request").innerText()===a&&await p.locator("#stage .wire-group.taken").count()===finished.takenEdges.length,"断线恢复路径不符");

    const b=await submit(approvalFlow,"申请退款 B");await wait(b,"waiting_approval");
    await p.goto(base+"?workflow="+approvalFlow.id);await p.locator("#open-run").click();
    const history=p.locator(".history-box");
    let release,started;
    const held=new Promise(r=>release=r), requested=new Promise(r=>started=r);
    await p.route("**/runs/"+a+"/nodes/end",async route=>{const response=await route.fetch();started();await held;await route.fulfill({response});});
    await history.locator("summary").click();await history.locator(".link-row").nth(1).click();
    await requested;
    await history.locator("summary").click();await history.locator(".link-row").first().click();
    await p.locator(".debug-request").filter({hasText:b}).waitFor();
    release();await p.unrouteAll({behavior:"wait"});
    await p.locator("#stop-button").click();await wait(b,"cancelled");
    await p.locator(".debug-record .state-pill[data-state=stopped]").waitFor();
    assert(await p.locator(".debug-request").innerText()===b&&!(await p.locator(".debug-record").innerText()).includes("申请退款 A"),"过期详情混入 B");
    assert(await p.locator("#stage .wire-group.taken").count()===2,"取消后路径错误");
    assert(!errors.length,errors.join(","));
    return {modelRun:id,output:snap.outputs[0].text,events:inLogs.map(e=>e.kind),before,after,replayWrites:newWrites,failed,failedEvents:failedEvents.map(e=>e.kind),reconnected:a,cancelled:b};
  }finally{await ctx.close();}
}
